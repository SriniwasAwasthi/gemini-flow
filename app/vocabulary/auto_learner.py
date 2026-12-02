"""
Auto-Learning Dictionary Engine for Gemini Flow (Wispr Flow Parity).
Passively monitors post-paste user corrections using a hybrid strategy:
1. Editable-control text-snapshot diffing (via CaretContextReader, never on password fields)
   to catch selection-overwrite, Ctrl+Backspace, Delete, and in-place character edits.
2. Smart keystroke fallback (modifier-safe, word-boundary aware, suffix-reconstructing,
   fuzzy-similarity scored, and idle-debounced) for apps where WM_GETTEXT is unavailable.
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


def _get_foreground_hwnd() -> Optional[int]:
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None
    except Exception:
        return None


class AutoLearner:
    _active_monitor_thread: Optional[threading.Thread] = None
    _stop_monitor_event = threading.Event()
    _last_learned_pair: Optional[Tuple[str, str]] = None

    @classmethod
    def stop_monitor(cls) -> None:
        """Signals any active post-paste monitor thread to stop."""
        cls._stop_monitor_event.set()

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
        Pure evaluation logic for detecting manual word corrections:
        - Requires delete/backspace activity (backspace_count + delete_count + word_deleted >= 1).
        - Handles trailing punctuation, Space-separated continuation, and control-char filtering.
        - Uses difflib.SequenceMatcher similarity + case/prefix/length bonuses to avoid false positives.
        - Supports partial suffix reconstruction (e.g. backspacing 'vas' and typing 'was' on 'srinivas').
        - Guards against mid-word cursor navigation corruption when no snapshot diff is available.
        Returns (target_word, new_word) or None.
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
        # If user deleted a word and typed a short honorific prefix before the corrected name
        # (e.g. Ctrl+Backspace -> "Mr. Sriniwas"), evaluate the corrected name token.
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
        #    (e.g. 'srinivas' - 3 backspaces + 'was' -> 'sriniwas', or - 5 + 'niwas' -> 'sriniwas')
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
                        if 1 <= cut < len(w_clean) and len(new_word) <= cut + 2:
                            reconstructed = w_clean[:-cut] + new_word
                            if len(reconstructed) >= 3 and reconstructed != w_clean:
                                sim = difflib.SequenceMatcher(None, w_clean.lower(), reconstructed.lower()).ratio()
                                if sim >= 0.70:
                                    suffix_pair = (w_clean, reconstructed)
                                    suffix_sim = sim
                                    break

        # 2. Full-word / case-fix matching (when typed replacement has >= 3 chars)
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
                # Exact case fix (e.g. 'wisper' -> 'Wisper', 'srinivas' -> 'Srinivas')
                if w_clean.lower() == new_word.lower():
                    best_candidate = w_clean
                    best_score = 2.0
                    best_raw_sim = 1.0
                    break

                sim = difflib.SequenceMatcher(None, w_clean.lower(), new_word.lower()).ratio()
                if sim < 0.55:
                    continue

                score = sim
                if len(w_clean) >= 2 and len(new_word) >= 2 and w_clean[:2].lower() == new_word[:2].lower():
                    score += 0.05
                if abs(len(w_clean) - len(new_word)) <= 1:
                    score += 0.03

                if score > best_score:
                    best_score = score
                    best_candidate = w_clean
                    best_raw_sim = sim

            if best_candidate is not None:
                # When cursor moved via navigation keys without a snapshot diff, reject fragment matches
                if cursor_moved and not word_deleted and (bs_count + del_count) < (len(best_candidate) - 1):
                    best_candidate = None
                else:
                    full_pair = (best_candidate, new_word)
                    full_raw_sim = best_raw_sim

        if suffix_pair is not None:
            if full_pair is not None and full_pair[0] == suffix_pair[0] and full_raw_sim > suffix_sim:
                return full_pair
            return suffix_pair

        return full_pair

    @classmethod
    def diff_snapshots(
        cls,
        before_text: str,
        after_text: str,
        pasted_text: str,
    ) -> Optional[Tuple[str, str]]:
        """
        Extracts a word-level correction pair (old_word, new_word) from before/after
        control text snapshots, anchored around words present in pasted_text.
        Handles selection-overwrite (0 backspaces), Delete, Ctrl+Backspace, and in-place edits.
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
                for cand_new in after_tokens[j1:j2]:
                    if len(cand_new) < 3 or cand_new == old_w or not any(c.isalnum() for c in cand_new):
                        continue
                    if old_w.lower() == cand_new.lower():
                        return (old_w, cand_new)
                    sim = difflib.SequenceMatcher(None, old_w.lower(), cand_new.lower()).ratio()
                    min_sim = 0.45 if (j2 - j1) == 1 else 0.55
                    if sim >= min_sim and sim >= best_score:
                        best_score = sim
                        best_pair = (old_w, cand_new)

            elif (i2 - i1) == 2 and (j2 - j1) == 1:
                w1, w2 = before_tokens[i1], before_tokens[i1 + 1]
                cand_new = after_tokens[j1]
                if w1.lower() in paste_words and w2.lower() in paste_words and len(cand_new) >= 3:
                    old_phrase = f"{w1} {w2}"
                    sim = difflib.SequenceMatcher(None, old_phrase.lower().replace(" ", ""), cand_new.lower()).ratio()
                    if sim >= 0.65 and sim >= best_score:
                        best_score = sim
                        best_pair = (old_phrase, cand_new)

        return best_pair

    @classmethod
    def start_post_paste_monitor(
        cls,
        pasted_text: str,
        config_manager: Any,
        on_learned_callback: Optional[Callable[[str, str], None]] = None,
        timeout_seconds: float = 10.0,
        idle_debounce_seconds: float = 1.2,
    ):
        """
        Starts an asynchronous hybrid post-paste listener (snapshot diff + smart keystroke monitor)
        watching for immediate manual word corrections without stealing focus.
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
                        # If user is actively mid-typing past 5s, allow a short grace up to +3s if timeout >= 5s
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

                    # Check foreground window switch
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
                        # Check if snapshot diff or keystroke evaluator already sees a valid correction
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

                # Evaluate snapshot diff first (catches selection-overwrite, in-place edits, Ctrl+Backspace)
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

                    # Check if identically present already
                    already_exact = False
                    try:
                        if config_manager and hasattr(config_manager, "get_dictionary"):
                            for d in (config_manager.get_dictionary() or []):
                                if (
                                    isinstance(d, dict)
                                    and (d.get("spoken") or "").strip().lower() == target_word.strip().lower()
                                    and (d.get("replacement") or "").strip() == new_word.strip()
                                ):
                                    already_exact = True
                                    break
                    except Exception:
                        pass

                    logger.info(f"[AUTO-LEARNER] Detected manual correction: '{target_word}' -> '{new_word}'")
                    cls._last_learned_pair = (target_word, new_word)

                    # Persist to custom dictionary & VocabEngine
                    try:
                        if config_manager and hasattr(config_manager, "add_dictionary_pair"):
                            config_manager.add_dictionary_pair(target_word, new_word)
                        elif config_manager and hasattr(config_manager, "set_dictionary"):
                            curr_dict = list(config_manager.get_dictionary() or [])
                            curr_dict.append({"spoken": target_word, "replacement": new_word})
                            config_manager.set_dictionary(curr_dict)
                        elif config_manager and hasattr(config_manager, "get_dictionary"):
                            curr_dict = list(config_manager.get_dictionary() or [])
                            curr_dict.append({"spoken": target_word, "replacement": new_word})
                            if hasattr(config_manager, "set"):
                                config_manager.set("dictionary", curr_dict)
                            if hasattr(config_manager, "save_config"):
                                config_manager.save_config()

                        from app.vocabulary.vocab_engine import VocabEngine
                        VocabEngine.get_instance().add_pair(target_word, new_word)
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
        """Reverts the last auto-learned dictionary entry if user clicks Undo."""
        if not cls._last_learned_pair:
            return False
        target_word, new_word = cls._last_learned_pair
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

            # Revert from in-memory and on-disk VocabEngine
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
            cls._last_learned_pair = None
            return True
        except Exception as e:
            logger.debug(f"Error reverting auto-learned pair: {e}")
            return False
