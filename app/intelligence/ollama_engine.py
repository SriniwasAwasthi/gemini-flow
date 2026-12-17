"""
Ollama Engine for Gemini Flow (Wispr Flow AI Alternative).
Stage 2 Local Grammar & Self-Correction Engine.
Provides 100% private, on-device local LLM text polishing, grammar correction,
and bullet point structuring using Qwen 3 (qwen3:1.7b) / Gemma via Ollama (http://127.0.0.1:11434).
Enforces strict single-turn formatting with temperature=0.0, stop tokens, and IPv4 keep-alive.
If Ollama is offline, falls back cleanly to regex-based AIPolishBrain (<1ms) while recording fallback telemetry.
"""
import json
import logging
import os
import re
import threading
import time
import urllib.request
import urllib.error
from typing import Tuple, Optional, Dict, Any, List

logger = logging.getLogger("GeminiFlow.OllamaEngine")

_OLLAMA_LOCK = threading.Lock()


def _resolve_ollama_base_url() -> str:
    """Resolves local Ollama base URL, normalizing localhost/0.0.0.0 to 127.0.0.1 to avoid Windows IPv6 ::1 stalls."""
    raw = (os.environ.get("OLLAMA_HOST") or "").strip().rstrip("/")
    if not raw:
        return "http://127.0.0.1:11434"
    if not raw.startswith(("http://", "https://")):
        raw = f"http://{raw}"
    raw = raw.replace("://localhost", "://127.0.0.1").replace("://0.0.0.0", "://127.0.0.1")
    if re.match(r'^https?://[^/:]+$', raw):
        raw = f"{raw}:11434"
    return raw


OLLAMA_BASE_URL = _resolve_ollama_base_url()
OLLAMA_API_URL = f"{OLLAMA_BASE_URL}/api/generate"
OLLAMA_TAGS_URL = f"{OLLAMA_BASE_URL}/api/tags"
_SHIELD_TOK_RE = re.compile(r'__(?:SNIPPET_PLACEHOLDER|URL_SHIELD)_\d+__')
_THINK_BLOCK_RE = re.compile(r'<think>.*?</think>', re.DOTALL | re.IGNORECASE)

OLLAMA_SYSTEM_PROMPT = """You are a fast, highly accurate speech-to-text post-processing and formatting engine.
Rules:
1. Fix grammar, verb tenses (all 12 past/present/future tenses), irregular verbs, articles, and singular/plural mismatches cleanly while preserving exact user meaning and original verbs/nouns.
2. Remove genuine verbal hesitation fillers ("uh", "um", "ah", "er", "eh", hesitation "like", "you know", "basically") and repeated stutters. Keep meaningful words like "actually", "like", or "mean" when they carry real sentence meaning.
3. Only format into bullet points (• ) or numbered lists (1. ) when the speaker clearly dictates sequential steps ("first...", "second...") or a multi-item list. Do NOT invent headers or rewrite normal prose into bullets, and omit spoken ordinal words ("First is", "Second is", "Point 1:") from bullet bodies.
4. Resolve explicit compound self-corrections (e.g. "Monday, sorry Tuesday" -> "Tuesday"; "4 seconds, no wait 3 seconds" -> "3 seconds").
5. Honor spoken punctuation commands ("period", "comma", "question mark", "exclamation mark", "colon", "semicolon", "new line", "new paragraph") unless context discusses punctuation itself.
6. Preserve EVERY __SNIPPET_PLACEHOLDER_<idx>__ and __URL_SHIELD_<idx>__ token verbatim. Never modify, translate, or omit placeholder tokens.
7. Output ONLY the finalized polished text directly with ZERO conversational remarks, preamble, or outer quotes.

--- 22 FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS ---
[Input]: "yesterday i go to office and seen him"
[Output]: "Yesterday I went to the office and saw him."
[Input]: "there is many problem with the servers"
[Output]: "There are many problems with the servers."
[Input]: "she don't know nothing about it"
[Output]: "She doesn't know anything about it."
[Input]: "he buyed three apple and runned away"
[Output]: "He bought three apples and ran away."
[Input]: "um like so basically i think we should meet on friday"
[Output]: "I think we should meet on Friday."
[Input]: "the thing is you know actually the api is failing with 500 error"
[Output]: "The API is failing with a 500 error."
[Input]: "buy milk bread eggs butter and apples from store"
[Output]: "Buy from the store:
• Milk
• Bread
• Eggs
• Butter
• Apples"
[Input]: "first install python second setup venv third run the app"
[Output]: "Here are the steps:
1. Install Python
2. Set up venv
3. Run the app"
[Input]: "agenda today is review sales discuss budget and plan sprint"
[Output]: "Today's agenda:
• Review sales
• Discuss budget
• Plan sprint"
[Input]: "bugs are crash on login missing icon and slow loading"
[Output]: "Bug report:
• Crash on login
• Missing icon
• Slow loading"
[Input]: "hi sarah thanks for the proposal i reviewed slide four"
[Output]: "Hi Sarah, thanks for the proposal. I reviewed slide 4."
[Input]: "hey alex can you pull the git branch and test payments"
[Output]: "Hey Alex, can you pull the Git branch and test payments?"
[Input]: "are you free for a thirty minute zoom call tomorrow at two pm"
[Output]: "Are you free for a 30-minute Zoom call tomorrow at 2:00 PM?"
[Input]: "total is fifteen hundred dollars with eighteen percent gst"
[Output]: "The total is $1,500 with 18% GST."
[Input]: "the event is scheduled on november twenty fifth at ten thirty am"
[Output]: "The event is scheduled on November 25th at 10:30 AM."
[Input]: "run git commit dash m initial commit and push to main"
[Output]: "Run `git commit -m "initial commit"` and push to `main`."
[Input]: "we need sixteen gigabytes ram and an rtx twenty fifty gpu"
[Output]: "We need 16 GB RAM and an RTX 2050 GPU."
[Input]: "if i was you i would have did the same thing"
[Output]: "If I were you, I would have done the same thing."
[Input]: "the decision was took by the management yesterday"
[Output]: "The decision was made by the management yesterday."
[Input]: "let me know once you reach home safe"
[Output]: "Let me know once you reach home safely."
[Input]: "why you are not answering my messages since morning"
[Output]: "Why haven't you been answering my messages since morning?"
[Input]: "we tested faster whisper and ollama gemma on cuda"
[Output]: "We tested Faster-Whisper and Ollama Gemma on CUDA."
"""

# Compact mode-specific prompts (~220-260 tokens) cut prefill latency by ~55-65%
# and prevent unrequested bullet/header rewriting in normal dictation.
OLLAMA_PROMPT_LIGHT = """You are a fast, strict speech copy-editor. Fix grammar, verb tenses (all 12 tenses), articles, agreement, and punctuation while keeping the speaker's exact wording and sentence structure.
Rules:
- Remove hesitation fillers ("uh", "um", "ah", "er", hesitation "like", "you know") and stutters. Preserve meaningful words ("actually", "like", "mean").
- Resolve compound self-corrections ("Monday, sorry Tuesday" -> "Tuesday").
- Apply spoken punctuation ("comma", "period", "question mark", "new line", "new paragraph").
- Do NOT invent headers or convert normal prose into bullet lists unless explicitly dictated ("firstly...", "bullet point").
- Preserve every __SNIPPET_PLACEHOLDER_<idx>__ and __URL_SHIELD_<idx>__ token verbatim.
- Output ONLY the corrected text with zero preamble or quotes.

[Input]: "yesterday i go to office and seen him"
[Output]: Yesterday I went to the office and saw him.
[Input]: "um like she don't know nothing about the servers"
[Output]: She doesn't know anything about the servers.
[Input]: "if i was you i would have did the same thing"
[Output]: If I were you, I would have done the same thing.
[Input]: "the meeting is at two pm sorry three pm"
[Output]: The meeting is at 3:00 PM.
[Input]: "hey alex can you pull the git branch and test payments"
[Output]: Hey Alex, can you pull the Git branch and test payments?
[Input]: "why you are not answering my messages since morning"
[Output]: Why haven't you been answering my messages since morning?
[Input]: "we bought milk bread and eggs from the store"
[Output]: We bought milk, bread, and eggs from the store."""

OLLAMA_PROMPT_CASUAL = """You are a fast, strict speech copy-editor for casual chat messages. Fix grammar, verb tenses (all 12 tenses), agreement, and internal punctuation while keeping natural casual phrasing.
Rules:
- Remove hesitation fillers ("uh", "um", "ah", "er") and stutters.
- Resolve compound self-corrections ("at 2, no wait 3" -> "at 3").
- Omit the trailing period on short messages (1-10 sentences), unless ending with '?' or '!', or explicitly spoken.
- Never invent headers or bullet lists unless explicitly spoken.
- Preserve every __SNIPPET_PLACEHOLDER_<idx>__ and __URL_SHIELD_<idx>__ token verbatim.
- Output ONLY the cleaned message with zero preamble or quotes.

[Input]: "hey uh are you free for a quick call at two pm"
[Output]: Hey, are you free for a quick call at 2:00 PM?
[Input]: "yesterday i go to office and seen him"
[Output]: Yesterday I went to the office and saw him
[Input]: "she don't know nothing about it"
[Output]: She doesn't know anything about it
[Input]: "send it to alex wait no priya"
[Output]: Send it to Priya
[Input]: "thanks i just reviewed slide four"
[Output]: Thanks, I just reviewed slide 4"""

OLLAMA_PROMPT_CODE = """You are a fast, strict technical speech copy-editor for developers. Fix surrounding English grammar, verb tenses, and punctuation without altering code identifiers.
Rules:
- Preserve camelCase, snake_case, CLI flags, URLs, ports, file paths, and __SNIPPET_PLACEHOLDER_<idx>__ / __URL_SHIELD_<idx>__ tokens verbatim.
- Remove hesitation fillers ("uh", "um", "ah", "er") and resolve compound self-corrections.
- Never wrap plain prose in markdown code fences or invent bullet lists unless explicitly spoken.
- Output ONLY the corrected text with zero preamble or outer quotes.

[Input]: "yesterday i push the user_id fix and run pytest"
[Output]: Yesterday I pushed the user_id fix and ran pytest.
[Input]: "can you check app.py and fix the 500 error on localhost"
[Output]: Can you check app.py and fix the 500 error on localhost?
[Input]: "run git commit dash m initial commit and push to main"
[Output]: Run `git commit -m "initial commit"` and push to `main`."""

_STRUCTURED_LIST_CUE_RE = re.compile(
    r'\b(?:firstly|secondly|thirdly|first\s+is|second\s+is|bullet\s+point|numbered\s+list|'
    r'step\s+one|point\s+one|agenda\s+today|action\s+items|pros\s+and\s+cons)\b',
    re.IGNORECASE,
)


class OllamaEngine:
    _instance = None
    _is_available: Optional[bool] = None
    _last_probe_ts: float = 0.0
    _probe_ttl_sec: float = 30.0
    _negative_probe_ttl_sec: float = 2.0
    _default_model: str = "qwen3:1.7b"
    last_used_fallback: bool = False
    last_latency_ms: float = 0.0
    last_model_used: str = ""
    last_error: str = ""
    _FAST_MODELS = [
        "qwen3:1.7b",
        "gemma3:4b",
        "llama3.2:3b",
        "llama3.2:1b",
        "gemma2:2b",
        "llama3.2:latest"
    ]

    @classmethod
    def get_available_models(cls, timeout: float = 0.5) -> list:
        """Returns list of model names currently installed and available in Ollama."""
        try:
            req = urllib.request.Request(OLLAMA_TAGS_URL, headers={"User-Agent": "GeminiFlow"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                    return models
        except Exception:
            pass
        return []

    @classmethod
    def get_preferred_model(cls, preferred_candidate: Optional[str] = None) -> str:
        """
        Selects the best, lowest-latency model available on the local machine.
        Honors explicit preferred_candidate first when installed, then prioritizes fast local models.
        """
        if preferred_candidate and "qwen2.5" in preferred_candidate.lower():
            preferred_candidate = "qwen3:1.7b"
        available = cls.get_available_models(timeout=0.35)
        if available:
            if preferred_candidate:
                cand_low = preferred_candidate.strip().lower()
                for inst in available:
                    if inst.lower() == cand_low:
                        return inst
                for inst in available:
                    if cand_low in inst.lower():
                        return inst
            for fast in cls._FAST_MODELS:
                for inst in available:
                    if fast.lower() == inst.lower() or fast.lower() in inst.lower():
                        return inst
            return available[0]
        return preferred_candidate or cls._default_model

    @classmethod
    def is_installed(cls) -> bool:
        """Returns True if the Ollama binary is present on PATH or standard Windows install location."""
        import shutil
        from pathlib import Path
        if shutil.which("ollama"):
            return True
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        return candidate.exists()

    @classmethod
    def ensure_daemon_running(cls, timeout: float = 3.0) -> bool:
        """Ensures the Ollama server daemon is active; auto-starts it if installed."""
        cls._is_available = None
        if cls.is_available(timeout=0.35, force_refresh=True):
            return True
        import shutil, subprocess
        from pathlib import Path
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
            if candidate.exists():
                ollama_bin = str(candidate)
        if ollama_bin and os.path.exists(ollama_bin):
            try:
                creationflags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
                subprocess.Popen([ollama_bin, "serve"], creationflags=creationflags, close_fds=True)
                logger.info(f"Spawned Ollama daemon: {ollama_bin} serve")
                t0 = time.time()
                while time.time() - t0 < timeout:
                    time.sleep(0.15)
                    if cls.is_available(timeout=0.25, force_refresh=True):
                        cls._is_available = True
                        return True
            except Exception as ex:
                logger.warning(f"Could not auto-start Ollama: {ex}")
        return False

    @classmethod
    def is_available(cls, timeout: float = 0.5, force_refresh: bool = False) -> bool:
        """Quickly checks if the Ollama daemon is running at 127.0.0.1:11434 with asymmetric TTL caching."""
        now = time.monotonic()
        if not force_refresh and cls._is_available is not None and cls._last_probe_ts > 0.0:
            ttl = cls._probe_ttl_sec if cls._is_available else cls._negative_probe_ttl_sec
            if (now - cls._last_probe_ts) < ttl:
                return cls._is_available
        try:
            req = urllib.request.Request(OLLAMA_TAGS_URL, headers={"User-Agent": "GeminiFlow"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    cls._is_available = True
                    cls._last_probe_ts = now
                    return True
        except Exception:
            cls._is_available = False
            cls._last_probe_ts = now
        return False

    @classmethod
    def _select_system_prompt(
        cls,
        raw_text: str,
        writing_style: str = "auto",
        is_code_context: bool = False,
        cleanup_level: str = "light",
    ) -> str:
        """Selects a compact mode-appropriate system prompt to minimize prefill latency and over-editing."""
        style_clean = str(writing_style or "auto").strip().lower()
        lvl_clean = str(cleanup_level or "light").strip().lower()
        if is_code_context or style_clean == "code":
            return OLLAMA_PROMPT_CODE
        if lvl_clean in ("medium", "heavy") or (raw_text and _STRUCTURED_LIST_CUE_RE.search(raw_text)):
            return OLLAMA_SYSTEM_PROMPT
        if style_clean in ("casual", "very_casual"):
            return OLLAMA_PROMPT_CASUAL
        return OLLAMA_PROMPT_LIGHT

    @classmethod
    def warm_up(cls, model_name: Optional[str] = None, timeout: float = 8.0) -> bool:
        """Pre-loads the model into VRAM and primes the compact light-grammar KV cache."""
        if not cls.is_available(timeout=0.4, force_refresh=True):
            return False
        target_model = cls.get_preferred_model(model_name)
        payload: Dict[str, Any] = {
            "model": target_model,
            "prompt": f"{OLLAMA_PROMPT_LIGHT}\n\n[Input]: \"hello\"\n[Output]:",
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.0,
                "num_ctx": 1536,
                "num_predict": 8,
                "stop": ["\n[Input]:", "[Input]:", "\n---"],
            },
        }
        if any(k in target_model.lower() for k in ("qwen3", "deepseek", "r1")):
            payload["think"] = False
        try:
            req = urllib.request.Request(
                OLLAMA_API_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with _OLLAMA_LOCK:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        logger.info(f"Ollama ({target_model}) weights & prompt KV cache pre-warmed.")
                        return True
        except Exception as ex:
            logger.debug(f"Ollama warmup note for {target_model}: {ex}")
        return False

    @classmethod
    def polish_text(
        cls,
        raw_text: str,
        model_name: Optional[str] = None,
        timeout: float = 5.0,
        prompt_override: Optional[str] = None,
        app_context: Optional[Dict[str, Any]] = None,
        writing_style: str = "auto",
        is_code_context: bool = False,
        vocab_terms: Optional[List[str]] = None,
        cleanup_level: str = "light",
    ) -> Tuple[bool, str]:
        """
        Refines raw transcribed speech using local Ollama (Qwen 3 1.7B / Gemma 3 / Llama 3.2)
        with mode-specific compact prompts, app/style context awareness, vocabulary biasing,
        and placeholder shielding protection.
        Falls back immediately to regex-based AIPolishBrain (<1ms) if Ollama is offline or times out,
        setting `last_used_fallback = True`.
        """
        t0 = time.perf_counter()
        cls.last_used_fallback = False
        cls.last_error = ""
        if not model_name:
            model_name = cls.get_preferred_model()
        cls.last_model_used = model_name
        if not prompt_override and (not raw_text or not raw_text.strip()):
            cls.last_latency_ms = 0.0
            return True, ""

        orig_shields = _SHIELD_TOK_RE.findall(raw_text or "")

        if prompt_override:
            prompt = prompt_override
        else:
            ctx_parts = []
            style_clean = str(writing_style or "auto").strip().lower()
            if is_code_context or style_clean == "code":
                ctx_parts.append("Context: Software Developer / Code editor (preserve camelCase, snake_case, flags, and file paths verbatim; never wrap normal prose in bullets).")
            elif style_clean == "casual":
                ctx_parts.append("Target Style: casual (short conversational messages; omit trailing period on single-sentence statements unless ? or !).")
            elif style_clean == "very_casual":
                ctx_parts.append("Target Style: very_casual (omit trailing periods unless ? or !).")
            elif style_clean in ("formal", "excited"):
                ctx_parts.append(f"Target Style: {style_clean}")
            if isinstance(app_context, dict):
                app_n = str(app_context.get("app_name", "") or "").strip()
                if app_n and app_n != "General":
                    ctx_parts.append(f"Target App: {app_n}")
                if not vocab_terms and app_context.get("custom_vocab"):
                    vocab_terms = [v.strip() for v in str(app_context.get("custom_vocab")).split(",") if v.strip()]
            if vocab_terms:
                clean_terms = [str(t).strip() for t in vocab_terms if str(t).strip()][:25]
                if clean_terms:
                    ctx_parts.append("Preferred Spellings / Domain Terms: " + ", ".join(clean_terms))

            sys_prompt = cls._select_system_prompt(
                raw_text=raw_text,
                writing_style=style_clean,
                is_code_context=is_code_context,
                cleanup_level=cleanup_level,
            )
            ctx_block = ("\n" + "\n".join(ctx_parts) + "\n") if ctx_parts else "\n"
            prompt = f"{sys_prompt}{ctx_block}\n[Input]: \"{raw_text}\"\n[Output]:"

        payload: Dict[str, Any] = {
            "model": model_name,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.0,
                "top_p": 0.95,
                "num_ctx": 1536,
                "num_predict": 512,
                "stop": ["\n[Input]:", "[Input]:", "\n---"],
            }
        }
        if any(k in model_name.lower() for k in ("qwen3", "deepseek", "r1")):
            payload["think"] = False

        try:
            req = urllib.request.Request(
                OLLAMA_API_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with _OLLAMA_LOCK:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        output = data.get("response", "").strip()
                        output = cls._clean_ollama_output(output)
                        if not is_code_context:
                            try:
                                from app.intelligence.post_processing import normalize_time_expressions
                                output = normalize_time_expressions(output)
                            except Exception:
                                pass
                        missing_shield = any(tok not in output for tok in orig_shields)
                        if output and not missing_shield:
                            cls.last_used_fallback = False
                            cls.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                            cls._is_available = True
                            cls._last_probe_ts = time.monotonic()
                            logger.info(f"Ollama ({model_name}) polished text successfully ({len(output)} chars in {cls.last_latency_ms}ms).")
                            return True, output
                        elif missing_shield:
                            cls.last_error = "dropped_shield_token"
                            logger.warning("Ollama dropped a shielded token; falling back cleanly to AIPolishBrain.")
                        else:
                            cls.last_error = "empty_output"
        except Exception as e:
            cls.last_error = str(e)
            logger.debug(f"Ollama local inference unavailable or timed out ({e}). Falling back to AIPolishBrain...")

        # Instant sub-millisecond fallback to regex-based AIPolishBrain
        cls.last_used_fallback = True
        cls.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        try:
            from app.intelligence.ai_polish_brain import AIPolishBrain
            polished = AIPolishBrain.polish_speech(raw_text)
            return True, polished
        except Exception as apb_err:
            logger.debug(f"AIPolishBrain fallback note: {apb_err}")
            return False, raw_text

    @staticmethod
    def _clean_ollama_output(text: str) -> str:
        """Strips accidental thinking tags, explicit LLM meta-preambles, or outer quotes without eating real user speech."""
        if not text:
            return ""
        text = _THINK_BLOCK_RE.sub("", text).strip()
        text = re.sub(r'<think>.*$', '', text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'</?think>', '', text, flags=re.IGNORECASE).strip()
        lines = text.split("\n")
        cleaned_lines = []
        meta_prefixes = (
            "corrected text:",
            "polished text:",
            "output:",
            "[output]:",
            "here is the corrected",
            "here is the polished",
            "here's the corrected",
            "here's the polished",
            "sure, here is the",
            "sure, here's the",
        )
        for idx, line in enumerate(lines):
            low = line.strip().lower()
            if idx == 0 and any(low.startswith(p) for p in meta_prefixes):
                # If preamble is on the same line after ':', keep the text after ':'
                if ":" in line:
                    remainder = line.split(":", 1)[1].strip()
                    if remainder:
                        cleaned_lines.append(remainder)
                continue
            cleaned_lines.append(line)
        cleaned = "\n".join(cleaned_lines).strip()
        if (cleaned.startswith('"') and cleaned.endswith('"')) or (cleaned.startswith("'") and cleaned.endswith("'")):
            cleaned = cleaned[1:-1].strip()
        return cleaned
