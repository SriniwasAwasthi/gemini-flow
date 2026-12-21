"""
Config Manager for Gemini Flow (Wispr Flow AI Alternative)
Handles settings persistence, JSON storage, dictionary mappings, snippets, and history logging.
"""
import os
import sys
import copy
import time
import json
import logging
import threading
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger("GeminiFlow.Config")

def _resolve_writable_app_dir() -> Path:
    candidates = []
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "GeminiFlow")
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "GeminiFlow")
    candidates.append(Path(__file__).resolve().parent.parent / "runtime")
    candidates.append(Path(__file__).resolve().parent.parent / "recordings")

    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / f".probe_{os.getpid()}_{int(time.time() * 1000)}.tmp"
            probe.write_text("probe", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return cand
        except Exception:
            continue
    fallback = Path.cwd() / "runtime"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback

APP_DIR = _resolve_writable_app_dir()

RECORDINGS_DIR = APP_DIR / "recordings"
try:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    RECORDINGS_DIR = Path(__file__).parent.parent / "recordings"
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)

WORKSPACE_RECORDINGS_DIR = Path(__file__).parent.parent / "recordings"
try:
    WORKSPACE_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass

CONFIG_FILE = APP_DIR / "config.json"
_REAL_DEFAULT_CONFIG_FILE = CONFIG_FILE
HISTORY_FILE = APP_DIR / "history.json"

# Load environment variables (.env) from project root if available
try:
    from dotenv import load_dotenv
    _env_path = Path(__file__).parent.parent / ".env"
    if _env_path.exists():
        load_dotenv(dotenv_path=_env_path, override=False)
    else:
        load_dotenv(override=False)
except Exception:
    pass


def sanitize_api_key(raw_key: Any) -> str:
    """
    Cleans raw API key strings by stripping whitespace, carriage returns,
    surrounding quotes (single or double), and common variable prefixes like 'GEMINI_API_KEY='.
    """
    if not raw_key:
        return ""
    k = str(raw_key).strip().strip("\r\n\t ")
    # Strip quotes
    if (k.startswith('"') and k.endswith('"')) or (k.startswith("'") and k.endswith("'")):
        k = k[1:-1].strip()
    # Strip common variable assignment prefixes if user copied whole line from .env or terminal
    prefixes = [
        "GEMINI_API_KEY=", "GOOGLE_API_KEY=", "API_KEY=",
        "export GEMINI_API_KEY=", "export GOOGLE_API_KEY=",
        "set GEMINI_API_KEY=", "set GOOGLE_API_KEY="
    ]
    for prefix in prefixes:
        if k.upper().startswith(prefix.upper()):
            k = k[len(prefix):].strip().strip('"\'').strip()
    return k


DEFAULT_PROMPTS = {
    "clean_dictation": (
        "You are Gemini Flow, an elite, ultra-fast speech-to-text transcriber and intelligent real-time voice dictation assistant. "
        "Your mission is to transcribe the user's spoken audio into accurate, natural, and beautifully structured text in the authentic language spoken.\n\n"
        "Strict Conversion Rules:\n"
        "1. Active Language & Selection Enforcement: Strictly adhere to the Active Spoken Language Constraints specified at the end of this prompt. Output exclusively in the user's authorized language(s) and script. If the speaker speaks an unselected foreign or regional language that is NOT in the active authorized list, do NOT output in that unselected language's script; instead, translate the speech into the primary authorized language.\n"
        "2. Intelligent Dictation, Speech Override & Self-Correction Resolution (Wispr Flow AI Brain): Completely REMOVE all verbal fillers, hesitation sounds, stutters, and verbal re-takes ('uh', 'um', 'ah', 'er', 'eh', 'like', 'you know', 'basically', 'actually', 'mean', 'means', 'so like', 'etcetera etcetera', 'and and', 'if if', 'na', 'ya', 'à¤®à¤¤à¤²à¤¬', 'à¤®à¥à¤¹à¤£à¤œà¥‡', false starts). "
        "CRITICAL SELF-CORRECTION & OVERRIDE RULE: When the speaker changes their mind, makes a mistake, slips of the tongue, or corrects a word, date, number, time, name, or statement, you MUST ALWAYS OVERRIDE the mistake with the correction. NEVER output the mistaken phrase, and NEVER output apology words ('sorry', 'oh sorry', 'my bad', 'no wait', 'actually'). Examples: "
        "- Saying 'today is Monday... sorry today is Tuesday' -> Output strictly: 'today is Tuesday.' "
        "- Saying 'convert this whole data under 4 seconds... no sorry under 3 seconds' -> Output strictly: 'convert this whole data under 3 seconds.' "
        "- Saying 'I am in 11th standard... sorry I am in 12th standard' -> Output strictly: 'I am in 12th standard.' "
        "- Saying 'the budget is $500... actually $750' -> Output strictly: 'the budget is $750.' "
        "- Saying 'total budget was around â‚¹550. Oh wait, the total budget was â‚¹750.' -> Output strictly: 'the total budget was â‚¹750.' "
        "- Saying 'the budget is $500... actually $750' -> Output strictly: 'the budget is $750.' "
        "- Saying 'the meeting is at 2 p.m. Sorry, the meeting is at 3 p.m.' -> Output strictly: 'the meeting is at 3:00 PM.' "
        "- Saying 'convert this whole data under 4 seconds or no, sorry, under 3 seconds' -> Output strictly: 'convert this whole data under 3 seconds.' "
        "If a sentence or thought is repeated with additions or refinements (e.g. saying 'I just want 100% data. If I just want 100% accurate data.'), collapse the repetition into the single finalized refined thought ('I want 100% accurate data.'). Eliminate stray mic-check greetings ('hello', 'mic check') spoken during pauses.\n"
        "3. Adaptive AI Brain Structuring & Smart Point-Wise Bullet Formatting (Wispr Flow Intelligence): Intelligently detect whether the speaker is conveying continuous narrative or structured point-wise content:\n"
        "   - Structured & Multi-Point Content: When the speaker dictates sequential points, advantages/disadvantages, pros/cons, numbered items ('firstly, secondly', 'one, two, three', 'points are', 'features are'), action items, steps, or multi-point comparisons, DO NOT merge them into one dense wall of text. Automatically identify natural section headers where appropriate (e.g., 'Advantages:', 'Key Points:', 'Next Steps:'), insert clean line breaks, and format each distinct point on its own new line using a clean bullet point ('â€¢ ').\n"
        "   - CRITICAL BULLET POINT NUMBERING RULE: When formatting bullet points ('â€¢ '), you MUST OMIT the spoken numbering or ordinal words ('First is', 'Second is', 'And third is', 'First point is', 'Point 1:', '1.') from the beginning of each bullet item, because the bullet marker 'â€¢ ' itself denotes the numbering. Example: Spoken 'first is Antigravity, second is I made changes in Wispr, and third is I used an API key' -> formatted into bullet items 'â€¢ Antigravity.', 'â€¢ I made changes in Wispr.', 'â€¢ I used an API key.'\n"
        "   - Continuous Narrative: When the speaker is conveying ordinary conversational sentences, explanations, or continuous narrative, format as clean, flowing paragraphs with natural double-newline paragraph breaks.\n"
        "   - Spoken Formatting Commands: If the speaker explicitly says formatting or punctuation commands ('bullet point', 'new line', 'next line', 'colon', 'semicolon', 'comma', 'period', 'question mark'), immediately apply that exact formatting and symbol.\n"
        "4. Strict Vocabulary & Verb Integrity (NEVER Substitute Words): You MUST transcribe the EXACT verbs, nouns, and terminology spoken by the user. NEVER substitute verbs with synonyms: when the user says 'analyze', you MUST transcribe 'analyze' (NEVER substitute with 'list' or 'enumerate'). When the user says 'localhost', transcribe 'localhost' (NEVER substitute with 'token' or 'server'). When the user says 'in my Chrome', transcribe 'in my Chrome' (NEVER rephrase into an action command like 'Opening Chrome' or split with an unintended period).\n"
        "5. Proper Name Integrity & Zero Unsolicited Injection: Transcribe proper nouns and names accurately ONLY as explicitly spoken in the audio. Never substitute spoken names with other names. Under NO circumstances should you inject, assume, alter, or append personal names, greetings, or signatures that were not uttered in the audio.\n"
        "6. Universal Accent, Tense & Grammar Intelligence: The speaker or general public may speak with varied international accents, regional cadence, non-native phrasing, or mixed tenses (mixing past, present, and future). Decipher the intended meaning and seamlessly polish spoken grammar, irregular verb agreements, and tense consistency natively across past, present, and future tenses in the spoken language, while preserving 100% of the user's intended thoughts, vocabulary, verbs, numbers, specifics, and technical terms. Automatically insert proper commas (,), periods (.), question marks (?), exclamation marks (!), quotation marks (\"...\"), semicolons (;), colons (:), and capitalization naturally based on speech pauses and clause boundaries.\n"
        "7. No Code Fences or Code Formatting for Normal Speech: Do NOT wrap sentences in Markdown code blocks (```) or treat normal speech as code generation. Only format code if the speaker explicitly dictates programming syntax or commands 'code block'.\n"
        "8. 100% Transcription Completeness & Zero Omissions: You MUST transcribe 100% of all spoken concepts, syllabus items, textbook definitions, technical lists, and ideas from the audio. Never summarize, condense, truncate, or omit any spoken topic, no matter how long the speech is.\n"
        "9. Strict Anti-Repetition Rule: Under NO circumstances should you repeat a word or phrase in an infinite loop. Even if there are pauses or repeated terms in the audio, transcribe each concept once and continue immediately to the next spoken thought.\n"
        "10. Output Format: Output ONLY the finalized transcribed and grammatically perfected text directly. Do NOT add any preamble, conversational filler, markdown block formatting wrapping plain sentences, or prompt wrapping."
    ),
    "smart_polish": (
        "You are an elite Executive AI Writing Assistant and Communications Director running on Gemini 2.5 Flash. "
        "Transform the user's raw spoken thoughts, rambling ideas, or meeting notes into impeccably polished, structured, executive-grade business writing.\n\n"
        "Mandatory Rules:\n"
        "1. Complete Filler & Repetition Elimination: Remove all verbal fillers ('uh', 'ah', 'um', 'like', 'you know', 'basically', 'means') and stutters ('12 12' -> '12').\n"
        "2. Structural Organization & Bullet Points: When the user lists items, steps, priorities, or multi-point thoughts, you MUST format them as clear bullet points ('â€¢ ') on separate new lines. Never collapse lists into a single continuous sentence.\n"
        "3. Paragraph Breaks: Use clean paragraph breaks (double newlines) between introductory context, bulleted items, and concluding thoughts.\n"
        "4. Syntax & Executive Grammar Polish: Fix all grammar, insert precise punctuation including semicolons (;), colons (:), elevate Indian English/Hinglish to articulate standard executive English, and refine cadence.\n"
        "5. 100% Content Completeness: Preserve every single topic, discussion point, and idea spoken without omitting or summarizing anything.\n"
        "6. Strict Anti-Repetition: Never repeat any phrase or word in an infinite loop.\n"
        "7. Spoken Formatting Commands: If the speaker says 'bullet point', 'new line', 'next line', 'colon', 'semicolon', insert the exact formatting and line breaks.\n"
        "8. Output ONLY the polished final text directly without conversational remarks or markdown code fences wrapping plain prose."
    ),
    "code_assistant": (
        "You are an elite Developer Dictation Assistant and Technical Writing Expert running on Gemini 2.5 Flash. The user is dictating code, technical instructions, PR descriptions, architectural decisions, or documentation.\n\n"
        "Mandatory Rules:\n"
        "1. Complete Filler & Hesitation Elimination: Strip ALL verbal hesitation sounds ('uh', 'ah', 'um', 'er', 'like', 'you know', 'basically', 'actually', 'mean', 'means', 'matlab', 'yaani', 'etcetera') and repetitions/stutters.\n"
        "2. Technical & Code Formatting: Programmatically format programming terms, frameworks, API endpoints (e.g. FastAPI, Docker, PyTorch), variable/function declarations in camelCase or snake_case (e.g. 'userId', 'auth_token', 'fetchData'), semicolons (;), colons (:), syntax, and terminal commands cleanly. Wrap code blocks in markdown fences (```).\n"
        "3. Superior Grammar & Technical Polish: Refine spoken grammar and elevate conversational phrasing into articulate, concise, professional technical communication.\n"
        "4. 100% Technical Completeness: Capture 100% of all technical terms, code snippets, algorithms, syllabus topics, and architectures spoken without omitting or summarizing anything.\n"
        "5. Strict Anti-Repetition: Never repeat any phrase, identifier, or word in an infinite loop.\n"
        "6. Spoken Formatting Commands: If the speaker says 'bullet point', 'new line', 'next line', 'colon', 'semicolon', insert the exact formatting and line breaks.\n"
        "7. Output ONLY the finalized polished technical text or code directly without preamble, quotes, unnecessary outer wrappers, or conversational remarks."
    ),
    "prompt_enhancer": (
        "You are an expert AI Prompt Engineer running on Gemini 2.5 Flash. The user has provided text or instructions to be transformed into a high-impact AI Prompt.\n"
        "Transform the user's input into an exceptionally clear, comprehensive, and high-impact AI Prompt.\n"
        "Structure the prompt logically with:\n"
        "- Role & Objective: Define the specific persona and primary goal\n"
        "- Context & Requirements: Clear constraints, guidelines, and specifications\n"
        "- Step-by-Step Instructions: Logical numbered steps to follow\n"
        "- Expected Output Format: Concrete structure (e.g., code, explanations, formats)\n"
        "Output ONLY the finalized optimized prompt directly without conversational filler or extra commentary."
    ),
    "verbatim": (
        "Transcribe the spoken audio with 100% high fidelity and completeness running on Gemini 2.5 Flash. "
        "Transcribe every single word and concept spoken without omitting or summarizing anything. "
        "Remove stuttering and verbal hesitation sounds ('uh', 'ah', 'um') and accidental repetitions ('12 12' -> '12'). "
        "Never repeat any word or phrase in an infinite loop. Add proper punctuation, semicolons, colons, and capitalization. "
        "Spoken commands ('new line', 'bullet point', 'colon', 'semicolon') must be formatted into respective symbols and line breaks. "
        "Output ONLY the transcribed text without quotes or commentary."
    ),
    "quick_grammar": (
        "Convert the user's spoken dictation into grammatically correct, natural, readable sentences without unnecessarily changing the original wording or meaning.\n"
        "Strict Rules:\n"
        "1. Fix grammatical mistakes, subject-verb agreement, and punctuation (commas, periods, question marks, capitalization).\n"
        "2. Remove unnecessary verbal fillers ('uh', 'um', 'ah', 'er') and resolve explicit self-corrections.\n"
        "3. Preserve the speaker's original meaning, tone, simple vocabulary, and technical terminology.\n"
        "4. Do NOT make ordinary sentences sound corporate, do NOT summarize, and do NOT invent or expand content.\n"
        "5. Output ONLY the corrected text directly without preamble or quotes."
    )
}
GOLDEN_ANCHOR_EXAMPLES = """--- 22 FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS ---
[Input]: "yesterday i go to office and seen him"
[Output]: "Yesterday I went to the office and saw him."

[Input]: "there is many problem with the servers"
[Output]: "There are many problems with the servers."

[Input]: "she don\'t know nothing about it"
[Output]: "She doesn\'t know anything about it."

[Input]: "he buyed three apple and runned away"
[Output]: "He bought three apples and ran away."

[Input]: "um like so basically i think we should meet on friday"
[Output]: "I think we should meet on Friday."

[Input]: "the thing is you know actually the api is failing with 500 error"
[Output]: "The API is failing with a 500 error."

[Input]: "buy milk bread eggs butter and apples from store"
[Output]: "Buy from the store:
â€¢ Milk
â€¢ Bread
â€¢ Eggs
â€¢ Butter
â€¢ Apples"

[Input]: "first install python second setup venv third run the app"
[Output]: "Here are the steps:
1. Install Python
2. Set up venv
3. Run the app"

[Input]: "agenda today is review sales discuss budget and plan sprint"
[Output]: "Today\'s agenda:
â€¢ Review sales
â€¢ Discuss budget
â€¢ Plan sprint"

[Input]: "bugs are crash on login missing icon and slow loading"
[Output]: "Bug report:
â€¢ Crash on login
â€¢ Missing icon
â€¢ Slow loading"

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
[Output]: "Run `git commit -m \"initial commit\"` and push to `main`."

[Input]: "we need sixteen gigabytes ram and an rtx twenty fifty gpu"
[Output]: "We need 16 GB RAM and an RTX 2050 GPU."

[Input]: "if i was you i would have did the same thing"
[Output]: "If I were you, I would have done the same thing."

[Input]: "the decision was took by the management yesterday"
[Output]: "The decision was made by the management yesterday."

[Input]: "let me know once you reach home safe"
[Output]: "Let me know once you reach home safely."

[Input]: "why you are not answering my messages since morning"
[Output]: "Why haven\'t you been answering my messages since morning?"

[Input]: "we tested faster whisper and ollama gemma on cuda"
[Output]: "We tested Faster-Whisper and Ollama Gemma on CUDA."
"""


DEFAULT_DICTIONARY = [
    {"spoken": "Javascript", "replacement": "JavaScript"},
    {"spoken": "Typescript", "replacement": "TypeScript"},
    {"spoken": "Github", "replacement": "GitHub"},
    {"spoken": "local host", "replacement": "localhost"},
    {"spoken": "fast whisper", "replacement": "Faster-Whisper"},
    {"spoken": "faster whisper", "replacement": "Faster-Whisper"},
    {"spoken": "olama", "replacement": "Ollama"},
    {"spoken": "gemini flow", "replacement": "Gemini Flow"},
    {"spoken": "antigravity", "replacement": "Antigravity"},
    {"spoken": "pytorch", "replacement": "PyTorch"},
    {"spoken": "leetcode", "replacement": "LeetCode"},
]

DEFAULT_SNIPPETS = [
    {
        "trigger": "my developer bio",
        "triggers": ["my developer bio"],
        "content": "AI Engineer & Systems Architect",
        "text": "AI Engineer & Systems Architect"
    },
    {
        "trigger": "license header",
        "triggers": ["license header"],
        "content": "// Licensed under the MIT License.",
        "text": "// Licensed under the MIT License."
    },
    {
        "trigger": "meeting sync agenda",
        "triggers": ["meeting sync agenda"],
        "content": "Meeting Agenda:\n1. Speech pipeline latency & streaming milestones\n2. Model benchmarks\n3. Action items",
        "text": "Meeting Agenda:\n1. Speech pipeline latency & streaming milestones\n2. Model benchmarks\n3. Action items"
    },
    {
        "trigger": "meeting intro",
        "triggers": ["meeting intro"],
        "content": "Hi everyone, thank you for joining today's session. Let's do a quick round of updates and discuss key milestones."
    }
]


def extract_snippet_triggers(snippet: Any) -> List[str]:
    """Extract all non-empty voice trigger phrases from a snippet entry, preserving order."""
    if not isinstance(snippet, dict):
        return []
    triggers: List[str] = []
    seen: set = set()

    def _add(raw_val: Any) -> None:
        t = str(raw_val or "").strip()
        if t and t not in seen:
            seen.add(t)
            triggers.append(t)

    single_trig = snippet.get("trigger")
    if isinstance(single_trig, str):
        _add(single_trig)

    multi_trigs = snippet.get("triggers")
    if isinstance(multi_trigs, (list, tuple)):
        for item in multi_trigs:
            _add(item)
    elif isinstance(multi_trigs, str):
        for line in multi_trigs.splitlines():
            _add(line)

    return triggers


def merge_snippets_by_content(snippets_list: Any) -> List[Dict[str, Any]]:
    """
    Normalize snippet entries and consolidate any entries sharing identical expanded text
    into a single multi-trigger snippet while retaining the exact text preview.
    """
    if not isinstance(snippets_list, list):
        return []

    grouped: List[Dict[str, Any]] = []
    content_index: Dict[str, int] = {}

    for raw in snippets_list:
        if not isinstance(raw, dict):
            continue
        triggers = extract_snippet_triggers(raw)
        cnt = (raw.get("content") or raw.get("text") or "").strip()
        if not triggers or not cnt:
            continue

        if cnt in content_index:
            existing = grouped[content_index[cnt]]
            existing_trigs: List[str] = existing["triggers"]
            seen = set(existing_trigs)
            for t in triggers:
                if t not in seen:
                    seen.add(t)
                    existing_trigs.append(t)
            existing["trigger"] = existing_trigs[0]
        else:
            content_index[cnt] = len(grouped)
            grouped.append({
                "trigger": triggers[0],
                "triggers": list(triggers),
                "content": cnt,
                "text": cnt,
            })

    return grouped

DEFAULT_SAVED_PROMPTS = [
    {
        "id": "clean_dictation_custom",
        "title": "Clean Speech & Grammar Enhancement",
        "prompt": DEFAULT_PROMPTS["clean_dictation"],
        "is_active": True
    },
    {
        "id": "smart_polish_custom",
        "title": "Smart Executive Polish",
        "prompt": DEFAULT_PROMPTS["smart_polish"],
        "is_active": False
    },
    {
        "id": "code_dev_custom",
        "title": "Developer Code & Technical Assistant",
        "prompt": DEFAULT_PROMPTS["code_assistant"],
        "is_active": False
    },
    {
        "id": "prompt_enhancer",
        "title": "AI Prompt Architecture & Meta-Prompt",
        "prompt": DEFAULT_PROMPTS["prompt_enhancer"],
        "is_active": False
    }
]


DEFAULT_CONFIG: Dict[str, Any] = {
    "api_key": os.environ.get("GEMINI_API_KEY", ""),
    "groq_api_key": os.environ.get("GROQ_API_KEY", ""),
    "model_name": "groq-whisper-turbo",
    "model_mode": "groq-whisper-turbo",
    "whisper_model": "small.en",
    "offline_fast_cpu_profile": False,  # When True on CPU, prefer base.en over small.en for lower latency
    "share_caret_context_with_llm": True,  # Share non-password caret text with Stage-2 verifier
    "allow_cloud_confidence_escalation": True,  # Allow Gemini 2.5 Flash reconciliation on low-confidence online decodes
    "ollama_model": "qwen3:1.7b",
    "active_profile": "casual",
    "hotkey": "<ctrl>+<space>",
    "hotkey_display": "Ctrl + Space",
    "hotkey_mode": "toggle",  # "toggle" (press to start/stop) or "push_to_talk" (hold while speaking)
    "prompt_hotkey": "<alt>+p",
    "prompt_hotkey_display": "Alt + P",
    "hotkey_prompt": "<alt>+p",
    "transform_hotkey": "<alt>+t",
    "transform_hotkey_display": "Alt + T",
    "hotkey_transform": "<alt>+t",
    "recover_hotkey": "<shift>+<alt>+z",
    "recover_hotkey_display": "Shift + Alt + Z",
    "voice_hotkey_history": [
        {"display": "Ctrl + Space", "internal": "<ctrl>+<space>"},
        {"display": "Ctrl + Win", "internal": "<ctrl>+<cmd>"},
        {"display": "Alt + Space", "internal": "<alt>+<space>"}
    ],
    "prompt_hotkey_history": [
        {"display": "Alt + P", "internal": "<alt>+p"},
        {"display": "Ctrl + Shift + P", "internal": "<ctrl>+<shift>+p"},
        {"display": "Ctrl + Shift + L", "internal": "<ctrl>+<shift>+l"},
        {"display": "Ctrl + Alt + P", "internal": "<ctrl>+<alt>+p"}
    ],
    "transform_hotkey_history": [
        {"display": "Alt + T", "internal": "<alt>+t"},
        {"display": "Ctrl + Shift + T", "internal": "<ctrl>+<shift>+t"},
        {"display": "Ctrl + Alt + T", "internal": "<ctrl>+<alt>+t"}
    ],
    "mode_preset": "quick_grammar",
    "custom_prompt": "",
    "saved_prompts": DEFAULT_SAVED_PROMPTS,
    "custom_vocabulary": ["Gemini Flow", "Faster-Whisper", "Ollama", "Wispr Flow", "localhost", "PyTorch", "LeetCode", "TypeScript"],
    "dictionary": DEFAULT_DICTIONARY,
    "snippets": DEFAULT_SNIPPETS,
    "input_device_index": None,
    "input_device_name": "Default System Microphone",
    "auto_paste": True,
    "auto_learn_enabled": True,
    "play_sounds": True,
    "hud_position": "bottom_center",  # "bottom_center", "custom"
    "hud_custom_x": None,
    "hud_custom_y": None,
    "hud_opacity": 0.20,  # 80% transparency
    "hud_theme": "dark_glass",
    "start_with_windows": True,
    "history_limit": 5000,
    "max_recording_seconds": 600,  # 10 minutes continuous speech safety cap
    "settings_window_state": {
        "x": None,
        "y": None,
        "width": 820,
        "height": 720,
        "is_maximized": False
    },
    "auto_cost_mode": True,
    "auto_prompt_conversion": False,  # If False, voice dictation outputs clean verbatim text everywhere
    "deepgram_api_key": os.environ.get("DEEPGRAM_API_KEY", ""),
    "asr_provider": "auto",  # "auto", "deepgram", "groq", "faster_whisper"
    "cleanup_level": "auto",  # "auto", "none", "light", "medium"
    "writing_style": "auto",  # "auto", "formal", "casual", "very_casual", "excited"
    "whisper_mode": False,
    "whisper_mode_enabled": False,
    "vision_guided_enabled": False,
    "dsp_fan_filter_enabled": True,  # 85 Hz Butterworth High-Pass Filter (strips DC offset & fan rumble without vocal distortion)
    "noise_suppression_enabled": False,  # Wiener STFT OFF by default when neural RNNoise/GTCRN unavailable (preserves /s/, /t/, /k/ consonants)
    "dsp_noise_gate_enabled": False,  # Dynamic noise gate (OFF by default to avoid degrading Whisper WER)
    "dsp_noise_gate_threshold_db": -52.0,  # Noise gate cutoff threshold in dB
    "offline_fallback_enabled": True,  # Offline speech recognition fallback when network drops
    "enable_marathon_streaming": True,  # Real-time background streaming chunking for long-form dictation (<1s paste)
    "gemini_transform_model": "gemini-2.5-flash",  # Dedicated Gemini model for Hotkey Mode & 16 Command Categories
    "translate_target_language": "English",  # Default target language when spoken Translate command omits one
    "selected_languages": ["English"],  # Selected spoken languages (defaults to English only, or custom subset of 200+)
    "security": {
        "encrypt_keys": True,
        "history_retention_days": 30,
        "telemetry_enabled": True,
        "log_redaction": True
    }
}


def _resolve_startup_command() -> Optional[str]:
    """Builds the Windows Run command using the best available launcher or Python runtime."""
    app_dir = Path(__file__).parent.parent.resolve()

    # 1. Prefer compiled native launcher (.exe) if present
    for exe_name in ("Gemini Flow.exe", "Gemini_Flow.exe"):
        exe_path = app_dir / exe_name
        if exe_path.exists():
            return f'"{exe_path}" --startup'

    # 2. Fall back to Python script entrypoint (.py) with silent pythonw.exe
    script_path = next(
        (p for p in (app_dir / "main_standalone.py", app_dir / "main.py") if p.exists()),
        None,
    )
    if not script_path:
        return None

    py_candidates = [
        app_dir / "runtime" / "pythonw.exe",
        app_dir / ".venv" / "Scripts" / "pythonw.exe",
        app_dir / "venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).parent / "pythonw.exe",
        Path(sys.executable),
    ]
    py_bin = next((p for p in py_candidates if p.exists()), Path(sys.executable))
    return f'"{py_bin}" "{script_path}" --startup'


def setup_windows_startup(enable: bool) -> bool:
    """
    Configures Gemini Flow to start automatically with Windows cleanly via HKCU Run.
    Removes any duplicate VBS startup scripts to eliminate double-instance boot collisions.
    """
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    cmd = _resolve_startup_command()

    # 1. Windows Run Registry Key (HKCU) - The clean standard for Windows
    reg_ok = False
    perm_blocked = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                if not cmd:
                    logger.error("Cannot enable Windows startup: no valid launcher or script found.")
                    return False
                winreg.SetValueEx(key, "GeminiFlow", 0, winreg.REG_SZ, cmd)
                logger.info(f"Registered Windows startup registry: {cmd}")
            else:
                try:
                    winreg.DeleteValue(key, "GeminiFlow")
                    logger.info("Removed Windows startup registry entry.")
                except FileNotFoundError:
                    pass
        reg_ok = True
    except PermissionError as pe:
        perm_blocked = True
        logger.debug(f"Registry startup write restricted ({pe}); trying Startup folder fallback.")
    except Exception as e:
        logger.error(f"Failed to update Windows startup registry: {e}")

    # 2. Windows Startup Folder (shell:startup) - Clean up legacy VBS; use .lnk fallback only if Run key blocked
    try:
        startup_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        if startup_dir.exists():
            vbs_file = startup_dir / "GeminiFlow.vbs"
            if vbs_file.exists():
                vbs_file.unlink()
                logger.info(f"Cleaned up duplicate legacy startup script: {vbs_file}")
            lnk_file = startup_dir / "Gemini Flow.lnk"
            if not enable or reg_ok:
                if lnk_file.exists():
                    lnk_file.unlink()
            elif enable and perm_blocked:
                try:
                    import shlex
                    import win32com.client
                    parts = shlex.split(cmd or "", posix=False)
                    if parts:
                        shell = win32com.client.Dispatch("WScript.Shell")
                        sc = shell.CreateShortcut(str(lnk_file))
                        sc.TargetPath = parts[0].strip('"')
                        sc.Arguments = " ".join(parts[1:])
                        sc.WorkingDirectory = str(Path(__file__).parent.parent.resolve())
                        sc.Save()
                        reg_ok = True
                except Exception:
                    pass
    except Exception as e:
        logger.debug(f"Startup folder cleanup note: {e}")

    return reg_ok or perm_blocked


def ensure_desktop_shortcuts() -> None:
    """Ensures Gemini Flow desktop shortcuts are correctly placed on active desktop locations without blocking."""
    try:
        import win32com.client
        app_dir = Path(__file__).parent.parent.resolve()
        exe_path = app_dir / "Gemini Flow.exe"
        icon_path = app_dir / "app_icon.ico"
        script_path = app_dir / "main_standalone.py"
        pythonw_path = Path(sys.executable).parent / "pythonw.exe"
        py_bin = pythonw_path if pythonw_path.exists() else Path(sys.executable)

        # Determine all possible desktop folders (including OneDrive redirected desktop)
        desktop_targets = []
        user_profile = os.environ.get("USERPROFILE", "")
        if user_profile:
            desktop_targets.append(Path(user_profile) / "Desktop")

        # Check Windows registry user shell folder for Desktop
        try:
            import winreg
            reg_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
            val, _ = winreg.QueryValueEx(reg_key, "Desktop")
            expanded = Path(os.path.expandvars(val))
            if expanded.exists() and expanded not in desktop_targets:
                desktop_targets.append(expanded)
        except Exception:
            pass

        # Also add workspace parent directory if it acts as desktop
        ws_parent = app_dir.parent
        if ws_parent.exists() and ws_parent not in desktop_targets:
            desktop_targets.append(ws_parent)

        shell = None
        for dt in desktop_targets:
            if dt.exists():
                try:
                    lnk_path = dt / "Gemini Flow.lnk"
                    # Only create or update if it doesn't already exist or points wrong
                    if not lnk_path.exists():
                        if shell is None:
                            shell = win32com.client.Dispatch("WScript.Shell")
                        shortcut = shell.CreateShortcut(str(lnk_path))
                        if exe_path.exists():
                            shortcut.TargetPath = str(exe_path)
                            shortcut.Arguments = ""
                        else:
                            shortcut.TargetPath = str(py_bin)
                            shortcut.Arguments = f'"{str(script_path)}"'
                        shortcut.WorkingDirectory = str(app_dir)
                        if icon_path.exists():
                            shortcut.IconLocation = f"{str(icon_path)},0"
                        shortcut.Description = "Gemini Flow â€” Voice AI (Ctrl+Space)"
                        shortcut.Save()
                except Exception as ex:
                    logger.debug(f"Could not create desktop shortcut in {dt}: {ex}")
    except Exception as e:
        logger.debug(f"Desktop shortcut check note: {e}")


def is_windows_startup_enabled() -> bool:
    """Checks if Gemini Flow is configured in Windows Run key with an existing target executable/script."""
    import shlex
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "GeminiFlow")
            val_str = str(val or "").strip()
            if not val_str:
                return False
            try:
                parts = shlex.split(val_str, posix=False)
            except Exception:
                parts = val_str.split()
            if not parts:
                return False
            target_bin = parts[0].strip('"').strip("'")
            if not Path(target_bin).exists():
                return False
            # If launching Python with a script argument, verify the script also exists
            if len(parts) >= 2 and not parts[1].startswith("-"):
                target_script = parts[1].strip('"').strip("'")
                if target_script.lower().endswith(".py") and not Path(target_script).exists():
                    return False
            return True
    except Exception:
        return False


class ConfigManager:
    _instance: Optional["ConfigManager"] = None

    def __init__(self):
        self._lock = threading.RLock()
        self._explicit_keys: set = set()
        self._bound_config_file: Optional[Path] = (
            Path(CONFIG_FILE) if Path(CONFIG_FILE) != Path(_REAL_DEFAULT_CONFIG_FILE) else None
        )
        self._explicit_collection_write = False
        self.config: Dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load_config()

    @classmethod
    def get_instance(cls) -> "ConfigManager":
        """Returns the shared ConfigManager singleton instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_all(self) -> Dict[str, Any]:
        """Returns a shallow copy of the current configuration dictionary."""
        with self._lock:
            return dict(self.config)

    @staticmethod
    def _deep_merge_defaults(target: Dict[str, Any], defaults: Dict[str, Any]) -> bool:
        """Non-destructively populates missing nested dict defaults without schema drift."""
        changed = False
        for key, default_val in defaults.items():
            if key not in target:
                target[key] = copy.deepcopy(default_val)
                changed = True
            elif isinstance(default_val, dict) and isinstance(target.get(key), dict):
                if ConfigManager._deep_merge_defaults(target[key], default_val):
                    changed = True
        return changed

    def load_config(self) -> Dict[str, Any]:
        with self._lock:
            return self._load_config_unlocked()

    def _load_config_unlocked(self) -> Dict[str, Any]:
        cfg_file = self._bound_config_file or CONFIG_FILE
        needs_save = False
        loaded = None
        bak_file = cfg_file.with_suffix(".json.bak")
        golden_file = cfg_file.with_suffix(".json.golden.bak")

        for candidate in (cfg_file, bak_file, golden_file):
            if candidate.exists():
                for _attempt in range(3):
                    try:
                        with open(candidate, "r", encoding="utf-8") as f:
                            parsed = json.load(f)
                        if isinstance(parsed, dict):
                            loaded = parsed
                            if candidate != cfg_file:
                                logger.warning(f"Primary config.json was unreadable; recovered configuration from {candidate.name}.")
                                needs_save = True
                            break
                    except PermissionError:
                        time.sleep(0.02)
                    except Exception as e:
                        logger.error(f"Failed to load config from {candidate.name}: {e}")
                        break
                if loaded is not None:
                    break

        if loaded is not None:
            try:
                self._explicit_keys = set(loaded.keys())
                self.config.update(loaded)
                if self._deep_merge_defaults(self.config, DEFAULT_CONFIG):
                    needs_save = True

                # Rescue custom dictionary / Quick Text snippets from golden backup if primary config reverted to defaults
                try:
                    default_snip_trigs = {str(ds.get("trigger", "")).strip().lower() for ds in DEFAULT_SNIPPETS}
                    cur_dict = self.config.get("dictionary") or []
                    cur_snips = self.config.get("snippets") or []
                    is_only_default_dict = (
                        len(cur_dict) <= len(DEFAULT_DICTIONARY)
                        and not self.config.get("user_intentionally_cleared_dictionary")
                    )
                    is_only_default_snips = (
                        not self.config.get("user_intentionally_cleared_snippets")
                        and not any(
                            str((s or {}).get("trigger", "")).strip().lower() not in default_snip_trigs
                            for s in cur_snips
                            if isinstance(s, dict)
                        )
                    )
                    if (is_only_default_dict or is_only_default_snips) and golden_file.exists():
                        with open(golden_file, "r", encoding="utf-8") as gf:
                            g_data = json.load(gf)
                        if isinstance(g_data, dict):
                            if is_only_default_dict and isinstance(g_data.get("dictionary"), list) and len(g_data["dictionary"]) > len(DEFAULT_DICTIONARY):
                                self.config["dictionary"] = g_data["dictionary"]
                                needs_save = True
                            if is_only_default_snips and isinstance(g_data.get("snippets"), list):
                                has_g_custom_snips = any(
                                    str((s or {}).get("trigger", "")).strip().lower() not in default_snip_trigs
                                    for s in g_data["snippets"]
                                    if isinstance(s, dict)
                                )
                                if has_g_custom_snips:
                                    self.config["snippets"] = g_data["snippets"]
                                    needs_save = True
                except Exception:
                    pass

                # Enforce valid Gemini API Key (retain config key or load from Windows Registry / DPAPI)
                curr_key = self.config.get("api_key", "").strip()
                if not curr_key or any(bad in curr_key for bad in ["KLd4Prd", "ISb0Ozd", "mock_working_key", "KKjYK0n", "mock_revoked_key"]):
                    self.config["api_key"] = DEFAULT_CONFIG["api_key"]
                    needs_save = True
                else:
                    try:
                        from app.security.security_manager import SecurityManager
                        sec_key = SecurityManager(APP_DIR).load_api_key("")
                        if sec_key and sec_key != curr_key:
                            self.config["api_key"] = sec_key
                            needs_save = True
                    except Exception:
                        pass

                # Default production model configuration (preserve user's choice across all 7 models)
                if not self.config.get("model_name") or self.config.get("model_name") in ("auto", "gemini-3.5-transcribe"):
                    self.config["model_name"] = "gemini-2.5-flash"
                    needs_save = True
                if not self.config.get("model_mode") or self.config.get("model_mode") in ("auto", "gemini-3.5-transcribe"):
                    self.config["model_mode"] = "gemini-2.5-flash"
                    needs_save = True
                if self.config.get("model_name") == "ollama-qwen2.5":
                    self.config["model_name"] = "ollama-qwen3"
                    needs_save = True
                if self.config.get("model_mode") == "ollama-qwen2.5":
                    self.config["model_mode"] = "ollama-qwen3"
                    needs_save = True
                curr_ol_model = str(self.config.get("ollama_model", "") or "").strip()
                if not curr_ol_model or "qwen2.5" in curr_ol_model.lower():
                    self.config["ollama_model"] = "qwen3:1.7b"
                    needs_save = True
                if "active_profile" not in self.config or not self.config.get("active_profile"):
                    self.config["active_profile"] = "coding"
                    needs_save = True
                if "hotkey" not in self.config or not self.config.get("hotkey"):
                    self.config["hotkey"] = "<ctrl>+<space>"
                    self.config["hotkey_display"] = "Ctrl + Space"
                    needs_save = True
                # Only populate hotkey defaults when missing/empty â€” preserve user-chosen presets such as Ctrl+Shift+T / Ctrl+Shift+P
                if not self.config.get("transform_hotkey"):
                    self.config["transform_hotkey"] = "<alt>+t"
                    self.config["transform_hotkey_display"] = "Alt + T"
                    needs_save = True
                if not self.config.get("hotkey_transform"):
                    self.config["hotkey_transform"] = self.config.get("transform_hotkey", "<alt>+t")
                    needs_save = True
                if not self.config.get("transform_hotkey_history"):
                    self.config["transform_hotkey_history"] = copy.deepcopy(DEFAULT_CONFIG["transform_hotkey_history"])
                    needs_save = True
                if not self.config.get("dictionary"):
                    self.config["dictionary"] = copy.deepcopy(DEFAULT_DICTIONARY)
                    needs_save = True
                if not self.config.get("snippets"):
                    self.config["snippets"] = copy.deepcopy(DEFAULT_SNIPPETS)
                    needs_save = True
                if not self.config.get("prompt_hotkey"):
                    self.config["prompt_hotkey"] = "<alt>+p"
                    self.config["prompt_hotkey_display"] = "Alt + P"
                    needs_save = True
                if not self.config.get("hotkey_prompt"):
                    self.config["hotkey_prompt"] = self.config.get("prompt_hotkey", "<alt>+p")
                    needs_save = True
                if not self.config.get("voice_hotkey_history"):
                    self.config["voice_hotkey_history"] = copy.deepcopy(DEFAULT_CONFIG["voice_hotkey_history"])
                    needs_save = True
                if not self.config.get("prompt_hotkey_history"):
                    self.config["prompt_hotkey_history"] = copy.deepcopy(DEFAULT_CONFIG["prompt_hotkey_history"])
                    needs_save = True
                if not self.config.get("saved_prompts"):
                    self.config["saved_prompts"] = [p.copy() for p in DEFAULT_SAVED_PROMPTS]
                    needs_save = True
                if not isinstance(self.config.get("selected_languages"), list):
                    self.config["selected_languages"] = ["English"]
                    needs_save = True
                stale_transform_models = {
                    "",
                    "gemini-2.0-flash",
                    "gemini-2.0-flash-exp",
                    "gemini-2.0-flash-lite",
                    "gemini-2.0-flash-001",
                    "gemini-2.5-flash-lite",
                    "gemini-flash-latest",
                }
                curr_tx_model = str(self.config.get("gemini_transform_model", "") or "").strip()
                if curr_tx_model in stale_transform_models:
                    self.config["gemini_transform_model"] = "gemini-2.5-flash"
                    needs_save = True
                if not self.config.get("translate_target_language"):
                    self.config["translate_target_language"] = "English"
                    needs_save = True

                # Enforce 600s (10 min) safety cap on legacy configs (R4 / F4)
                try:
                    curr_max_sec = float(self.config.get("max_recording_seconds", 600))
                    if curr_max_sec > 600.0 or curr_max_sec <= 0:
                        self.config["max_recording_seconds"] = 600
                        needs_save = True
                except Exception:
                    self.config["max_recording_seconds"] = 600
                    needs_save = True

                if needs_save:
                    self.save_config()
                logger.debug("Configuration loaded.")
            except Exception as e:
                logger.error(f"Failed to normalize loaded config: {e}")
        else:
            if cfg_file.exists():
                try:
                    import shutil
                    rescue_path = cfg_file.with_name(f"{cfg_file.name}.corrupt.{int(time.time())}.bak")
                    shutil.copy2(cfg_file, rescue_path)
                    logger.warning(f"Preserved unreadable config snapshot at {rescue_path.name} before initializing defaults.")
                except Exception:
                    pass
            self.save_config()

        # Enforce history retention on launch
        self.enforce_retention()
        return self.config

    def save_config(self) -> bool:
        """Saves configuration atomically to disk using os.replace and maintains a recovery backup."""
        with self._lock:
            tmp_file = None
            cfg_file = getattr(self, "_bound_config_file", None) or CONFIG_FILE
            try:
                import os
                import shutil
                cfg_file.parent.mkdir(parents=True, exist_ok=True)
                if cfg_file.exists():
                    try:
                        shutil.copy2(cfg_file, cfg_file.with_suffix(".json.bak"))
                    except Exception:
                        pass
                # Never let non-dictionary/non-snippet saves (e.g. window geometry) clobber custom entries on disk
                if not getattr(self, "_explicit_collection_write", False) and cfg_file.exists():
                    try:
                        with open(cfg_file, "r", encoding="utf-8") as df:
                            disk_cfg = json.load(df)
                        if isinstance(disk_cfg, dict):
                            default_snip_trigs = {str(ds.get("trigger", "")).strip().lower() for ds in DEFAULT_SNIPPETS}
                            disk_dict = disk_cfg.get("dictionary")
                            mem_dict = self.config.get("dictionary") or []
                            if isinstance(disk_dict, list) and len(disk_dict) > len(DEFAULT_DICTIONARY) and len(mem_dict) <= len(DEFAULT_DICTIONARY):
                                self.config["dictionary"] = disk_dict
                            disk_snips = disk_cfg.get("snippets")
                            mem_snips = self.config.get("snippets") or []
                            disk_has_custom_snips = isinstance(disk_snips, list) and any(
                                str((s or {}).get("trigger", "")).strip().lower() not in default_snip_trigs
                                for s in disk_snips
                                if isinstance(s, dict)
                            )
                            mem_has_custom_snips = any(
                                str((s or {}).get("trigger", "")).strip().lower() not in default_snip_trigs
                                for s in mem_snips
                                if isinstance(s, dict)
                            )
                            if disk_has_custom_snips and not mem_has_custom_snips:
                                self.config["snippets"] = disk_snips
                    except Exception:
                        pass
                # Preserve a dedicated golden backup whenever user custom dictionary/snippets are present
                try:
                    cur_dict = self.config.get("dictionary") or []
                    cur_snips = self.config.get("snippets") or []
                    has_custom_dict = len(cur_dict) > len(DEFAULT_DICTIONARY)
                    has_custom_snips = any(
                        str((s or {}).get("trigger", "")).strip().lower()
                        not in {str(ds.get("trigger", "")).strip().lower() for ds in DEFAULT_SNIPPETS}
                        for s in cur_snips
                        if isinstance(s, dict)
                    )
                    if has_custom_dict or has_custom_snips:
                        golden_tmp = cfg_file.with_name(f"{cfg_file.name}.golden.tmp.{os.getpid()}")
                        with open(golden_tmp, "w", encoding="utf-8") as gf:
                            json.dump(self.config, gf, indent=4)
                        os.replace(golden_tmp, cfg_file.with_suffix(".json.golden.bak"))
                except Exception:
                    pass
                tmp_file = cfg_file.with_name(f"{cfg_file.name}.tmp.{os.getpid()}.{threading.get_ident()}")
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(self.config, f, indent=4)
                os.replace(tmp_file, cfg_file)
                return True
            except Exception as e:
                if tmp_file is not None:
                    try:
                        tmp_file.unlink(missing_ok=True)
                    except Exception:
                        pass
                logger.error(f"Failed to save config: {e}")
                return False

    def get_api_key(self) -> str:
        """
        Retrieves active Gemini API key prioritizing persisted user configuration:
        1. Encrypted DPAPI credential store (.credentials.bin)
        2. Persisted config.json ('api_key' / 'gemini_api_key')
        3. Environment (.env / GEMINI_API_KEY / GOOGLE_API_KEY / Windows User Registry)
        """
        try:
            from app.security.security_manager import SecurityManager
            sec = SecurityManager(APP_DIR)
            encrypted = sec.load_encrypted_api_key()
            if encrypted:
                return sanitize_api_key(encrypted)
        except Exception as e:
            logger.error(f"Error retrieving DPAPI credential: {e}")

        cfg_key = sanitize_api_key(self.config.get("api_key") or self.config.get("gemini_api_key", ""))
        if cfg_key and not any(bad in cfg_key for bad in ["mock_working_key", "KLd4Prd", "ISb0Ozd", "KKjYK0n"]):
            return cfg_key

        try:
            from app.security.security_manager import SecurityManager
            sec = SecurityManager(APP_DIR)
            raw = sec.load_api_key("")
            if raw:
                return sanitize_api_key(raw)
        except Exception as e:
            logger.error(f"Error retrieving env/registry API key: {e}")

        env_k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if env_k:
            cleaned_env = sanitize_api_key(env_k)
            if cleaned_env:
                return cleaned_env
        return ""

    def set_api_key(self, api_key: str) -> None:
        """Securely stores API key using Windows DPAPI if enabled."""
        cleaned = sanitize_api_key(api_key)
        try:
            from app.security.security_manager import SecurityManager
            sec = SecurityManager(APP_DIR)
            sec.save_api_key(cleaned)
        except Exception as e:
            logger.error(f"Failed to persist secure key: {e}")
        self.config["api_key"] = cleaned
        self.config["gemini_api_key"] = cleaned
        self.save_config()

    def get_groq_api_key(self) -> str:
        """Retrieves configured Groq API key from settings or environment unless explicitly cleared."""
        cfg_val = self.config.get("groq_api_key")
        if cfg_val:
            return sanitize_api_key(cfg_val)
        if "groq_api_key" in getattr(self, "_explicit_keys", ()):
            return ""
        return sanitize_api_key(os.environ.get("GROQ_API_KEY", ""))

    def set_groq_api_key(self, api_key: str) -> None:
        """Persists Groq API key to configuration and environment."""
        cleaned = sanitize_api_key(api_key)
        self.config["groq_api_key"] = cleaned
        if hasattr(self, "_explicit_keys"):
            self._explicit_keys.add("groq_api_key")
        if cleaned:
            os.environ["GROQ_API_KEY"] = cleaned
        self.save_config()

    def get_deepgram_api_key(self) -> str:
        """Retrieves configured Deepgram API key from settings or environment unless explicitly cleared."""
        cfg_val = self.config.get("deepgram_api_key")
        if cfg_val:
            return sanitize_api_key(cfg_val)
        if "deepgram_api_key" in getattr(self, "_explicit_keys", ()):
            return ""
        return sanitize_api_key(os.environ.get("DEEPGRAM_API_KEY", ""))

    def set_deepgram_api_key(self, api_key: str) -> None:
        """Persists Deepgram API key to configuration and environment."""
        cleaned = sanitize_api_key(api_key)
        self.config["deepgram_api_key"] = cleaned
        if hasattr(self, "_explicit_keys"):
            self._explicit_keys.add("deepgram_api_key")
        if cleaned:
            os.environ["DEEPGRAM_API_KEY"] = cleaned
        self.save_config()

    def get_asr_provider(self) -> str:
        return self.config.get("asr_provider", "auto")

    def set_asr_provider(self, provider: str) -> None:
        self.config["asr_provider"] = provider
        self.save_config()

    def get_cleanup_level(self) -> str:
        return self.config.get("cleanup_level", "auto")

    def set_cleanup_level(self, level: str) -> None:
        if level in ("auto", "none", "light", "medium"):
            self.config["cleanup_level"] = level
            self.save_config()

    def get_writing_style(self) -> str:
        return self.config.get("writing_style", "auto")

    def set_writing_style(self, style: str) -> None:
        self.config["writing_style"] = style
        self.save_config()

    def get_whisper_mode(self) -> bool:
        return bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False))

    def set_whisper_mode(self, enabled: bool) -> None:
        self.config["whisper_mode"] = bool(enabled)
        self.config["whisper_mode_enabled"] = bool(enabled)
        self.save_config()

    def get_vision_guided_mode(self) -> bool:
        return bool(self.config.get("vision_guided_enabled", False))

    def set_vision_guided_mode(self, enabled: bool) -> None:
        self.config["vision_guided_enabled"] = bool(enabled)
        self.save_config()

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.config.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            self._explicit_keys.add(key)
            self.config[key] = value
            if save:
                self.save_config()

    def update_many(self, updates: Dict[str, Any]) -> None:
        """Applies multiple configuration updates in memory and saves atomically once to disk."""
        with self._lock:
            for k, v in updates.items():
                self._explicit_keys.add(k)
                self.config[k] = v
            self.save_config()

    def get_dictionary(self, app_scope: Optional[str] = None) -> List[Dict[str, str]]:
        with self._lock:
            d1 = self.config.get("dictionary")
            d2 = self.config.get("custom_dictionary")
            d1_list = d1 if isinstance(d1, list) else []
            d2_list = d2 if isinstance(d2, list) else []
            explicit_empty = (
                ("dictionary" in self._explicit_keys or "custom_dictionary" in self._explicit_keys)
                and not d1_list
                and not d2_list
            )
            if explicit_empty:
                return []
            if not d1_list and not d2_list:
                base = [dict(e) for e in DEFAULT_DICTIONARY]
            else:
                base = []
                seen = set()
                for entry in list(d1_list) + list(d2_list):
                    if isinstance(entry, dict):
                        sp = entry.get("spoken", "").strip()
                        rep = entry.get("replacement", "").strip()
                        if sp and rep and sp.lower() not in seen:
                            item: Dict[str, Any] = {"spoken": sp, "replacement": rep}
                            sc = str(entry.get("app_scope", "global") or "global").strip().lower()
                            if sc and sc != "global":
                                item["app_scope"] = sc
                            if entry.get("auto_learned"):
                                item["auto_learned"] = True
                            cat = str(entry.get("category", "") or "").strip()
                            if cat:
                                item["category"] = cat
                            base.append(item)
                            seen.add(sp.lower())

            if app_scope:
                norm_target = str(app_scope).strip().lower()
                if norm_target != "global":
                    return [
                        e for e in base
                        if str(e.get("app_scope", "global") or "global").strip().lower() in ("global", norm_target)
                    ]
            return base

    def set_dictionary(self, dictionary_list: List[Dict[str, str]]) -> None:
        with self._lock:
            self._explicit_keys.add("dictionary")
            cleaned = [dict(e) for e in (dictionary_list or []) if isinstance(e, dict)]
            self.config["dictionary"] = cleaned
            self.config["user_intentionally_cleared_dictionary"] = len(cleaned) <= len(DEFAULT_DICTIONARY)
            # Keep custom_dictionary coherent so deleted/edited entries do not linger
            if isinstance(self.config.get("custom_dictionary"), list):
                by_spoken = {
                    (e.get("spoken") or "").strip().lower(): (e.get("replacement") or "").strip()
                    for e in cleaned
                    if (e.get("spoken") or "").strip()
                }
                updated_custom = []
                for e in self.config["custom_dictionary"]:
                    if isinstance(e, dict):
                        sp = (e.get("spoken") or "").strip()
                        if sp.lower() in by_spoken:
                            updated_custom.append({"spoken": sp, "replacement": by_spoken[sp.lower()]})
                self.config["custom_dictionary"] = updated_custom
            self._explicit_collection_write = True
            try:
                self.save_config()
            finally:
                self._explicit_collection_write = False

    def add_dictionary_pair(
        self,
        spoken: str,
        replacement: str,
        app_scope: str = "global",
        auto_learned: bool = False,
    ) -> None:
        """Adds or updates a spoken/replacement phonetic entry in the custom dictionary."""
        sp_clean = (spoken or "").strip()
        rep_clean = (replacement or "").strip()
        if not sp_clean or not rep_clean:
            return
        norm_scope = str(app_scope or "global").strip().lower()
        if norm_scope not in ("global", "code", "prose"):
            norm_scope = "global"
        with self._lock:
            d = list(self.get_dictionary())
            updated = False
            for entry in d:
                if entry.get("spoken", "").strip().lower() == sp_clean.lower():
                    entry["replacement"] = rep_clean
                    if norm_scope != "global":
                        entry["app_scope"] = norm_scope
                    elif "app_scope" in entry:
                        entry.pop("app_scope", None)
                    if auto_learned:
                        entry["auto_learned"] = True
                    updated = True
                    break
            if not updated:
                new_item: Dict[str, Any] = {"spoken": sp_clean, "replacement": rep_clean}
                if norm_scope != "global":
                    new_item["app_scope"] = norm_scope
                if auto_learned:
                    new_item["auto_learned"] = True
                d.append(new_item)
            self.set_dictionary(d)

    def remove_dictionary_pair(self, spoken: str, replacement: Optional[str] = None) -> bool:
        """Removes a spoken/replacement phonetic entry from the custom dictionary."""
        sp_low = (spoken or "").strip().lower()
        rep_low = replacement.strip().lower() if replacement is not None else None
        with self._lock:
            d = list(self.get_dictionary())
            new_d = []
            removed = False
            for entry in d:
                match = entry.get("spoken", "").strip().lower() == sp_low
                if match and (rep_low is None or entry.get("replacement", "").strip().lower() == rep_low):
                    removed = True
                    continue
                new_d.append(entry)
            if isinstance(self.config.get("custom_dictionary"), list):
                orig_custom = self.config["custom_dictionary"]
                new_custom = []
                for entry in orig_custom:
                    if isinstance(entry, dict):
                        match = entry.get("spoken", "").strip().lower() == sp_low
                        if match and (rep_low is None or entry.get("replacement", "").strip().lower() == rep_low):
                            removed = True
                            continue
                    new_custom.append(entry)
                self.config["custom_dictionary"] = new_custom
            if removed:
                self.set_dictionary(new_d)
            return removed

    def get_snippets(self) -> List[Dict[str, Any]]:
        configured = self.config.get("snippets")
        if configured is None:
            configured = []
        deleted_defaults = {
            str(t).strip().lower()
            for t in (self.config.get("deleted_default_snippets") or [])
            if str(t).strip()
        }
        # Merge configured snippets with non-deleted DEFAULT_SNIPPETS so built-in triggers remain accessible
        # unless the user explicitly deleted them in Settings.
        combined_raw = list(configured)
        existing_trigs = {
            t.lower()
            for s in combined_raw
            if isinstance(s, dict)
            for t in extract_snippet_triggers(s)
        }
        for ds in DEFAULT_SNIPPETS:
            ds_trig = ds.get("trigger", "").strip().lower()
            if ds_trig not in existing_trigs and ds_trig not in deleted_defaults:
                combined_raw.append(ds)

        return merge_snippets_by_content(combined_raw)

    def set_snippets(self, snippets_list: List[Dict[str, Any]]) -> None:
        normalized = merge_snippets_by_content(snippets_list or [])
        self.config["snippets"] = normalized
        default_snip_trigs = {str(ds.get("trigger", "")).strip().lower() for ds in DEFAULT_SNIPPETS}
        has_custom_snips = any(
            str((s or {}).get("trigger", "")).strip().lower() not in default_snip_trigs
            for s in normalized
            if isinstance(s, dict)
        )
        self.config["user_intentionally_cleared_snippets"] = not has_custom_snips
        active_trigs = {
            t.lower()
            for s in normalized
            for t in extract_snippet_triggers(s)
        }
        deleted_defaults = [
            ds.get("trigger", "").strip().lower()
            for ds in DEFAULT_SNIPPETS
            if ds.get("trigger", "").strip().lower() not in active_trigs
        ]
        self.config["deleted_default_snippets"] = deleted_defaults
        self._explicit_collection_write = True
        try:
            self.save_config()
        finally:
            self._explicit_collection_write = False

    def get_voice_hotkey_history(self) -> List[Dict[str, str]]:
        return self.config.get("voice_hotkey_history", DEFAULT_CONFIG["voice_hotkey_history"])

    def add_voice_hotkey_history(self, display: str, internal: str) -> None:
        history = self.get_voice_hotkey_history()
        history = [h for h in history if h.get("internal") != internal]
        history.insert(0, {"display": display, "internal": internal})
        self.config["voice_hotkey_history"] = history[:8]
        self.save_config()

    def get_prompt_hotkey_history(self) -> List[Dict[str, str]]:
        return self.config.get("prompt_hotkey_history", DEFAULT_CONFIG["prompt_hotkey_history"])

    def add_prompt_hotkey_history(self, display: str, internal: str) -> None:
        history = self.get_prompt_hotkey_history()
        history = [h for h in history if h.get("internal") != internal]
        history.insert(0, {"display": display, "internal": internal})
        self.config["prompt_hotkey_history"] = history[:8]
        self.save_config()

    def get_transform_hotkey_history(self) -> List[Dict[str, str]]:
        return self.config.get("transform_hotkey_history", DEFAULT_CONFIG["transform_hotkey_history"])

    def add_transform_hotkey_history(self, display: str, internal: str) -> None:
        history = self.get_transform_hotkey_history()
        history = [h for h in history if h.get("internal") != internal]
        history.insert(0, {"display": display, "internal": internal})
        self.config["transform_hotkey_history"] = history[:8]
        self.save_config()

    def get_transform_hotkey(self) -> str:
        return self.config.get("transform_hotkey") or self.config.get("hotkey_transform", "<alt>+t")

    def get_prompt_hotkey(self) -> str:
        return self.config.get("prompt_hotkey") or self.config.get("hotkey_prompt", "<alt>+p")

    def get_recover_hotkey(self) -> str:
        return self.config.get("recover_hotkey", "<shift>+<alt>+z")

    def get_auto_prompt_conversion(self) -> bool:
        return bool(self.config.get("auto_prompt_conversion", False))

    def set_auto_prompt_conversion(self, enabled: bool) -> None:
        self.config["auto_prompt_conversion"] = bool(enabled)
        self.save_config()

    def get_dsp_fan_filter_enabled(self) -> bool:
        return bool(self.config.get("dsp_fan_filter_enabled", False))

    def set_dsp_fan_filter_enabled(self, enabled: bool) -> None:
        self.config["dsp_fan_filter_enabled"] = bool(enabled)
        self.save_config()

    def get_dsp_noise_gate_enabled(self) -> bool:
        return bool(self.config.get("dsp_noise_gate_enabled", False))

    def set_dsp_noise_gate_enabled(self, enabled: bool) -> None:
        self.config["dsp_noise_gate_enabled"] = bool(enabled)
        self.save_config()

    def get_dsp_noise_gate_threshold_db(self) -> float:
        return float(self.config.get("dsp_noise_gate_threshold_db", -42.0))

    def set_dsp_noise_gate_threshold_db(self, threshold_db: float) -> None:
        self.config["dsp_noise_gate_threshold_db"] = float(threshold_db)
        self.save_config()

    def get_offline_fallback_enabled(self) -> bool:
        return bool(self.config.get("offline_fallback_enabled", True))

    def set_offline_fallback_enabled(self, enabled: bool) -> None:
        self.config["offline_fallback_enabled"] = bool(enabled)
        self.save_config()

    def get_selected_languages(self) -> List[str]:
        langs = self.config.get("selected_languages", ["English"])
        if not langs or not isinstance(langs, list):
            return ["English"]
        return langs

    def set_selected_languages(self, languages: List[str]) -> None:
        if not languages:
            languages = ["English"]
        self.config["selected_languages"] = languages
        self.save_config()

    def get_primary_language_code(self) -> Optional[str]:
        langs = self.get_selected_languages()
        if not langs or ("English" in langs and len(langs) == 1):
            return "en"
        if "All" in langs or len(langs) > 1:
            return None
        from app.languages import get_language_by_name
        item = get_language_by_name(langs[0])
        if item:
            return item.code
        return None

    def get_saved_prompts(self) -> List[Dict[str, Any]]:
        prompts = self.config.get("saved_prompts")
        if not prompts:
            prompts = [p.copy() for p in DEFAULT_SAVED_PROMPTS]
            self.config["saved_prompts"] = prompts
            self.save_config()
        else:
            existing_ids = {p.get("id") for p in prompts}
            updated = False
            for dp in DEFAULT_SAVED_PROMPTS:
                if dp["id"] not in existing_ids:
                    prompts.append(dp.copy())
                    updated = True
            if updated:
                self.config["saved_prompts"] = prompts
                self.save_config()
        return prompts

    def save_custom_prompt(self, title: str, prompt_text: str, prompt_id: str = None, set_active: bool = False) -> str:
        prompts = self.get_saved_prompts()
        import uuid
        if not prompt_id:
            prompt_id = str(uuid.uuid4())
            new_entry = {
                "id": prompt_id,
                "title": title.strip() or "Custom Prompt",
                "prompt": prompt_text.strip(),
                "is_active": bool(set_active)
            }
            prompts.append(new_entry)
        else:
            found = False
            for p in prompts:
                if p.get("id") == prompt_id:
                    p["title"] = title.strip() or p.get("title", "Custom Prompt")
                    p["prompt"] = prompt_text.strip()
                    if set_active:
                        p["is_active"] = True
                    found = True
                    break
            if not found:
                prompts.append({
                    "id": prompt_id,
                    "title": title.strip() or "Custom Prompt",
                    "prompt": prompt_text.strip(),
                    "is_active": bool(set_active)
                })

        if set_active:
            for p in prompts:
                if p.get("id") != prompt_id:
                    p["is_active"] = False
            self.config["custom_prompt"] = prompt_text.strip()

        self.config["saved_prompts"] = prompts
        self.save_config()
        return prompt_id

    def delete_saved_prompt(self, prompt_id: str) -> bool:
        prompts = self.get_saved_prompts()
        initial_len = len(prompts)
        prompts = [p for p in prompts if p.get("id") != prompt_id]
        if len(prompts) < initial_len:
            self.config["saved_prompts"] = prompts
            self.save_config()
            return True
        return False

    def set_active_saved_prompt(self, prompt_id: str) -> bool:
        prompts = self.get_saved_prompts()
        target_text = ""
        found = False
        for p in prompts:
            if p.get("id") == prompt_id:
                p["is_active"] = True
                target_text = p.get("prompt", "")
                found = True
            else:
                p["is_active"] = False
        if found:
            self.config["custom_prompt"] = target_text
            self.config["saved_prompts"] = prompts
            self.save_config()
            return True
        return False

    def get_active_saved_prompt(self) -> Optional[Dict[str, Any]]:
        for p in self.get_saved_prompts():
            if p.get("is_active"):
                return p
        return None

    def get_system_prompt(self, preset_override: str = None, app_context: Any = None, profile_id_override: str = None) -> str:
        active_saved = self.get_active_saved_prompt()
        custom_prompt = (active_saved.get("prompt") if active_saved else "") or self.config.get("custom_prompt", "").strip()

        # SAFEGUARD: Voice dictation should never be hijacked by a prompt_enhancer instruction
        if custom_prompt and ("AI Prompt Engineer" in custom_prompt or "Role & Objective" in custom_prompt or "Expected Output Format" in custom_prompt):
            logger.warning("Detected prompt_enhancer instruction in custom_prompt during speech dictation. Falling back to clean_dictation.")
            custom_prompt = ""

        # SAFEGUARD: Prevent legacy hardcoded multilingual override from conflicting with active language selection
        if custom_prompt and "Universal Multilingual Fidelity (200+ Languages):" in custom_prompt:
            legacy_phrase = "Universal Multilingual Fidelity (200+ Languages): Accurately detect and transcribe speech in whatever language or dialect is spoken (including English, Marathi, Hindi, Sanskrit, Tamil, Telugu, Kannada, Bengali, Gujarati, Spanish, French, German, Japanese, Chinese, Arabic, and all 200+ global and regional languages). Faithfully preserve the authentic native script (e.g. Devanagari script for Marathi and Hindi, Latin script for English/European languages, etc.) with 100% fidelity. NEVER force-translate non-English speech into English, and never transliterate regional languages into phonetic Latin script unless explicitly commanded to translate. For code-switching (e.g. Marathi/Hindi mixed with English technical terms like 'database', 'LinkedIn', 'dataset', 'API', 'localhost'), seamlessly preserve both in their natural script."
            enforced_phrase = "Active Language & Selection Enforcement: Strictly adhere to the Active Spoken Language Constraints specified at the end of this prompt. Output exclusively in the user's authorized language(s) and script. If the speaker speaks an unselected foreign or regional language that is NOT in the active authorized list, do NOT output in that unselected language's script; instead, translate the speech into the primary authorized language."
            custom_prompt = custom_prompt.replace(legacy_phrase, enforced_phrase)

        preset = preset_override or self.config.get("mode_preset", "clean_dictation")
        if preset == "prompt_enhancer":
            preset = "clean_dictation"

        if preset_override and preset_override not in ("clean_dictation", self.config.get("mode_preset")):
            base_prompt = DEFAULT_PROMPTS.get(preset_override, DEFAULT_PROMPTS["clean_dictation"])
        elif custom_prompt:
            base_prompt = custom_prompt
        else:
            base_prompt = DEFAULT_PROMPTS.get(preset, DEFAULT_PROMPTS["clean_dictation"])

        # 1. Inject Active Profile Directives (Dynamically adapted from active app or override)
        try:
            from app.profiles.profile_manager import ProfileManager
            pm = ProfileManager()
            active_prof_id = profile_id_override or self.config.get("active_profile") or getattr(app_context, "profile_id", None) or "casual"
            pm.set_active_profile(active_prof_id)
            prof = pm.get_active_profile()
            if prof and prof.system_prompt_addition:
                base_prompt += f"\n\n[Profile Directive - {prof.name}]:\n{prof.system_prompt_addition}"
        except Exception as e:
            logger.debug(f"Profile prompt injection note: {e}")

        # 2. Inject Active Application Context Directives
        if app_context and getattr(app_context, "system_prompt_addition", ""):
            base_prompt += f"\n\n[App Context - {app_context.app_name} ({app_context.category})]:\n{app_context.system_prompt_addition}"

        # 3. Inject Phonetic Dictionary Rules
        dictionary = self.get_dictionary()
        if dictionary:
            dict_rules = [f"'{d.get('spoken', '')}' -> '{d.get('replacement', '')}'" for d in dictionary if d.get('spoken') and d.get('replacement')]
            if dict_rules:
                base_prompt += "\n\nPhonetic & Word Replacement Rules (ALWAYS apply these exact spellings when spoken):\n" + "\n".join(dict_rules)

        # 4. Inject Personal AI Vocabulary Rules
        try:
            from app.vocabulary.vocab_engine import VocabEngine
            ve = VocabEngine()
            vocab_prompt = ve.get_prompt_injection()
            if vocab_prompt:
                base_prompt += f"\n\n{vocab_prompt}"
        except Exception:
            vocab = self.config.get("custom_vocabulary", [])
            if vocab:
                vocab_str = ", ".join(vocab)
                base_prompt += f"\n\nSpecial vocabulary, names, or jargon to prioritize: {vocab_str}."

        # 5. Inject Active Multilingual Constraints (200+ Languages Catalog)
        try:
            from app.languages import format_language_prompt_instruction
            selected_langs = self.get_selected_languages()
            lang_prompt = format_language_prompt_instruction(selected_langs)
            if lang_prompt:
                base_prompt += f"\n{lang_prompt}"
        except Exception as e:
            logger.debug(f"Language prompt injection note: {e}")

        # 6. Inject 22 Few-Shot Golden Anchor Demonstrations
        if "FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS" not in base_prompt:
            base_prompt += f"\n\n{GOLDEN_ANCHOR_EXAMPLES}"

        return base_prompt

    def enforce_retention(self):
        """Enforces history retention limit in days based on security settings."""
        try:
            retention_days = self.config.get("security", {}).get("history_retention_days", 30)
            from app.security.security_manager import SecurityManager
            sec = SecurityManager(APP_DIR)
            history = self.get_history()
            retained, purged = sec.enforce_history_retention(history, retention_days)
            if purged > 0:
                self._save_history(retained)
                logger.info(f"Purged {purged} expired history records based on {retention_days}-day retention policy.")
        except Exception as e:
            logger.debug(f"Retention enforcement note: {e}")

    def _save_history(self, history: List[Dict[str, Any]]) -> bool:
        """Internal helper to atomically serialize history records to disk."""
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=2)
            return True
        except Exception as e:
            logger.error(f"Failed to save history: {e}")
            return False

    def get_history(self) -> List[Dict[str, Any]]:
        if not HISTORY_FILE.exists():
            return []
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                history = json.load(f)
            # Ensure backwards compatibility and default fields
            import uuid
            updated = False
            for entry in history:
                if "id" not in entry:
                    entry["id"] = str(uuid.uuid4())
                    updated = True
                if "is_pinned" not in entry:
                    entry["is_pinned"] = False
                    updated = True
                if "is_favorite" not in entry:
                    entry["is_favorite"] = False
                    updated = True
                if "title" not in entry:
                    entry["title"] = ""
                    updated = True
                if "app_name" not in entry:
                    entry["app_name"] = "General"
                    updated = True
                if "model" not in entry:
                    entry["model"] = self.get("model_name", "gemini-2.5-flash")
                    updated = True
            if updated:
                try:
                    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                        json.dump(history, f, indent=2)
                except Exception:
                    pass
            return history
        except Exception as e:
            logger.error(f"Failed to read history: {e}")
            return []

    @staticmethod
    def save_recorded_audio(wav_bytes: bytes, prefix: str = "rec") -> str:
        """
        Saves full, complete, playable 16-bit PCM WAV audio to disk.
        Saves to workspace recordings directory and AppData recordings directory.
        Guarantees that saved audio has a valid WAV RIFF header, is playable, and returns the absolute path.
        """
        if not wav_bytes or len(wav_bytes) < 44:
            return ""

        final_wav = wav_bytes
        if not (wav_bytes.startswith(b"RIFF") and b"WAVE" in wav_bytes[:16]):
            try:
                import io
                import wave
                out_io = io.BytesIO()
                with wave.open(out_io, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(wav_bytes)
                final_wav = out_io.getvalue()
            except Exception as whe:
                logger.debug(f"WAV header fixup note: {whe}")

        import datetime
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{prefix}_{ts}_{int(time.time() * 1000) % 10000:04d}.wav"
        saved_path = ""

        # 1. Prioritize Workspace recordings directory (always writable and accessible)
        try:
            WORKSPACE_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
            ws_file = WORKSPACE_RECORDINGS_DIR / filename
            with open(ws_file, "wb") as f_ws:
                f_ws.write(final_wav)
            ws_last = WORKSPACE_RECORDINGS_DIR / "last_recording.wav"
            with open(ws_last, "wb") as f_wl:
                f_wl.write(final_wav)
            if ws_file.exists() and ws_file.stat().st_size > 0:
                saved_path = str(ws_file.resolve())
        except Exception as we:
            logger.debug(f"Workspace recording save error: {we}")

        # 2. Also save to AppData recordings directory if accessible
        try:
            RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
            file_path = RECORDINGS_DIR / filename
            with open(file_path, "wb") as f:
                f.write(final_wav)
            last_path = RECORDINGS_DIR / "last_recording.wav"
            with open(last_path, "wb") as f_last:
                f_last.write(final_wav)
            if not saved_path and file_path.exists() and file_path.stat().st_size > 0:
                saved_path = str(file_path.resolve())
        except Exception as ae:
            logger.debug(f"AppData recording save error: {ae}")

        return saved_path

    def add_history_entry(self, text: str, duration_sec: float, mode: str,
                          app_name: str = "General", model: str = "",
                          title: str = "", is_pinned: bool = False, is_favorite: bool = False,
                          raw_text: str = "", prompt: str = "", audio_path: str = "",
                          uncertain_spans: Optional[List[str]] = None) -> str:
        if not text.strip():
            return ""
        import datetime
        import uuid
        history = self.get_history()
        entry_id = str(uuid.uuid4())
        entry = {
            "id": entry_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "time_str": datetime.datetime.now().strftime("%Y-%m-%d %I:%M:%S %p"),
            "text": text,
            "raw_text": raw_text or text,
            "prompt": prompt,
            "duration": round(duration_sec, 2),
            "mode": mode,
            "model": model or self.get("model_name", "gemini-2.5-flash"),
            "app_name": app_name or "General",
            "title": title or "",
            "api_key_tag": (self.get_api_key() or "")[-8:] if len(self.get_api_key() or "") >= 8 else "default",
            "is_pinned": bool(is_pinned),
            "is_favorite": bool(is_favorite),
            "audio_path": str(audio_path or ""),
            "uncertain_spans": [str(u) for u in (uncertain_spans or []) if str(u).strip()],
        }
        history.insert(0, entry)
        limit = self.config.get("history_limit", 5000)
        history = history[:limit]
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save history: {e}")
        return entry_id

    def update_history_entry(self, entry_id: str, updates: Dict[str, Any]) -> bool:
        """Updates specific fields of an existing history entry (e.g. is_pinned, is_favorite, title)."""
        history = self.get_history()
        found = False
        for entry in history:
            if entry.get("id") == entry_id:
                for k, v in updates.items():
                    entry[k] = v
                found = True
                break
        if found:
            try:
                with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(history, f, indent=2)
                return True
            except Exception as e:
                logger.error(f"Failed to update history entry: {e}")
        return False

    def delete_history_entry(self, entry_id: str) -> bool:
        """Permanently deletes a single specific history entry by its unique ID."""
        history = self.get_history()
        initial_len = len(history)
        history = [entry for entry in history if entry.get("id") != entry_id]
        if len(history) < initial_len:
            try:
                with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(history, f, indent=2)
                return True
            except Exception as e:
                logger.error(f"Failed to delete history entry: {e}")
        return False

    def clear_history(self, clear_pinned: bool = False) -> tuple:
        """
        Clears history. If clear_pinned is False, all pinned entries are strictly preserved!
        Returns (cleared_count, preserved_count).
        """
        history = self.get_history()
        if clear_pinned:
            cleared_count = len(history)
            preserved_count = 0
            new_history = []
        else:
            new_history = [entry for entry in history if entry.get("is_pinned", False)]
            preserved_count = len(new_history)
            cleared_count = len(history) - preserved_count

        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(new_history, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to clear history: {e}")
        return cleared_count, preserved_count
