"""
Universal Hybrid Auto-Learning Dictionary & Grammar Engine for Gemini Flow.

Combines:
1. Multi-Word Phrase & Grammar Diffing (2-4 word spans alongside single-word fixes)
2. Confidence & Confirmation Gating (instant learn for high-similarity/case fixes, >=2 confirmations for low-similarity/phrase edits)
3. Phonetic Scoring & Priority ASR Prompt Biasing (e.g. kubernetis -> Kubernetes)
4. App-Scoped Learning Rules ('code' vs 'prose' vs 'global')
5. Reversible Undo Safety Net + Strict Privacy & Secret Rejection Guards

Monitors post-paste edits using:
- Primary: Editable-control text-snapshot diffing (CaretContextReader, never on password fields)
- Fallback: Modifier-safe, word-boundary & multi-word-aware keystroke monitor
"""
import re
import time
import ctypes
import difflib
import logging
import threading
from typing import Callable, Optional, Dict, List, Set, Any, Tuple
from pynput import keyboard

logger = logging.getLogger("GeminiFlow.AutoLearner")

_PUNCT_STRIP = ".,;:!?\"'()[]{}"

_NAVIGATION_KEYS = {
    keyboard.Key.left,
    keyboard.Key.right,
    keyboard.Key.up,
    keyboard.Key.down,
    keyboard.Key.home,
    keyboard.Key.end,
    keyboard.Key.page_up,
    keyboard.Key.page_down,
}

_TITLE_PREFIXES = {"mr.", "mrs.", "ms.", "dr.", "sr.", "jr."}

_MODIFIER_KEYS = {
    keyboard.Key.ctrl: "ctrl",
    keyboard.Key.ctrl_l: "ctrl",
    keyboard.Key.ctrl_r: "ctrl",
    keyboard.Key.alt: "alt",
    keyboard.Key.alt_l: "alt",
    keyboard.Key.alt_r: "alt",
    keyboard.Key.cmd: "cmd",
    keyboard.Key.cmd_l: "cmd",
    keyboard.Key.cmd_r: "cmd",
    keyboard.Key.shift: "shift",
    keyboard.Key.shift_l: "shift",
    keyboard.Key.shift_r: "shift",
}
if hasattr(keyboard.Key, "alt_gr"):
    _MODIFIER_KEYS[keyboard.Key.alt_gr] = "alt"

# Security & Privacy patterns: NEVER persist secrets, credentials, or PII tokens
_SECRET_PREFIX_RE = re.compile(
    r'(?:gsk_[A-Za-z0-9_]{8,}|AIza[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{10,}|'
    r'ghp_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9\-]{10,}|Bearer\s+\S+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)',
    re.IGNORECASE,
)
_PII_PATTERN_RE = re.compile(
    r'(?:\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]*?){13,19}\b)',
)
_CODE_APP_HINTS = (
    "code", "cursor", "windsurf", "antigravity", "zed", "cline", "continue",
    "visual studio", "terminal", "powershell", "pwsh", "windowsterminal",
    "cmd", "pycharm", "intellij", "clion", "webstorm", "sublime", "neovim", "vim",
)
_PROSE_APP_HINTS = (
    "gmail", "outlook", "mail", "slack", "whatsapp", "discord", "teams",
    "telegram", "notion", "docs", "google docs", "word", "notepad", "obsidian", "linkedin",
)

# Common English function words, determiners, pronouns, auxiliaries, and greetings
# that must NEVER be auto-learned as global replacement rules (e.g. 'this' -> 'these').
_UNLEARNABLE_STOPWORDS: Set[str] = {
    "a", "an", "the", "this", "that", "these", "those",
    "my", "your", "his", "her", "its", "our", "their",
    "some", "any", "no", "every", "each", "either", "neither",
    "many", "much", "more", "most", "few", "little", "less", "least",
    "all", "both", "half", "several", "such", "other", "another",
    "i", "me", "mine", "you", "yours", "he", "him", "she", "hers", "it",
    "we", "us", "ours", "they", "them", "theirs",
    "myself", "yourself", "himself", "herself", "itself", "ourselves", "themselves",
    "who", "whom", "whose", "which", "what", "whoever", "whichever", "whatever",
    "someone", "somebody", "something", "anyone", "anybody", "anything",
    "everyone", "everybody", "everything", "nothing", "nobody", "none",
    "be", "am", "is", "are", "was", "were", "been", "being",
    "have", "has", "had", "having", "do", "does", "did", "doing", "done",
    "can", "could", "will", "would", "shall", "should", "may", "might", "must",
    "not", "don't", "doesn't", "didn't", "won't", "wouldn't", "can't", "couldn't",
    "isn't", "aren't", "wasn't", "weren't",
    "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "up", "down", "out", "off", "over", "under", "above", "below",
    "into", "onto", "upon", "about", "after", "before", "during", "through",
    "between", "among", "against", "without", "within", "around", "near",
    "since", "until", "till", "while", "when", "where", "why", "how",
    "if", "unless", "although", "though", "because", "as", "than",
    "and", "or", "but", "nor", "so", "yet",
    "just", "only", "very", "too", "also", "even", "still", "already",
    "now", "then", "here", "there", "always", "never", "often", "sometimes",
    "well", "yes", "yeah", "yep", "nope", "ok", "okay",
    "hey", "hi", "hello", "bye", "thanks", "please", "sorry",
}


def _get_foreground_hwnd() -> Optional[int]:
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None
    except Exception:
        return None


def _phonetic_similarity(a: str, b: str) -> Tuple[bool, float]:
    """Computes normalized phonetic key match + SequenceMatcher similarity."""
    a_clean = (a or "").strip()
    b_clean = (b or "").strip()
    sim = difflib.SequenceMatcher(None, a_clean.lower(), b_clean.lower()).ratio()
    if " " not in a_clean and " " not in b_clean:
        try:
            from app.vocabulary.vocab_engine import phonetic_key
            pk_a = phonetic_key(a_clean)
            pk_b = phonetic_key(b_clean)
            if pk_a and pk_b and pk_a == pk_b:
                return True, max(sim, 0.78)
        except Exception:
            pass
    return False, sim


class AutoLearner:
    _active_monitor_thread: Optional[threading.Thread] = None
    _stop_monitor_event = threading.Event()
    _last_learned_pair: Optional[Tuple[str, str]] = None
    _learned_history: List[Tuple[str, str, str]] = []  # [(spoken, replacement, app_scope), ...]
    _pending_candidates: Dict[str, Dict[str, Any]] = {}
    _state_lock = threading.RLock()

    @classmethod
    def stop_monitor(cls) -> None:
        """Signals any active post-paste monitor thread to stop."""
        cls._stop_monitor_event.set()

    @staticmethod
    def is_sensitive_correction(spoken: str, replacement: str) -> bool:
        """
        Strict Security & Privacy Gate:
        Rejects API keys, tokens, JWTs, SSN/card numbers, OS usernames, or high-entropy secrets
        so sensitive material or personal user names are never auto-injected into future prompts.
        """
        import os as _os
        from pathlib import Path as _Path
        os_user_tokens = {
            w.lower()
            for raw_u in (_os.environ.get("USERNAME", ""), _Path.home().name)
            for w in re.findall(r"[A-Za-z0-9]{3,}", str(raw_u or ""))
        }
        for val in (spoken or "", replacement or ""):
            s = val.strip()
            if not s:
                return True
            if _SECRET_PREFIX_RE.search(s) or _PII_PATTERN_RE.search(s):
                return True
            # Reject long unbroken high-entropy tokens (e.g. 24+ alphanumeric/symbol secret without spaces)
            if " " not in s and len(s) >= 24 and sum(c.isdigit() for c in s) >= 4 and sum(c.isalpha() for c in s) >= 4:
                return True
        rep_words = [w.lower() for w in re.findall(r"[A-Za-z0-9]{3,}", (replacement or "").strip())]
        if os_user_tokens and rep_words and all(w in os_user_tokens for w in rep_words):
            return True
        return False

    @staticmethod
    def resolve_app_scope(
        app_name: str = "",
        app_category: str = "",
        spoken: str = "",
        replacement: str = "",
    ) -> str:
        """
        Determines app scope ('code', 'prose', or 'global') for a learned rule:
        - Code identifiers (camelCase, snake_case, CLI flags, dot-paths) or multi-word
          edits inside IDE/terminal apps -> 'code'
        - Multi-word grammar/phrase edits inside prose/chat/email apps -> 'prose'
        - Single-word natural spelling/proper-noun fixes -> 'global'
        """
        cat_low = str(app_category or "").strip().lower()
        name_low = str(app_name or "").strip().lower()

        is_code_app = (
            cat_low in ("dev", "code", "ide", "terminal", "developer")
            or any(h in name_low for h in _CODE_APP_HINTS)
        )
        is_prose_app = (
            cat_low in ("email", "messaging", "chat", "communication", "personal", "docs", "document", "writing")
            or any(h in name_low for h in _PROSE_APP_HINTS)
        )

        rep_clean = (replacement or "").strip()
        sp_clean = (spoken or "").strip()
        is_code_token = bool(
            re.search(r'^[a-z]+[A-Z][A-Za-z0-9]*$|_|^--?[a-zA-Z]|^[A-Za-z0-9_]+\.[A-Za-z0-9_]+$', rep_clean)
        )
        is_multi_word = (" " in sp_clean or " " in rep_clean)

        if is_code_app and (is_code_token or is_multi_word):
            return "code"
        if is_code_token and not is_prose_app:
            return "code"
        if is_multi_word and is_prose_app:
            return "prose"
        return "global"

    @staticmethod
    def is_valid_learning_candidate(spoken: str, replacement: str) -> bool:
        """
        Guards AutoLearner against poisoning the dictionary/vocabulary with:
        - Single-word common English function words / stopwords (e.g. 'this' -> 'these', 'the' -> 'text')
        - Truncated lowercase partial-edit keystroke fragments (e.g. 'does' -> 'ose', 'office' -> 'off')
        - Multi-word phrases composed solely of stopwords
        """
        sp = (spoken or "").strip(_PUNCT_STRIP + " \t\r\n")
        rep = (replacement or "").strip(_PUNCT_STRIP + " \t\r\n")
        if not sp or not rep or sp == rep:
            return False
        if not any(c.isalnum() for c in rep) or len(rep) < 2:
            return False

        sp_low = sp.lower()
        rep_low = rep.lower()
        is_multi = (" " in sp or " " in rep)

        if not is_multi:
            if len(sp) < 2:
                return False
            if sp_low in _UNLEARNABLE_STOPWORDS or rep_low in _UNLEARNABLE_STOPWORDS:
                return False
            # Reject lowercase partial-deletion keystroke fragments (e.g. 'does'->'ose', 'office'->'off')
            if (
                rep.islower()
                and not any(c in rep for c in ("_", "-", ".", "/"))
                and len(rep) <= 4
                and len(sp) >= len(rep) + 2
                and (sp_low.startswith(rep_low) or sp_low.endswith(rep_low) or len(rep) <= 3)
            ):
                return False
            return True

        sp_words = [w.strip(_PUNCT_STRIP).lower() for w in sp.split() if w.strip(_PUNCT_STRIP)]
        rep_words = [w.strip(_PUNCT_STRIP).lower() for w in rep.split() if w.strip(_PUNCT_STRIP)]
        if not sp_words or not rep_words:
            return False
        if all(w in _UNLEARNABLE_STOPWORDS for w in sp_words) and all(w in _UNLEARNABLE_STOPWORDS for w in rep_words):
            return False
        return True

    @classmethod
    def score_correction(cls_or_self, spoken: str, replacement: str) -> Tuple[float, int]:
        """
        Scores a correction pair and determines required confirmations:
        - Exact case fix or high-similarity/phonetic single-word spelling fix (score >= 0.72) -> 1 confirmation (instant)
        - Low-similarity single-word edits (0.45..0.71) or multi-word phrase/grammar edits -> 2 confirmations
        Returns (confidence_score, required_confirmations).
        """
        sp = (spoken or "").strip()
        rep = (replacement or "").strip()
        if not sp or not rep or not AutoLearner.is_valid_learning_candidate(sp, rep):
            return 0.0, 99

        is_multi_word = (" " in sp or " " in rep)
        if not is_multi_word:
            if sp.lower() == rep.lower():
                return 1.0, 1
            phon_match, sim = _phonetic_similarity(sp, rep)
            if sim >= 0.72 or (phon_match and sim >= 0.65):
                return round(sim, 4), 1
            return round(sim, 4), 2

        # Multi-word phrase / grammar correction: require >= 2 confirmations to avoid false positives
        sim = difflib.SequenceMatcher(None, sp.lower(), rep.lower()).ratio()
        return round(sim, 4), 2

    @classmethod
    def evaluate_correction(
        cls,
        words_in_paste: List[str],
        backspace_count: int,
        typed_chars: List[str],
        delete_count: int = 0,
        word_deleted: bool = False,
        cursor_moved: bool = False,
    ) -> Optional[Tuple[str, str]]:
        """
        Pure evaluation logic for detecting manual word & multi-word phrase corrections:
        - Requires delete/backspace activity (backspace_count + delete_count + word_deleted >= 1).
        - Handles trailing punctuation, Space-separated continuation, and control-char filtering.
        - Uses phonetic key + difflib.SequenceMatcher similarity + case/prefix/length bonuses.
        - Supports partial suffix reconstruction (e.g. backspacing 'tis' and typing 'tes' on 'kubernetes').
        - Supports multi-word trailing phrase replacement when >= 2 words were deleted and retyped.
        - Guards against mid-word cursor navigation corruption when no snapshot diff is available.
        Returns (target_word_or_phrase, new_word_or_phrase) or None.
        """
        bs_count = int(backspace_count or 0)
        del_count = int(delete_count or 0)
        total_deletes = bs_count + del_count + (2 if word_deleted else 0)
        if total_deletes < 1 or not typed_chars or not words_in_paste:
            return None

        cleaned_chars = [
            ch for ch in typed_chars
            if isinstance(ch, str) and len(ch) == 1 and (ord(ch) >= 32 or ch in ("\t", "\n", "\r"))
        ]
        raw_typed = "".join(cleaned_chars)
        tokens = raw_typed.split()
        if (
            len(tokens) >= 2
            and tokens[0].lower() in _TITLE_PREFIXES
            and (word_deleted or del_count > 0 or bs_count >= 4)
        ):
            tokens = tokens[1:]

        new_word = ""
        for tok in tokens:
            stripped = tok.strip(_PUNCT_STRIP)
            if stripped and any(c.isalnum() for c in stripped):
                new_word = stripped
                break
        if not new_word:
            return None

        # 1. Partial suffix reconstruction on the trailing pasted word
        suffix_pair: Optional[Tuple[str, str]] = None
        suffix_sim: float = -1.0
        if not word_deleted and del_count == 0 and not cursor_moved and bs_count >= 1:
            trailing_raw = None
            for w in reversed(words_in_paste):
                w_s = str(w or "")
                if re.sub(r'^[^\w]+|[^\w]+$', '', w_s):
                    trailing_raw = w_s
                    break
            if trailing_raw is not None:
                w_clean = re.sub(r'^[^\w]+|[^\w]+$', '', trailing_raw)
                if len(w_clean) >= 3 and 1 <= bs_count < len(w_clean):
                    trailing_punct_len = len(trailing_raw) - len(trailing_raw.rstrip(_PUNCT_STRIP))
                    typed_trailing_punct = len(raw_typed.rstrip()) - len(raw_typed.rstrip().rstrip(_PUNCT_STRIP))
                    if trailing_punct_len > 0 and typed_trailing_punct > 0 and bs_count > trailing_punct_len:
                        candidate_cuts = [bs_count - min(trailing_punct_len, typed_trailing_punct), bs_count]
                    else:
                        candidate_cuts = [bs_count]
                        if trailing_punct_len > 0 and bs_count > trailing_punct_len:
                            candidate_cuts.append(bs_count - trailing_punct_len)

                    for cut in candidate_cuts:
                        # Reject noisy short fragments (<3 typed chars) unless it's an exact-width <=2 char typo repair (e.g. 1 backspace + 1 char)
                        if len(new_word) < 3 and not (cut == len(new_word) and cut <= 2):
                            continue
                        if 1 <= cut < len(w_clean) and len(new_word) <= cut + 2:
                            reconstructed = w_clean[:-cut] + new_word
                            if len(reconstructed) >= 3 and reconstructed != w_clean:
                                _, sim = _phonetic_similarity(w_clean, reconstructed)
                                min_suffix_sim = 0.80 if len(new_word) < 3 else 0.70
                                if sim >= min_suffix_sim:
                                    suffix_pair = (w_clean, reconstructed)
                                    suffix_sim = sim
                                    break

        # 2. Full-word / case-fix / phonetic matching (when typed replacement has >= 3 chars)
        full_pair: Optional[Tuple[str, str]] = None
        full_raw_sim: float = -1.0
        if len(new_word) >= 3:
            best_candidate = None
            best_score = -1.0
            best_raw_sim = -1.0

            for w in reversed(words_in_paste):
                w_clean = re.sub(r'^[^\w]+|[^\w]+$', '', str(w or ""))
                if not w_clean or len(w_clean) < 2:
                    continue
                if w_clean == new_word:
                    continue
                if w_clean.lower() == new_word.lower():
                    best_candidate = w_clean
                    best_score = 2.0
                    best_raw_sim = 1.0
                    break

                phon_match, sim = _phonetic_similarity(w_clean, new_word)
                if sim < 0.55 and not phon_match:
                    continue

                score = sim
                if phon_match:
                    score += 0.12
                if len(w_clean) >= 2 and len(new_word) >= 2 and w_clean[:2].lower() == new_word[:2].lower():
                    score += 0.05
                if abs(len(w_clean) - len(new_word)) <= 1:
                    score += 0.03

                if score > best_score:
                    best_score = score
                    best_candidate = w_clean
                    best_raw_sim = sim

            if best_candidate is not None:
                if cursor_moved and not word_deleted and (bs_count + del_count) < (len(best_candidate) - 1):
                    best_candidate = None
                else:
                    full_pair = (best_candidate, new_word)
                    full_raw_sim = best_raw_sim

        if suffix_pair is not None:
            if full_pair is not None and full_pair[0] == suffix_pair[0] and full_raw_sim > suffix_sim:
                return full_pair
            return suffix_pair

        if full_pair is not None:
            return full_pair

        # 3. Multi-word trailing phrase fallback (keystroke-only apps when 2-4 words deleted & retyped)
        clean_paste_words = [re.sub(r'^[^\w]+|[^\w]+$', '', str(w or "")) for w in words_in_paste]
        clean_paste_words = [w for w in clean_paste_words if w]
        clean_typed_words = [t.strip(_PUNCT_STRIP) for t in tokens if t.strip(_PUNCT_STRIP)]
        if len(clean_paste_words) >= 2 and len(clean_typed_words) >= 2 and (word_deleted or bs_count >= 8):
            for span_len in (2, 3, 4):
                if len(clean_paste_words) >= span_len and len(clean_typed_words) >= span_len:
                    old_phr = " ".join(clean_paste_words[-span_len:])
                    new_phr = " ".join(clean_typed_words[:span_len])
                    if old_phr.lower() != new_phr.lower() and not cursor_moved:
                        sim_p = difflib.SequenceMatcher(None, old_phr.lower(), new_phr.lower()).ratio()
                        shared = set(w.lower() for w in clean_paste_words[-span_len:]) & set(w.lower() for w in clean_typed_words[:span_len])
                        exact_len_match = (len(clean_typed_words) == span_len and abs(bs_count - len(old_phr)) <= 2)
                        if sim_p >= 0.55 or (shared and sim_p >= 0.45) or (exact_len_match and word_deleted):
                            return (old_phr, new_phr)

        return None

    @classmethod
    def diff_snapshots(
        cls,
        before_text: str,
        after_text: str,
        pasted_text: str,
    ) -> Optional[Tuple[str, str]]:
        """
        Extracts a word-level or 2-4 word phrase/grammar correction pair (old, new)
        from before/after control text snapshots, anchored around words in pasted_text.
        Handles selection-overwrite (0 backspaces), Delete, Ctrl+Backspace, in-place edits,
        and 2-4 word grammatical/tense span fixes.
        """
        if not before_text or not after_text or before_text == after_text or not pasted_text:
            return None

        before_tokens = [t for t in (w.strip(_PUNCT_STRIP) for w in before_text.split()) if t]
        after_tokens = [t for t in (w.strip(_PUNCT_STRIP) for w in after_text.split()) if t]
        if not before_tokens or not after_tokens:
            return None

        paste_words = {
            t.lower()
            for t in (w.strip(_PUNCT_STRIP) for w in pasted_text.split())
            if len(t) >= 2
        }
        if not paste_words:
            return None

        sm = difflib.SequenceMatcher(None, before_tokens, after_tokens)
        best_pair: Optional[Tuple[str, str]] = None
        best_score = -1.0

        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "replace":
                continue

            if (i2 - i1) == 1 and (j2 - j1) >= 1:
                old_w = before_tokens[i1]
                if len(old_w) < 2 or old_w.lower() not in paste_words:
                    continue
                has_unchanged_context = (len(before_tokens) >= 3 and (i1 > 0 or i2 < len(before_tokens)))
                for cand_new in after_tokens[j1:j2]:
                    if len(cand_new) < 3 or cand_new == old_w or not any(c.isalnum() for c in cand_new):
                        continue
                    if old_w.lower() == cand_new.lower():
                        return (old_w, cand_new)
                    phon_match, sim = _phonetic_similarity(old_w, cand_new)
                    min_sim = 0.45 if (j2 - j1) == 1 else 0.55
                    # Allow 1-to-1 tense/lexical replacement (e.g. 'go' -> 'went') when anchored by unchanged context
                    context_ok = ((j2 - j1) == 1 and has_unchanged_context and sim >= 0.0 and len(after_tokens) >= len(before_tokens) - 1)
                    if (sim >= min_sim or phon_match or context_ok) and max(sim, 0.45 if context_ok else 0.0) >= best_score:
                        best_score = max(sim, 0.45 if context_ok else 0.0)
                        best_pair = (old_w, cand_new)

            elif 2 <= (i2 - i1) <= 4 and 1 <= (j2 - j1) <= 4:
                old_slice = before_tokens[i1:i2]
                new_slice = after_tokens[j1:j2]
                has_unchanged_context = (len(before_tokens) >= (i2 - i1) + 2 and (i1 > 0 or i2 < len(before_tokens)))
                if all(tok.lower() in paste_words or len(tok) == 1 for tok in old_slice):
                    old_phrase = " ".join(old_slice)
                    new_phrase = " ".join(new_slice)
                    if old_phrase.lower() != new_phrase.lower() and len(new_phrase) >= 3:
                        sim = difflib.SequenceMatcher(None, old_phrase.lower(), new_phrase.lower()).ratio()
                        compact_sim = difflib.SequenceMatcher(None, old_phrase.lower().replace(" ", ""), new_phrase.lower().replace(" ", "")).ratio()
                        eff_sim = max(sim, compact_sim)
                        if (eff_sim >= 0.45 or has_unchanged_context) and max(eff_sim, 0.50 if has_unchanged_context else 0.0) >= best_score:
                            best_score = max(eff_sim, 0.50 if has_unchanged_context else 0.0)
                            best_pair = (old_phrase, new_phrase)

        return best_pair

    @classmethod
    def _record_or_confirm(
        cls,
        spoken: str,
        replacement: str,
        app_scope: str,
        config_manager: Any,
    ) -> Tuple[bool, int]:
        """
        Enforces Confirmation Threshold Gate (#2):
        - High-confidence word fixes (required_confirmations == 1) promote immediately.
        - Low-similarity or multi-word phrase/grammar edits require >= 2 confirmations.
        Returns (promoted_to_dictionary, current_count).
        """
        if not cls.is_valid_learning_candidate(spoken, replacement):
            return False, 0

        _, req_confs = cls.score_correction(spoken, replacement)
        if req_confs <= 1:
            return True, 1

        cand_key = f"{app_scope}|{spoken.strip().lower()}|{replacement.strip()}"
        with cls._state_lock:
            pending_map: Dict[str, Dict[str, Any]] = {}
            try:
                if config_manager and hasattr(config_manager, "get"):
                    stored = config_manager.get("auto_learn_pending", {})
                    if isinstance(stored, dict):
                        pending_map = dict(stored)
            except Exception:
                pending_map = dict(cls._pending_candidates)

            if not pending_map and cls._pending_candidates:
                pending_map = dict(cls._pending_candidates)

            entry = pending_map.get(cand_key) or {
                "spoken": spoken.strip(),
                "replacement": replacement.strip(),
                "app_scope": app_scope,
                "count": 0,
            }
            entry["count"] = int(entry.get("count", 0)) + 1
            entry["last_seen"] = time.time()

            if entry["count"] >= req_confs:
                pending_map.pop(cand_key, None)
                cls._pending_candidates.pop(cand_key, None)
                try:
                    if config_manager and hasattr(config_manager, "set"):
                        config_manager.set("auto_learn_pending", pending_map)
                except Exception:
                    pass
                return True, entry["count"]

            # Bound pending cache size to 100 entries (LRU eviction)
            pending_map[cand_key] = entry
            if len(pending_map) > 100:
                oldest_k = min(pending_map.keys(), key=lambda k: pending_map[k].get("last_seen", 0.0))
                pending_map.pop(oldest_k, None)
            cls._pending_candidates = pending_map
            try:
                if config_manager and hasattr(config_manager, "set"):
                    config_manager.set("auto_learn_pending", pending_map)
            except Exception:
                pass
            return False, entry["count"]

    @classmethod
    def start_post_paste_monitor(
        cls,
        pasted_text: str,
        config_manager: Any,
        on_learned_callback: Optional[Callable[[str, str], None]] = None,
        timeout_seconds: float = 10.0,
        idle_debounce_seconds: float = 1.2,
        app_name: str = "",
        app_category: str = "",
    ):
        """
        Starts an asynchronous hybrid post-paste listener (snapshot diff + smart keystroke monitor)
        watching for immediate manual word & phrase corrections without stealing focus.
        """
        if not pasted_text or len(pasted_text.strip()) < 2:
            return

        cls._stop_monitor_event.set()
        stop_evt = threading.Event()
        cls._stop_monitor_event = stop_evt

        def _monitor_worker():
            from app.intelligence.caret_context_reader import CaretContextReader

            words_in_paste = [w.strip(_PUNCT_STRIP) for w in pasted_text.split() if len(w.strip(_PUNCT_STRIP)) >= 2]
            if not words_in_paste:
                return

            # Strict Privacy Guardrail: NEVER inspect or learn inside password fields
            try:
                if CaretContextReader.is_password_field():
                    return
                initial_ctx = CaretContextReader.get_context(max_chars=4000)
                if getattr(initial_ctx, "is_password", False):
                    return
            except Exception:
                initial_ctx = None

            initial_fg_hwnd = _get_foreground_hwnd()
            initial_hwnd = getattr(initial_ctx, "focused_hwnd", None) if initial_ctx else None
            initial_snapshot = ""
            if initial_ctx is not None:
                initial_snapshot = f"{getattr(initial_ctx, 'preceding_text', '')}{getattr(initial_ctx, 'following_text', '')}"
            if not initial_snapshot:
                initial_snapshot = None

            start_ts = time.time()
            last_activity_ts: Optional[float] = None
            last_snapshot_probe_ts: float = 0.0
            has_edit_activity = False
            boundary_ready = False

            backspace_count = 0
            delete_count = 0
            word_deleted = False
            cursor_moved = False
            focus_switched = False
            typed_chars: List[str] = []
            pressed_mods: Set[str] = set()
            state_lock = threading.Lock()

            def _try_snapshot_pair() -> Optional[Tuple[str, str]]:
                if not initial_snapshot:
                    return None
                try:
                    if CaretContextReader.is_password_field():
                        return None
                    after_ctx = CaretContextReader.get_context(max_chars=4000)
                    if getattr(after_ctx, "is_password", False):
                        return None
                    after_hwnd = getattr(after_ctx, "focused_hwnd", None)
                    if initial_hwnd and after_hwnd and after_hwnd != initial_hwnd:
                        return None
                    after_snapshot = f"{getattr(after_ctx, 'preceding_text', '')}{getattr(after_ctx, 'following_text', '')}"
                    if after_snapshot and after_snapshot != initial_snapshot:
                        return cls.diff_snapshots(initial_snapshot, after_snapshot, pasted_text)
                except Exception:
                    return None
                return None

            def _on_press(key):
                nonlocal backspace_count, delete_count, word_deleted, cursor_moved, last_activity_ts, has_edit_activity, boundary_ready
                try:
                    with state_lock:
                        mod_name = _MODIFIER_KEYS.get(key)
                        if mod_name:
                            pressed_mods.add(mod_name)
                            return

                        if boundary_ready:
                            return

                        if key in _NAVIGATION_KEYS:
                            cursor_moved = True
                            if has_edit_activity:
                                last_activity_ts = time.time()
                            return

                        active_non_shift = pressed_mods - {"shift"}
                        if active_non_shift:
                            if "ctrl" in active_non_shift and key == keyboard.Key.backspace:
                                word_deleted = True
                                typed_chars.clear()
                                has_edit_activity = True
                                last_activity_ts = time.time()
                            elif "ctrl" in active_non_shift and key == keyboard.Key.delete:
                                word_deleted = True
                                delete_count += 1
                                typed_chars.clear()
                                has_edit_activity = True
                                last_activity_ts = time.time()
                            return

                        if key == keyboard.Key.backspace:
                            has_edit_activity = True
                            last_activity_ts = time.time()
                            if typed_chars:
                                typed_chars.pop()
                            else:
                                backspace_count += 1
                            return

                        if key == keyboard.Key.delete:
                            has_edit_activity = True
                            last_activity_ts = time.time()
                            delete_count += 1
                            return

                        if key in (keyboard.Key.space, keyboard.Key.enter, keyboard.Key.tab):
                            last_activity_ts = time.time()
                            if typed_chars and (backspace_count > 0 or delete_count > 0 or word_deleted):
                                cur_text = "".join(typed_chars).strip().lower()
                                if (
                                    key == keyboard.Key.space
                                    and cur_text in _TITLE_PREFIXES
                                    and (word_deleted or delete_count > 0 or backspace_count >= 4)
                                ):
                                    typed_chars.append(" ")
                                else:
                                    boundary_ready = True
                            else:
                                typed_chars.clear()
                            return

                        ch = getattr(key, "char", None)
                        if ch and isinstance(ch, str):
                            if ch in (" ", "\t", "\n", "\r"):
                                last_activity_ts = time.time()
                                if typed_chars and (backspace_count > 0 or delete_count > 0 or word_deleted):
                                    cur_text = "".join(typed_chars).strip().lower()
                                    if (
                                        ch == " "
                                        and cur_text in _TITLE_PREFIXES
                                        and (word_deleted or delete_count > 0 or backspace_count >= 4)
                                    ):
                                        typed_chars.append(" ")
                                    else:
                                        boundary_ready = True
                                else:
                                    typed_chars.clear()
                                return
                            if ord(ch) < 32:
                                return
                            has_edit_activity = True
                            last_activity_ts = time.time()
                            typed_chars.append(ch)
                except Exception:
                    pass

            def _on_release(key):
                try:
                    mod_name = _MODIFIER_KEYS.get(key)
                    if mod_name:
                        with state_lock:
                            pressed_mods.discard(mod_name)
                except Exception:
                    pass

            try:
                listener = keyboard.Listener(on_press=_on_press, on_release=_on_release)
            except TypeError:
                listener = keyboard.Listener(on_press=_on_press)
            listener.start()

            effective_debounce = min(float(idle_debounce_seconds), max(0.12, float(timeout_seconds) * 0.4))

            try:
                while not stop_evt.is_set():
                    now = time.time()
                    if (now - start_ts) >= timeout_seconds:
                        with state_lock:
                            still_typing = (
                                has_edit_activity
                                and not boundary_ready
                                and last_activity_ts is not None
                                and (now - last_activity_ts) < effective_debounce
                                and (now - start_ts) < (timeout_seconds + 3.0)
                            )
                        if not still_typing:
                            break

                    if initial_fg_hwnd:
                        curr_fg = _get_foreground_hwnd()
                        if curr_fg and curr_fg != initial_fg_hwnd:
                            focus_switched = True
                            break

                    with state_lock:
                        is_boundary = boundary_ready
                        is_idle = (
                            has_edit_activity
                            and last_activity_ts is not None
                            and (now - last_activity_ts) >= effective_debounce
                        )

                    if is_boundary:
                        break

                    if is_idle:
                        if initial_snapshot and (now - last_snapshot_probe_ts) >= effective_debounce:
                            last_snapshot_probe_ts = now
                            if _try_snapshot_pair() is not None:
                                break
                        with state_lock:
                            has_delete = (backspace_count > 0 or delete_count > 0 or word_deleted)
                            has_typed = bool(typed_chars)
                        if has_delete and has_typed:
                            break

                    time.sleep(0.05)

                listener.stop()

                with state_lock:
                    if focus_switched and not boundary_ready:
                        return

                # Final password-field verification before evaluating captured edits
                try:
                    if CaretContextReader.is_password_field():
                        return
                except Exception:
                    pass

                pair = _try_snapshot_pair()
                if pair is None:
                    with state_lock:
                        pair = cls.evaluate_correction(
                            words_in_paste,
                            backspace_count,
                            list(typed_chars),
                            delete_count=delete_count,
                            word_deleted=word_deleted,
                            cursor_moved=cursor_moved,
                        )

                if pair:
                    target_word, new_word = pair
                    if target_word.strip() == new_word.strip():
                        return

                    # Security & Privacy Reject Filter
                    if cls.is_sensitive_correction(target_word, new_word):
                        logger.info("[AUTO-LEARNER] Skipped sensitive/credential-like correction.")
                        return

                    # Linguistic Stopword / Keystroke-Fragment Guard
                    if not cls.is_valid_learning_candidate(target_word, new_word):
                        logger.info(f"[AUTO-LEARNER] Skipped stopword/fragment candidate: '{target_word}' -> '{new_word}'")
                        return

                    app_scope = cls.resolve_app_scope(
                        app_name=app_name,
                        app_category=app_category,
                        spoken=target_word,
                        replacement=new_word,
                    )

                    promoted, conf_count = cls._record_or_confirm(
                        target_word, new_word, app_scope=app_scope, config_manager=config_manager
                    )
                    if not promoted:
                        logger.info(
                            f"[AUTO-LEARNER] Staged candidate '{target_word}' -> '{new_word}' "
                            f"(scope={app_scope}, confirmation {conf_count}/2)."
                        )
                        return

                    # Check if identically present already
                    already_exact = False
                    try:
                        if config_manager and hasattr(config_manager, "get_dictionary"):
                            for d in (config_manager.get_dictionary() or []):
                                if (
                                    isinstance(d, dict)
                                    and (d.get("spoken") or "").strip().lower() == target_word.strip().lower()
                                    and (d.get("replacement") or "").strip() == new_word.strip()
                                    and str(d.get("app_scope", "global") or "global").lower() == app_scope
                                ):
                                    already_exact = True
                                    break
                    except Exception:
                        pass

                    logger.info(
                        f"[AUTO-LEARNER] Learned correction: '{target_word}' -> '{new_word}' (scope={app_scope})"
                    )
                    with cls._state_lock:
                        cls._last_learned_pair = (target_word, new_word)
                        cls._learned_history.append((target_word, new_word, app_scope))
                        if len(cls._learned_history) > 50:
                            cls._learned_history = cls._learned_history[-50:]

                    # Persist to custom dictionary & VocabEngine
                    try:
                        if config_manager and hasattr(config_manager, "add_dictionary_pair"):
                            try:
                                config_manager.add_dictionary_pair(
                                    target_word, new_word, app_scope=app_scope, auto_learned=True
                                )
                            except TypeError:
                                config_manager.add_dictionary_pair(target_word, new_word)
                        elif config_manager and hasattr(config_manager, "set_dictionary"):
                            curr_dict = list(config_manager.get_dictionary() or [])
                            item = {"spoken": target_word, "replacement": new_word, "auto_learned": True}
                            if app_scope != "global":
                                item["app_scope"] = app_scope
                            curr_dict.append(item)
                            config_manager.set_dictionary(curr_dict)
                        elif config_manager and hasattr(config_manager, "get_dictionary"):
                            curr_dict = list(config_manager.get_dictionary() or [])
                            item = {"spoken": target_word, "replacement": new_word, "auto_learned": True}
                            if app_scope != "global":
                                item["app_scope"] = app_scope
                            curr_dict.append(item)
                            if hasattr(config_manager, "set"):
                                config_manager.set("dictionary", curr_dict)
                            if hasattr(config_manager, "save_config"):
                                config_manager.save_config()

                        from app.vocabulary.vocab_engine import VocabEngine
                        VocabEngine.get_instance().add_pair(
                            target_word,
                            new_word,
                            category=("Programming" if app_scope == "code" else "Technical"),
                            app_scope=app_scope,
                            auto_learned=True,
                        )
                    except Exception as ex:
                        logger.debug(f"Auto-learn persistence error: {ex}")

                    if on_learned_callback and not already_exact:
                        try:
                            on_learned_callback(target_word, new_word)
                        except Exception:
                            pass
            except Exception as e:
                logger.debug(f"AutoLearner error: {e}")
            finally:
                with state_lock:
                    typed_chars.clear()
                try:
                    listener.stop()
                except Exception:
                    pass

        cls._active_monitor_thread = threading.Thread(
            target=_monitor_worker, daemon=True, name="AutoLearnerMonitor"
        )
        cls._active_monitor_thread.start()

    @classmethod
    def undo_last_learned(cls, config_manager: Any) -> bool:
        """Reverts the most recent auto-learned dictionary & vocabulary entry."""
        with cls._state_lock:
            if not cls._last_learned_pair and not cls._learned_history:
                return False
            if cls._last_learned_pair:
                target_word, new_word = cls._last_learned_pair
                if cls._learned_history and cls._learned_history[-1][:2] == (target_word, new_word):
                    cls._learned_history.pop()
            else:
                target_word, new_word, _ = cls._learned_history.pop()
            cls._last_learned_pair = (cls._learned_history[-1][0], cls._learned_history[-1][1]) if cls._learned_history else None

        try:
            if config_manager and hasattr(config_manager, "remove_dictionary_pair"):
                config_manager.remove_dictionary_pair(target_word, new_word)
            elif config_manager and hasattr(config_manager, "set_dictionary"):
                curr = list(config_manager.get_dictionary() or [])
                filtered = [d for d in curr if not (d.get("spoken") == target_word and d.get("replacement") == new_word)]
                config_manager.set_dictionary(filtered)
            elif config_manager and hasattr(config_manager, "get_dictionary"):
                curr = list(config_manager.get_dictionary() or [])
                filtered = [d for d in curr if not (d.get("spoken") == target_word and d.get("replacement") == new_word)]
                if hasattr(config_manager, "set"):
                    config_manager.set("dictionary", filtered)
                if hasattr(config_manager, "save_config"):
                    config_manager.save_config()

            try:
                from app.vocabulary.vocab_engine import VocabEngine
                ve = VocabEngine.get_instance()
                if hasattr(ve, "remove_pair"):
                    ve.remove_pair(target_word, new_word)
                else:
                    ve.delete_entry(new_word)
            except Exception as ve_err:
                logger.debug(f"AutoLearner VocabEngine undo note: {ve_err}")

            logger.info(f"[AUTO-LEARNER] Reverted learned pair: '{target_word}' -> '{new_word}'")
            return True
        except Exception as e:
            logger.debug(f"Error reverting auto-learned pair: {e}")
            return False

    @classmethod
    def learn_explicit_pair(
        cls,
        spoken_term: str,
        replacement: str,
        config_manager: Any = None,
        app_scope: str = "global",
    ) -> bool:
        """
        Immediately teaches a 1-click user-confirmed correction (e.g. from FloatingHUD review chip)
        into ConfigManager dictionary and VocabEngine without waiting for keystroke monitoring.
        """
        src = re.sub(r'^[^\w]+|[^\w]+$', '', str(spoken_term or "").strip())
        dst = str(replacement or "").strip()
        if not src or not dst or src.lower() == dst.lower():
            return False
        if cls.is_sensitive_correction(src, dst):
            return False

        try:
            with cls._state_lock:
                cls._last_learned_pair = (src, dst)
                cls._learned_history.append((src, dst, app_scope or "global"))
                if len(cls._learned_history) > 50:
                    cls._learned_history = cls._learned_history[-50:]

            if config_manager:
                if hasattr(config_manager, "add_dictionary_pair"):
                    config_manager.add_dictionary_pair(src, dst, auto_learned=True)
                elif hasattr(config_manager, "get_dictionary"):
                    curr = list(config_manager.get_dictionary() or [])
                    if not any(
                        isinstance(d, dict) and str(d.get("spoken", "")).lower() == src.lower()
                        for d in curr
                    ):
                        curr.append({"spoken": src, "replacement": dst, "auto_learned": True})
                        if hasattr(config_manager, "set_dictionary"):
                            config_manager.set_dictionary(curr)
                        elif hasattr(config_manager, "set"):
                            config_manager.set("dictionary", curr)
                        if hasattr(config_manager, "save_config"):
                            config_manager.save_config()

            try:
                from app.vocabulary.vocab_engine import VocabEngine
                VocabEngine.get_instance().learn_correction_pair(
                    src, dst, app_scope=app_scope or "global", auto_learned=True
                )
            except Exception as ve_err:
                logger.debug(f"Explicit learn VocabEngine note: {ve_err}")

            logger.info(f"[AUTO-LEARNER] Explicit 1-click fix learned: '{src}' -> '{dst}' (scope={app_scope})")
            return True
        except Exception as exc:
            logger.debug(f"learn_explicit_pair error: {exc}")
            return False
