"""
Universal Transcription Pipeline for Gemini Flow.
Shared, model-independent processing architecture downstream of recognition:
AUDIO INPUT
↓
SELECTED RECOGNITION MODEL ADAPTER
↓
STANDARDIZED TRANSCRIPTION OUTPUT (ModelOutputNormalizer)
↓
AUDIO AND TIMESTAMP ALIGNMENT
↓
STREAMING HYPOTHESIS RECONCILIATION (StreamingHypothesisReconciler)
↓
BOUNDARY OVERLAP RESOLUTION (OverlapDuplicateResolver)
↓
UNIVERSAL DUPLICATE ELIMINATION (RepetitionDetector)
↓
CONTEXTUAL SELF-CORRECTION & SENTENCE REPLACEMENT (SelfCorrectionEngine)
↓
GRAMMAR AND PUNCTUATION PROCESSING (GrammarAndPunctuationProcessor)
↓
VOICE TRIGGER & QUICK-TEXT EXPANSION (VoiceTriggerExpander)
↓
FINAL TRANSCRIPT ASSEMBLY (FinalTranscriptAssembler)
"""
import re
import time
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple, Set
import numpy as np

logger = logging.getLogger("GeminiFlow.UniversalPipeline")


@dataclass
class AudioFrame:
    """Represents a 200ms audio frame with sequence order and timestamps."""
    frame_index: int
    timestamp_sec: float
    duration_ms: float = 200.0
    samples: np.ndarray = field(default_factory=lambda: np.zeros((0,), dtype=np.float32))


class ModelOutputNormalizer:
    """Standardizes raw recognition outputs from any model into a uniform transcript structure."""

    @staticmethod
    def normalize_text(text: str) -> str:
        if not text:
            return ""
        # Clean control characters and normalize quotes/dashes
        t = text.replace("\r\n", "\n").replace("\r", "\n")
        t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        t = t.replace("—", " - ").replace("–", " - ")
        # Strip code block wrappers if generated accidentally
        t = re.sub(r'^```[\w]*\n?', '', t)
        t = re.sub(r'\n?```$', '', t)
        # Strip accidental LLM preambles
        lines = t.split("\n")
        filtered_lines = []
        for line in lines:
            low = line.strip().lower()
            if any(low.startswith(p) for p in [
                "here is the transcription:", "here is the transcript:", "transcription:",
                "transcript:", "here is what was spoken:", "sure, here is", "output:"
            ]):
                continue
            filtered_lines.append(line)
        cleaned = "\n".join(filtered_lines).strip()
        if (cleaned.startswith('"') and cleaned.endswith('"')) or (cleaned.startswith("'") and cleaned.endswith("'")):
            cleaned = cleaned[1:-1].strip()
        return cleaned


class StreamingHypothesisReconciler:
    """
    Maintains three separate transcription states:
    A. Stable committed text: Words confirmed reliable, no longer modified.
    B. Mutable partial text: Words still being actively recognized.
    C. Finalized text: Complete coherent transcript upon stop hotkey.
    Prevents progressive hypothesis concatenation.
    """
    def __init__(self):
        self.committed_text: str = ""
        self.mutable_partial_text: str = ""
        self.finalized_text: str = ""
        self.history: List[str] = []

    def reset(self):
        self.committed_text = ""
        self.mutable_partial_text = ""
        self.finalized_text = ""
        self.history.clear()

    def update_partial(self, hypothesis: str) -> str:
        clean_hyp = ModelOutputNormalizer.normalize_text(hypothesis).strip()
        if not clean_hyp:
            return self.get_current_text()

        self.history.append(clean_hyp)

        if self.committed_text:
            if clean_hyp.lower().startswith(self.committed_text.lower()):
                self.mutable_partial_text = clean_hyp[len(self.committed_text):].strip()
            else:
                self.mutable_partial_text = clean_hyp
        else:
            self.mutable_partial_text = clean_hyp

        return self.get_current_text()

    def finalize(self, final_hypothesis: str = "") -> str:
        if final_hypothesis and final_hypothesis.strip():
            hyp = ModelOutputNormalizer.normalize_text(final_hypothesis).strip()
            if self.committed_text and hyp.lower().startswith(self.committed_text.lower()):
                self.finalized_text = hyp
            elif self.committed_text:
                self.finalized_text = f"{self.committed_text} {hyp}".strip()
            else:
                self.finalized_text = hyp
        else:
            self.finalized_text = self.get_current_text()

        return self.finalized_text

    def get_current_text(self) -> str:
        if self.committed_text and self.mutable_partial_text:
            return f"{self.committed_text} {self.mutable_partial_text}".strip()
        return self.committed_text or self.mutable_partial_text or ""


class OverlapDuplicateResolver:
    """
    Merges audio windows and removes duplicated boundary content
    without dropping conjunctions, prepositions, or sentence continuations.
    """
    @staticmethod
    def merge_transcripts(transcripts: List[str]) -> str:
        if not transcripts:
            return ""
        if len(transcripts) == 1:
            return transcripts[0].strip()

        merged = transcripts[0].strip()

        for next_raw in transcripts[1:]:
            next_chunk = next_raw.strip()
            if not next_chunk:
                continue
            if not merged:
                merged = next_chunk
                continue

            prev_words = merged.split()
            next_words = next_chunk.split()

            max_overlap = min(16, len(prev_words), len(next_words))
            best_k = 0

            for k in range(max_overlap, 0, -1):
                p_slice = [re.sub(r'[^\w]', '', w).lower() for w in prev_words[-k:]]
                n_slice = [re.sub(r'[^\w]', '', w).lower() for w in next_words[:k]]
                if p_slice == n_slice and all(len(w) > 0 for w in p_slice):
                    best_k = k
                    break

            if best_k > 0:
                remaining_next = " ".join(next_words[best_k:])
                if remaining_next:
                    first_w = remaining_next.split()[0]
                    # If continuing clause or conjunction, strip trailing period from merged
                    if first_w[0].islower() or first_w.lower() in ('because', 'and', 'or', 'which', 'that', 'with', 'to', 'so'):
                        merged = merged.rstrip('.?!,;:')
                    if not merged.endswith((".", "!", "?", ",", ";", ":")):
                        merged = merged + " " + remaining_next
                    else:
                        merged = merged + " " + remaining_next
            else:
                if not merged.endswith((".", "!", "?", ":")):
                    merged = merged + " " + next_chunk
                else:
                    merged = merged + " " + next_chunk

        # Preserve natural phrasing for time adverbs without injecting artificial commas
        return merged.strip()


class UniversalDuplicateEliminator:
    """
    Eliminates accidental duplicate sentences and repeated questions,
    while strictly preserving meaningful repetition and emphasis.
    """
    _OR_REPEAT_PAT = re.compile(r'\b(.{10,120}?)\s+or\s+\1\b', flags=re.IGNORECASE)
    _CONN_REPEAT_PAT = re.compile(
        r'\b(\w+(?:\s+\w+){1,6})(?:\s*,\s*|\s+)(?:and|or)\s+\1\b',
        flags=re.IGNORECASE,
    )
    _SENT_SPLIT_PAT = re.compile(r'(?<=[.!?])\s+')
    _NON_WORD_SPACE_PAT = re.compile(r'[^\w\s]')

    @staticmethod
    def eliminate_duplicates(text: str) -> str:
        if not text or not text.strip():
            return text

        result = text.strip()

        # 1. Repeated question/clause restart with 'and'/'or' bridge:
        # "I was just and I was just thinking" -> "I was just thinking"
        # "Can you tell me why... or why...?" -> "Can you tell me why...?"
        low_r = result.lower()
        if " or " in low_r or " and " in low_r:
            result = UniversalDuplicateEliminator._OR_REPEAT_PAT.sub(r'\1', result)
            result = UniversalDuplicateEliminator._CONN_REPEAT_PAT.sub(r'\1', result)

        # 2. Sentence-level deduplication
        sentences = [s.strip() for s in UniversalDuplicateEliminator._SENT_SPLIT_PAT.split(result) if s.strip()]
        if len(sentences) > 1:
            clean_s = []
            skip_idx = set()
            for i in range(len(sentences)):
                if i in skip_idx:
                    continue
                curr = sentences[i]
                if i + 1 < len(sentences):
                    nxt = sentences[i + 1]
                    c_tokens = UniversalDuplicateEliminator._NON_WORD_SPACE_PAT.sub('', curr).lower().split()
                    n_tokens = UniversalDuplicateEliminator._NON_WORD_SPACE_PAT.sub('', nxt).lower().split()

                    # Exact duplicate sentence: "I want to improve Gemini Flow. I want to improve Gemini Flow."
                    # Or "Why are these three skills inactive? Why are these three skills inactive?"
                    if c_tokens == n_tokens and len(c_tokens) >= 3:
                        skip_idx.add(i)
                        continue

                clean_s.append(curr)

            result = " ".join(clean_s)

        return result


class ContextualSelfCorrectionEngine:
    """
    Resolves self-corrections and sentence replacements:
    - Actions, days, dates, quantities, technical terms, and restarts.
    - Resolves chained corrections.
    - Preserves distinct events (e.g. 'Yesterday was Friday. Today is Saturday.').
    """
    CUES = [
        r'\bor\s+no,?\s+sorry\b', r'\bor\s+no,?\s+wait\b', r'\bor\s+no\b',
        r'\boh,?\s+sorry\b', r'\bno,?\s+sorry\b', r'\boh,?\s+wait\b', r'\bno,?\s+wait\b',
        r'\bor\s+rather\b', r'\bI\s+mean\b', r'\bor\s+actually\b', r'\bactually,?\s+no\b',
        r'\bmy\s+bad\b', r'\bcorrection\b', r'\bsorry,?\s+wait\b', r'\bno,?\s+I\s+mean\b',
        r'\bor\s+instead\b', r'\blet\s+me\s+correct\s+that\b', r'\bwhat\s+I\s+meant\s+was\b',
        r'\bnot\s+that\s+one\b', r'\bI\s+should\s+say\b', r'\blet\s+me\s+rephrase\b',
        r'\bto\s+be\s+more\s+precise\b',
        r'सॉरी', r'माफ़\s+करना', r'माफ\s+करा', r'माफ\s+करावे',
        r'entschuldigung', r'pardon'
    ]
    CUE_PATTERN = r'(?:' + '|'.join(CUES) + r')'
    _CUE_QUICK_KEYWORDS = (
        "or no", "sorry", "wait", "rather", "i mean", "actually", "my bad",
        "correction", "instead", "correct that", "meant was", "not that one",
        "should say", "rephrase", "more precise", "सॉरी", "माफ़", "माफ",
        "entschuldigung", "pardon",
    )
    _PATS: Optional[Dict[str, re.Pattern]] = None

    @classmethod
    def _get_pats(cls) -> Dict[str, re.Pattern]:
        if cls._PATS is not None:
            return cls._PATS
        cls._PATS = {
            "dec": re.compile(r'(\d+)\.(\d+)'),
            "pm_sent": re.compile(r'\bp\.m\.(?=\s+(?:[A-Z]|' + cls.CUE_PATTERN + r'))', re.IGNORECASE),
            "pm": re.compile(r'\bp\.m\.', re.IGNORECASE),
            "am_sent": re.compile(r'\ba\.m\.(?=\s+(?:[A-Z]|' + cls.CUE_PATTERN + r'))', re.IGNORECASE),
            "am": re.compile(r'\ba\.m\.', re.IGNORECASE),
            "clause_cue": re.compile(
                r'^(?:(?:uh|um|er|ah|eh)[\s,]+)*([^.!?]{3,120}?)\s+(?:no,?\s+wait|sorry,?\s+wait|or\s+actually|no,?\s+sorry)(?:[\s,]+(?:i\s+mean|actually))?[\s,]+(.+)$',
                re.IGNORECASE,
            ),
            "ellipsis_phrase": re.compile(r'\b([A-Za-z0-9_-]+)\s+([A-Za-z]{1,4})\s*(?:\.{2,3}|…|\-)\s*\1\s+([A-Za-z0-9_-]+)\b', re.IGNORECASE),
            "ellipsis_word": re.compile(r'\b([A-Za-z]{2,5})\s*(?:\.{2,3}|…|\-)\s*([A-Za-z]{2,})\b', re.IGNORECASE),
            "sent_split": re.compile(r'(?<=[.!?])\s+'),
            "nxt_cue": re.compile(r'^(?:' + cls.CUE_PATTERN + r')[\s,]+(.*)', re.IGNORECASE),
            "m_split1": re.compile(r'^(.*?\b(?:is|was|are|were|need|needs|support|supports)\s+(?:in|at|on|for|from|to|into)?\s*(?:around\s+|about\s+)?)(.*)$', re.IGNORECASE),
            "m_split2": re.compile(r'^(.*?\b(?:to|in|at|into|for|under|over|with|on)\s+(?:around\s+|about\s+)?)(.*)$', re.IGNORECASE),
            "m_act": re.compile(r'\b([A-Za-z]+)\s+([^.!?]+?)[,\.]?\s+' + cls.CUE_PATTERN + r'[\s,\.]+\1\s+([^.!?]+)', re.IGNORECASE),
            "pat_day": re.compile(
                r'\b((?:(?:it\'?s|today\s+is|on)\s+)?)\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)[,\.]?\s*'
                + cls.CUE_PATTERN +
                r'[\s,\.]+(?:(?:it\'?s|today\s+is|on)\s+)?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b',
                re.IGNORECASE,
            ),
            "m_phr": re.compile(r'([^.!?|।]+?)[,\.]?\s+' + cls.CUE_PATTERN + r'[\s,\.]+(.+)', re.IGNORECASE),
            "pm_restore": re.compile(r'\bPM\b'),
            "am_restore": re.compile(r'\bAM\b'),
            "space_punct": re.compile(r'\s+([,.:;?!])'),
            "multi_dot": re.compile(r'\.\s*\.+'),
            "multi_space": re.compile(r'[ \t]{2,}'),
        }
        return cls._PATS

    @classmethod
    def resolve(cls, text: str) -> str:
        if not text or not text.strip():
            return text

        result = text.strip()
        try:
            from app.intelligence.post_processing import normalize_time_expressions
            result = normalize_time_expressions(result)
        except Exception:
            pass
        low = result.lower()
        has_cue = any(k in low for k in cls._CUE_QUICK_KEYWORDS)
        has_ellipsis = (".." in result or "…" in result or "-" in result)
        has_sent_boundary = (". " in result or "! " in result or "? " in result)

        # Ultra-fast path for clean single-sentence utterances without correction cues or ellipses
        if not has_cue and not has_ellipsis and not has_sent_boundary and len(result.split()) < 6:
            pats = cls._get_pats()
            result = pats["space_punct"].sub(r'\1', result)
            result = pats["multi_dot"].sub('.', result)
            return pats["multi_space"].sub(' ', result).strip()

        pats = cls._get_pats()

        # 0. Protect decimals and time abbreviations from sentence splitting
        result = pats["dec"].sub(r'\1__DOT__\2', result)
        if "p.m." in low:
            result = pats["pm_sent"].sub('PM.', result)
            result = pats["pm"].sub('PM', result)
        if "a.m." in low:
            result = pats["am_sent"].sub('AM.', result)
            result = pats["am"].sub('AM', result)

        if has_cue:
            # 0a. Run targeted AIPolishBrain overrides first (budget/duration/day/month/standard)
            #     so targeted replacements never accidentally trigger coarse clause-level deletion.
            try:
                from app.intelligence.ai_polish_brain import AIPolishBrain
                result = AIPolishBrain.resolve_self_corrections(result)
            except Exception:
                pass

            # 0b. Pre-clean intra-sentence filler + compound cue ONLY for genuine short restarts
            #     or overlapping clauses (never discard earlier unrelated speech in a long sentence).
            _m_clause_cue = pats["clause_cue"].match(result)
            if _m_clause_cue:
                before_cue = _m_clause_cue.group(1).strip()
                after_cue = _m_clause_cue.group(2).strip()
                if "." not in before_cue and "!" not in before_cue and "?" not in before_cue and after_cue:
                    sw = {"a", "an", "the", "is", "are", "was", "were", "to", "in", "on", "at", "and", "or", "i", "we", "you", "my", "it"}
                    bw = [w.lower() for w in re.findall(r"\b\w+\b", before_cue)]
                    aw = [w.lower() for w in re.findall(r"\b\w+\b", after_cue)]
                    b_content = {w[:4] for w in bw if w not in sw and len(w) >= 3}
                    a_content = {w[:4] for w in aw if w not in sw and len(w) >= 3}
                    if len(bw) <= 5 or (b_content and a_content and (b_content & a_content)):
                        result = after_cue[0].upper() + after_cue[1:]

        # 1. Clean false start ellipsis restarts: "Use Gemini Fl... Gemini Flow." -> "Use Gemini Flow."
        if has_ellipsis:
            result = pats["ellipsis_phrase"].sub(r'\1 \3', result)
            result = pats["ellipsis_word"].sub(
                lambda m: m.group(2) if m.group(2).lower().startswith(m.group(1).lower()) else m.group(0),
                result,
            )

        # 2. Multi-sentence elliptical and cue-driven replacement loop
        if has_cue and (has_sent_boundary or "." in result or "!" in result or "?" in result):
            for _ in range(4):
                sentences = [s.strip() for s in pats["sent_split"].split(result) if s.strip()]
                if len(sentences) < 2:
                    break
                new_sentences = []
                i = 0
                changed = False
                while i < len(sentences):
                    curr_s = sentences[i]
                    if i + 1 < len(sentences):
                        nxt_s = sentences[i + 1]
                        m_cue = pats["nxt_cue"].match(nxt_s)
                        if m_cue:
                            correction_payload = m_cue.group(1).strip()
                            curr_clean = curr_s.rstrip('.!?')
                            curr_words = curr_clean.split()
                            corr_words = correction_payload.rstrip('.!?').split()

                            if corr_words:
                                matching_prefix = 0
                                for a, b in zip(curr_words, corr_words):
                                    if a.lower() == b.lower():
                                        matching_prefix += 1
                                    else:
                                        break
                                if matching_prefix >= 1:
                                    res_s = curr_words[:matching_prefix] + corr_words[matching_prefix:]
                                    combined = " ".join(res_s) + "."
                                    new_sentences.append(combined[0].upper() + combined[1:])
                                    i += 2
                                    changed = True
                                    continue

                                prep_match = -1
                                for idx_w, w in enumerate(curr_words):
                                    if w.lower() == corr_words[0].lower():
                                        prep_match = idx_w
                                        break
                                if prep_match != -1:
                                    combined = " ".join(curr_words[:prep_match] + corr_words) + "."
                                    new_sentences.append(combined[0].upper() + combined[1:])
                                    i += 2
                                    changed = True
                                    continue

                                m_split = pats["m_split1"].match(curr_clean) or pats["m_split2"].match(curr_clean)
                                if m_split:
                                    subj_prefix = m_split.group(1)
                                    combined = f"{subj_prefix}{correction_payload}".rstrip('.!?') + "."
                                    new_sentences.append(combined[0].upper() + combined[1:])
                                    i += 2
                                    changed = True
                                    continue

                                combined = correction_payload.rstrip('.!?') + "."
                                new_sentences.append(combined[0].upper() + combined[1:])
                                i += 2
                                changed = True
                                continue

                    new_sentences.append(curr_s)
                    i += 1

                if not changed:
                    break
                result = " ".join(new_sentences)

        # 3. Chained intra-sentence self-corrections loop
        if has_cue:
            for _ in range(4):
                prev = result

                m_act = pats["m_act"].search(result)
                if m_act:
                    v = m_act.group(1)
                    arg2 = m_act.group(3).strip()
                    start_p, end_p = m_act.span()
                    repl = f"{v} {arg2}".strip()
                    if repl and repl[0].islower():
                        repl = repl[0].upper() + repl[1:]
                    result = result[:start_p] + repl + result[end_p:]
                    continue

                if pats["pat_day"].search(result):
                    result = pats["pat_day"].sub(lambda m: f"{m.group(1)}{m.group(3)}" if m.group(1).strip() else f"It's {m.group(3)}", result)
                    continue

                m_phr = pats["m_phr"].search(result)
                if m_phr:
                    cl1 = m_phr.group(1).strip()
                    cl2 = m_phr.group(2).strip()
                    w1 = set(re.findall(r'\b\w+\b', cl1.lower()))
                    w2 = set(re.findall(r'\b\w+\b', cl2.lower()))
                    sw = {'a', 'an', 'the', 'it', 'is', 'was', 'to', 'in', 'on', 'at', 'and', 'or', 'so', 'my', 'your', 'we', 'i'}
                    cw1 = w1 - sw
                    cw2 = w2 - sw
                    common = cw1 & cw2
                    has_pause_before_cue = bool(re.search(r'(?:,|…|\.{2,})\s*$', result[:m_phr.start() + len(cl1) + 2]))
                    has_digits_pair = bool(re.search(r'\d', cl1) and re.search(r'\d', cl2))
                    if (
                        (common and len(common) / max(len(cw1), 1) >= 0.4)
                        or (len(w1) <= 5 and len(w2) <= 5 and cw1 and (has_pause_before_cue or has_digits_pair))
                        or any(ord(c) > 127 for c in cl1)
                    ):
                        cl2_clean = cl2[0].upper() + cl2[1:] if cl2 else ""
                        start_p, end_p = m_phr.span()
                        result = result[:start_p] + cl2_clean + result[end_p:]
                        continue

                if result == prev:
                    break

        # 4. Replacements without keyword:
        #    a) Day contrast: "Today is Friday. Today is Saturday." -> "Today is Saturday."
        #    b) Short phrase refinement: "My main project. My mini project." -> "My mini project."
        if has_sent_boundary:
            sentences = [s.strip() for s in pats["sent_split"].split(result) if s.strip()]
            if len(sentences) > 1:
                clean_s = []
                skip_idx = set()
                _temporal_contrast = {'yesterday', 'today', 'tomorrow', 'before', 'after', 'first', 'second', 'next', 'then'}
                for i in range(len(sentences)):
                    if i in skip_idx:
                        continue
                    curr = sentences[i]
                    if i + 1 < len(sentences):
                        nxt = sentences[i + 1]
                        c_clean = re.sub(r'[^\w\s]', '', curr).lower().split()
                        n_clean = re.sub(r'[^\w\s]', '', nxt).lower().split()

                        if len(c_clean) >= 3 and len(n_clean) >= 3:
                            days = {'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'}
                            if c_clean[:2] == n_clean[:2] and c_clean[-1] in days and n_clean[-1] in days:
                                skip_idx.add(i)
                                continue

                        # Short template refinement without explicit cue:
                        # e.g. "My main project. My mini project." -> "My mini project."
                        if (
                            2 <= len(c_clean) <= 7
                            and len(c_clean) == len(n_clean)
                            and c_clean != n_clean
                            and not (_temporal_contrast & (set(c_clean) ^ set(n_clean)))
                        ):
                            same_pos = sum(1 for a, b in zip(c_clean, n_clean) if a == b)
                            if c_clean[0] == n_clean[0] and c_clean[-1] == n_clean[-1] and same_pos >= len(c_clean) - 1:
                                skip_idx.add(i)
                                continue

                    clean_s.append(curr)

                result = " ".join(clean_s)

        # 4b. Intra-sentence unpunctuated phrase refinement:
        #     e.g. "my main project my mini project" -> "my mini project"
        raw_tokens = result.split()
        if len(raw_tokens) >= 6:
            _changed_span = True
            while _changed_span and len(raw_tokens) >= 6:
                _changed_span = False
                for k in (5, 4, 3):
                    if len(raw_tokens) < 2 * k:
                        continue
                    for idx in range(len(raw_tokens) - 2 * k + 1):
                        s1 = raw_tokens[idx:idx + k]
                        s2 = raw_tokens[idx + k:idx + 2 * k]
                        w1 = [re.sub(r'[^\w]', '', t).lower() for t in s1]
                        w2 = [re.sub(r'[^\w]', '', t).lower() for t in s2]
                        if (
                            all(w1) and all(w2)
                            and w1 != w2
                            and w1[0] == w2[0]
                            and w1[-1] == w2[-1]
                            and not any(t in {'and', 'or', 'vs', 'versus', 'to', 'for'} for t in (w1[0], w1[-1]))
                            and sum(1 for a, b in zip(w1, w2) if a == b) >= k - 1
                        ):
                            # Preserve leading capitalization if s1 was capitalized at sentence start
                            if s1[0][0].isupper() and s2[0][0].islower():
                                s2 = [s2[0][0].upper() + s2[0][1:]] + s2[1:]
                            raw_tokens = raw_tokens[:idx] + s2 + raw_tokens[idx + 2 * k:]
                            _changed_span = True
                            break
                    if _changed_span:
                        break
            result = " ".join(raw_tokens)

        # 5. Restore protected decimals (keep canonical uppercase AM / PM time formatting)
        if '__DOT__' in result:
            result = result.replace('__DOT__', '.')
        try:
            from app.intelligence.post_processing import normalize_time_expressions
            result = normalize_time_expressions(result)
        except Exception:
            pass

        # Normalize spaces before punctuation
        result = pats["space_punct"].sub(r'\1', result)
        result = pats["multi_dot"].sub('.', result)
        result = pats["multi_space"].sub(' ', result).strip()

        return result


class VoiceTriggerExpander:
    """
    Expands configured voice trigger phrases into saved text content.
    - Operates at the beginning, middle, or end of longer utterances.
    - Preserves surrounding sentences and spacing.
    - Normalizes case, punctuation, and phrase boundary variants.
    - Expands exactly once per trigger occurrence.
    """
    @staticmethod
    def shield_snippets(text: str, snippets: List[Dict[str, str]]) -> Tuple[str, List[Tuple[str, str]]]:
        """
        Expands Quick Text triggers first, then shields each expanded snippet body
        with a sentinel placeholder (__SNIPPET_PLACEHOLDER_<idx>__) before Tier-2 LLM polish.
        Returns (shielded_text, [(placeholder, original_body), ...]).
        """
        if not text or not snippets:
            return text, []

        expanded = VoiceTriggerExpander.expand_triggers(text, snippets)
        shielded = expanded
        shielded_pairs: List[Tuple[str, str]] = []

        # Deduplicate bodies and replace longest bodies first to avoid partial collisions
        bodies: List[str] = []
        seen = set()
        for snip in snippets:
            body = (snip.get("content") or snip.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            if body and body not in seen and body in shielded:
                seen.add(body)
                bodies.append(body)
        bodies.sort(key=len, reverse=True)

        for idx, body in enumerate(bodies):
            placeholder = f"__SNIPPET_PLACEHOLDER_{idx}__"
            if body in shielded:
                shielded = shielded.replace(body, placeholder)
                shielded_pairs.append((placeholder, body))

        return shielded, shielded_pairs

    @staticmethod
    def restore_snippets(text: str, shielded_pairs: List[Tuple[str, str]]) -> str:
        """Restores original Quick Text snippet bodies from sentinel placeholders without gluing stray dots onto URLs or punctuated blocks."""
        if not text or not shielded_pairs:
            return text
        restored = text
        for placeholder, body in shielded_pairs:
            body_s = body.strip()
            strip_glued_dot = bool(
                "\n" in body_s
                or body_s.endswith((".", "!", "?", ":", ";", "/"))
                or re.match(r'^(?:https?://|www\.)', body_s, re.I)
                or ("@" in body_s and " " not in body_s)
            )
            dot_pat = r'\.?' if strip_glued_dot else ''
            restored = re.sub(
                r'(?:(?:\bplease\s+)?\b(?:insert|paste|type)\s+)?' + re.escape(placeholder) + dot_pat,
                lambda _m, b=body: b,
                restored,
                flags=re.IGNORECASE,
            )
        return restored

    @staticmethod
    def expand_triggers(text: str, snippets: List[Dict[str, Any]]) -> str:
        if not text or not snippets:
            return text

        from app.config import extract_snippet_triggers

        result = text.replace("\r\n", "\n").replace("\r", "\n")

        # Idempotency guard: shield any already-expanded snippet bodies first so
        # trigger phrases embedded inside a snippet's own text can never re-expand.
        existing_shields: List[Tuple[str, str]] = []
        seen_bodies: Set[str] = set()
        candidate_bodies: List[str] = []
        for s in snippets:
            if not isinstance(s, dict):
                continue
            b = (s.get("content") or s.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            if b and b not in seen_bodies:
                seen_bodies.add(b)
                candidate_bodies.append(b)
        candidate_bodies.sort(key=len, reverse=True)
        for idx, b in enumerate(candidate_bodies):
            if b in result:
                tok = f"__EXPAND_EXISTING_SNIP_{idx}__"
                result = result.replace(b, tok)
                existing_shields.append((tok, b))

        low_result = result.lower()

        def normalize_tokens(s: str) -> List[str]:
            return re.sub(r"[^\w\s]", " ", s).lower().split()

        trig_part_cache = globals().setdefault("_TRIGGER_PART_CACHE", {})
        trig_pat_cache = globals().setdefault("_TRIGGER_REGEX_CACHE", {})

        for snip in snippets:
            triggers = extract_snippet_triggers(snip)
            content = (snip.get("content") or snip.get("text") or "").strip() if isinstance(snip, dict) else ""
            if not triggers or not content:
                continue

            # Deduplicate by normalized token sequence and sort longest-first so multi-word
            # triggers match before shorter sub-phrases.
            variant_entries: List[Tuple[Tuple[str, ...], str]] = []
            seen_tok_tuples: Set[Tuple[str, ...]] = set()
            for trig_var in triggers:
                part_entry = trig_part_cache.get(trig_var)
                if part_entry is None:
                    trig_tokens = tuple(normalize_tokens(trig_var))
                    if not trig_tokens:
                        part_entry = ((), "")
                    else:
                        pattern_parts = [re.escape(t) for t in trig_tokens]
                        regex_str = r"\b" + r"(?:[^\w\s]*\s+[^\w\s]*|[^\w\s]+)".join(pattern_parts) + r"\b[^\w\s]*"
                        part_entry = (trig_tokens, regex_str)
                    if len(trig_part_cache) > 512:
                        trig_part_cache.clear()
                    trig_part_cache[trig_var] = part_entry

                trig_tokens, regex_str = part_entry
                if not trig_tokens or not regex_str or trig_tokens in seen_tok_tuples:
                    continue
                seen_tok_tuples.add(trig_tokens)
                variant_entries.append((trig_tokens, regex_str))

            if not variant_entries:
                continue

            variant_entries.sort(key=lambda item: (-len(item[0]), -len(item[1])))
            active_parts = [part for toks, part in variant_entries if all(t in low_result for t in toks)]
            if not active_parts:
                continue

            combined_key = tuple(active_parts)
            pattern = trig_pat_cache.get(combined_key)
            if pattern is None:
                combined_str = active_parts[0] if len(active_parts) == 1 else (r"(?:" + "|".join(active_parts) + r")")
                pattern = re.compile(combined_str, re.IGNORECASE)
                if len(trig_pat_cache) > 256:
                    trig_pat_cache.clear()
                trig_pat_cache[combined_key] = pattern

            # Expand every occurrence left-to-right without re-scanning inserted content
            search_pos = 0
            while True:
                m = pattern.search(result, search_pos)
                if not m:
                    break
                start, end = m.span()
                prefix = result[:start].rstrip()
                suffix = result[end:].lstrip()

                # Strip spoken insertion cues immediately preceding the snippet trigger
                if re.search(r'(?:^|\s)(?:please\s+)?(?:insert|paste|type)$', prefix, re.IGNORECASE):
                    prefix = re.sub(r'(?:,\s*|\s+)?\b(?:please\s+)?(?:insert|paste|type)\s*$', '', prefix, flags=re.IGNORECASE).strip()
                elif re.match(r'^(?:please\s+)?(?:insert|paste|type|add)\b', prefix, re.IGNORECASE) and len(prefix.split()) <= 3:
                    prefix = re.sub(r'^(?:please\s+)?(?:insert|paste|type|add)\s*', '', prefix, flags=re.IGNORECASE).strip()

                mid_sentence_connectors = {
                    "to", "at", "for", "with", "in", "on", "from", "of", "by", "as", "into",
                    "via", "about", "using", "add", "then", "and", "or", "the", "a", "an",
                    "my", "your", "this", "that"
                }
                prefix_tokens_clean = [w.rstrip(".,!?:;").lower() for w in prefix.split() if w.rstrip(".,!?:;")]
                while prefix_tokens_clean and prefix_tokens_clean[-1] in {"uh", "um", "er", "ah", "eh"}:
                    prefix_tokens_clean.pop()
                last_prefix_word = prefix_tokens_clean[-1] if prefix_tokens_clean else ""
                if prefix and not prefix.endswith((".", "!", "?", ":", ";", ",")) and last_prefix_word not in mid_sentence_connectors:
                    prefix = prefix + "."

                inserted = content
                is_structured_or_url = bool(
                    "\n" in inserted
                    or re.match(r'^(?:https?://|www\.)', inserted.strip(), re.I)
                    or inserted.strip().endswith(("/", "@", "=", "-"))
                    or ("@" in inserted.strip() and " " not in inserted.strip())
                )
                first_suffix_word = suffix.split()[0].rstrip(".,!?:;").lower() if suffix.split() else ""
                continuation_suffix_words = {
                    "and", "or", "with", "for", "to", "in", "on", "at", "from", "before", "after",
                    "while", "when", "then", "itself", "himself", "herself", "themselves", "is",
                    "are", "was", "were", "will", "would", "can", "could", "should", "has", "have",
                    "directly", "here", "there", "now", "today", "too", "also", "please"
                }
                # Only capitalize suffix when prefix ended a sentence AND inserted isn't mid-sentence URL/path
                if (
                    suffix
                    and suffix[0].islower()
                    and prefix.endswith((".", "!", "?"))
                    and last_prefix_word not in mid_sentence_connectors
                    and first_suffix_word not in continuation_suffix_words
                ):
                    suffix = suffix[0].upper() + suffix[1:]

                mid_sentence_suffix = (
                    bool(prefix)
                    and (not prefix.endswith((".", "!", "?", ":", ";")) or last_prefix_word in mid_sentence_connectors)
                    and bool(suffix)
                    and suffix[0].islower()
                )
                if (
                    suffix
                    and not is_structured_or_url
                    and not mid_sentence_suffix
                    and not inserted.endswith((".", "!", "?", ":", ";"))
                    and first_suffix_word not in continuation_suffix_words
                ):
                    inserted = inserted + "."

                if prefix and suffix:
                    new_prefix_block = f"{prefix} {inserted}"
                    result = f"{new_prefix_block} {suffix}".strip()
                    search_pos = len(new_prefix_block) + 1
                elif prefix:
                    new_prefix_block = f"{prefix} {inserted}"
                    result = new_prefix_block.strip()
                    search_pos = len(result)
                else:
                    result = f"{inserted} {suffix}".strip() if suffix else content
                    search_pos = len(inserted) + (1 if suffix else 0)

                low_result = result.lower()

        for tok, b in existing_shields:
            result = result.replace(tok, b)

        return result

    @staticmethod
    def shield_triggers(text: str, snippets: List[Dict[str, Any]]) -> Tuple[str, List[Tuple[str, str]]]:
        """Shields unexpanded Quick Text trigger spans without expanding multiline bodies mid-stream."""
        if not text or not snippets:
            return text, []

        from app.config import extract_snippet_triggers

        result = text
        low_result = result.lower()
        pairs: List[Tuple[str, str]] = []
        all_variants: List[str] = []
        seen_v: Set[str] = set()
        for snip in snippets:
            if not isinstance(snip, dict):
                continue
            for tv in extract_snippet_triggers(snip):
                tl = tv.lower()
                if tl and tl not in seen_v:
                    seen_v.add(tl)
                    all_variants.append(tv)
        # Longest trigger variants first so multi-word triggers win over sub-phrases
        all_variants.sort(key=lambda s: len(s.split()), reverse=True)

        for trig_var in all_variants:
            toks = re.sub(r"[^\w\s]", " ", trig_var).lower().split()
            if not toks or not all(t in low_result for t in toks):
                continue
            pat = re.compile(
                r"\b" + r"(?:[^\w\s]*\s+[^\w\s]*|[^\w\s]+)".join(re.escape(t) for t in toks) + r"\b",
                re.IGNORECASE,
            )
            def _rep(m: re.Match) -> str:
                tok = f"__QT_TRIG_SHIELD_{len(pairs)}__"
                pairs.append((tok, m.group(0)))
                return tok
            updated = pat.sub(_rep, result)
            if updated != result:
                result = updated
                low_result = result.lower()

        return result, pairs


class GrammarAndPunctuationProcessor:
    """
    Applies grammar and punctuation processing according to mode and language:
    - Mode 1: Verbatim transcription (preserves spoken words, minimal punctuation).
    - Mode 2: Clean Dictation (Default) (fixes punctuation, capitalization, obvious grammar, self-corrections, filler removal).
    - Mode 3: AI Polish / Rewrite (executive restructuring, bullets, high polish).
    - Language safety: Never applies English grammar rules to non-English languages.
    """
    @staticmethod
    def clean_hesitations(text: str) -> str:
        """Removes spoken hesitation sounds (uh, um, er, erm) and stutters while preserving conversational words (basically, so, well, yeah) and agreement (uh-huh)."""
        if not text:
            return ""
        t = text
        t = re.sub(r'\buh[\s-]+huh\b', '__UH_HUH__', t, flags=re.IGNORECASE)
        t = re.sub(r'\b(Ah|Oh),\s+now\b', r'__EXCL_NOW__', t, flags=re.IGNORECASE)
        # Protect conversational intro comma 'Yeah, so basically,'
        t = re.sub(r'\b(basically|actually|meanwhile|specifically),\s*(?:uh|um|er|erm)\s*,?', r'\1,', t, flags=re.IGNORECASE)
        t = re.sub(r',\s*(?:uh|um|er|erm)\s*,?', ' ', t, flags=re.IGNORECASE)
        t = re.sub(r'\b(?:uh|um|er|erm)[\s,]+(?:uh|um|er|erm)\b', '', t, flags=re.IGNORECASE)
        t = re.sub(r'^[,\s]*(?:uh|um|er|erm)\b[,\s]*', '', t, flags=re.IGNORECASE)
        t = re.sub(r'\b(?:uh|um|er|erm)\b[,\s]*', '', t, flags=re.IGNORECASE)
        t = t.replace('__UH_HUH__', 'uh-huh')
        t = t.replace('__EXCL_NOW__', 'Ah, now')
        t = re.sub(r'\s*,\s*,+', ',', t)
        t = re.sub(r'\b(I\s+am|he\s+is|we\s+are|they\s+are),\s+', r'\1 ', t, flags=re.IGNORECASE)
        t = re.sub(r'\s+([,.:;?!])', r'\1', t)
        t = re.sub(r'[ \t]{2,}', ' ', t).strip()
        if t and t[0].islower():
            t = t[0].upper() + t[1:]
        return t

    @classmethod
    def polish_clean_dictation(cls, text: str) -> str:
        """
        Specialized clean dictation pass:
        - Eliminates verbal fillers and hesitation stutters
        - Collapses repeated starts and re-takes
        - Refines conversational Indian English phrasing to clean, articulate English without changing meaning
        """
        t = cls.clean_hesitations(text)
        
        # General stutters and immediate word repetitions (e.g. "I I", "the the", "with with")
        t = re.sub(r'\b([A-Za-z]{2,})\s+\1\b', r'\1', t, flags=re.IGNORECASE)
        t = re.sub(r'\b([A-Za-z]{2,})\s+\1\b', r'\1', t, flags=re.IGNORECASE)

        # Common spelling/homophone corrections
        t = re.sub(r'\bcheque\s+(whether|that|if)\b', r'check \1', t, flags=re.IGNORECASE)

        # Introductory punctuation for greetings
        t = re.sub(r'^(Hello|Hi|Hey)\s+(I\b|[a-z])', r'\1, \2', t)
        t = re.sub(r'\bi\b', 'I', t)
        
        t = re.sub(r'\s*,\s*,+', ',', t)
        t = re.sub(r'\s+([,.:;?!])', r'\1', t)
        t = re.sub(r'[ \t]{2,}', ' ', t).strip()
        return t

    @staticmethod
    def process(text: str, mode: str = "clean_dictation", language: str = "en") -> str:
        if not text or not text.strip():
            return ""

        t = text.strip()

        # Mode 1: Verbatim
        if mode == "verbatim":
            t = re.sub(r'\s+([,.:;?!])', r'\1', t)
            if t and t[0].islower() and not ('\u10d0' <= t[0] <= '\u10ff') and not t.startswith("http"):
                t = t[0].upper() + t[1:]
            return t

        # Non-English language handling (e.g. Hindi, Marathi, German, French, Telugu)
        # When language is explicitly None or multi-language, treat as non-English / pass-through
        is_english = bool(language) and str(language).lower() in ("en", "eng", "english")

        if is_english:
            from app.intelligence.ai_polish_brain import AIPolishBrain
            # First clean hesitations, stutters, and phrasing
            t = GrammarAndPunctuationProcessor.polish_clean_dictation(t)
            # Apply general grammar enhancements
            t = AIPolishBrain.correct_grammar(t)
            # Automatic bullet structuring when spoken sequentially
            if re.search(r'\b(?:first\s+is|firstly)\b', t, re.IGNORECASE):
                t = AIPolishBrain.smart_bullet_formatter(t)

        # Mode 3: AI Polish
        if mode in ("smart_polish", "ai_polish", "rewrite"):
            from app.intelligence.ai_polish_brain import AIPolishBrain
            t = AIPolishBrain.intelligent_structure_formatting(t)
            t = AIPolishBrain.smart_bullet_formatter(t)

        # Clean punctuation spacing
        t = re.sub(r'\s+([,.:;?!])', r'\1', t)
        if t and t[0].islower() and not ('\u10d0' <= t[0] <= '\u10ff') and not t.startswith("http"):
            t = t[0].upper() + t[1:]

        return t


_DICT_REGEX_CACHE: Dict[Tuple[Tuple[str, str], ...], List[Tuple[str, Optional[re.Pattern], Optional[re.Pattern], str]]] = {}
_VOCAB_REGEX_CACHE: Dict[Tuple[str, ...], List[Tuple[str, str, re.Pattern]]] = {}
_URL_SHIELD_RE = re.compile(r'https?://[^\s<>"]+')
_IDE_TAG_RE = re.compile(
    r'(\b(?:tag|file|look at|check|in|see)\s+)?\b([a-zA-Z0-9_\-]+\.(?:py|ts|tsx|js|jsx|json|md|html|css|cpp|c|h|cs|java|go|rs|sh|yaml|yml|sql))\b',
    re.IGNORECASE,
)
_QUESTION_START_RE = re.compile(r'^(?:can|could|would|will|is|are|does|do|did|what|where|why|how|who|which)\b', re.IGNORECASE)
_GREETING_LEAD_RE = re.compile(
    r'^(?:(?:hey|hi|hello)(?:\s+[A-Z][a-z]+)?|okay|ok|well|so|actually|btw|by\s+the\s+way)[,:\s]+',
    re.IGNORECASE,
)
_AUX_QUESTION_RE = re.compile(
    r'^(?:can|could|would|will|shall|should|may|might|is|are|was|were|am|do|does|did|have|has|had|'
    r'aren\'?t|isn\'?t|wasn\'?t|weren\'?t|don\'?t|doesn\'?t|didn\'?t|won\'?t|wouldn\'?t|can\'?t|couldn\'?t|shouldn\'?t|haven\'?t|hasn\'?t|hadn\'?t)\s+'
    r'(?:i|you|we|they|he|she|it|there|this|that|these|those|the|a|an|my|our|your|his|her|their|someone|somebody|anyone|anybody|everyone|nobody|[A-Z][a-z]+)\b',
    re.IGNORECASE,
)
_WH_DIRECT_Q_RE = re.compile(
    r'^(?:(?:what|where|why|how|when|who|whose)\s+'
    r'(?:is|are|was|were|am|do|does|did|can|could|will|would|shall|should|may|might|have|has|had|'
    r'isn\'?t|aren\'?t|wasn\'?t|weren\'?t|don\'?t|doesn\'?t|didn\'?t|haven\'?t|hasn\'?t|won\'?t|wouldn\'?t|can\'?t|couldn\'?t|shouldn\'?t|'
    r'time|about|else|if)|'
    r'which\s+(?:(?:do|does|did|can|could|will|would|shall|should|have|has)\s+(?:you|we|they|i|he|she|it|this|that|one)|'
    r'(?:is|are|was|were)\s+(?:better|best|worse|worst|easier|faster|cheaper|harder|yours|mine|ours|theirs|it|this|that|right|correct)))\b',
    re.IGNORECASE,
)
_CONNECTIVE_REL_WHICH_RE = re.compile(
    r'^(?:so|and|but|plus)[,:\s]+which\s+(?:is|are|was|were|can|could|will|would|should|may|might|has|have|makes|means)\b(?!.*\b(?:you|we)\s+(?:prefer|want|need|think)\b)',
    re.IGNORECASE,
)
_WH_NP_Q_RE = re.compile(
    r'^(?:what|which|whose)\s+(?:[a-z]+\s+){1,2}(?:is|are|was|were|do|does|did|can|could|will|would|should|have|has)\b',
    re.IGNORECASE,
)
_HOW_DEG_Q_RE = re.compile(
    r'^how\s+(?:many|much|long|far|often|fast|soon|old)\s+(?:is|are|was|were|do|does|did|can|could|will|would|should|have|has|\w+\s+(?:is|are|was|were|do|does|did|can|could|will|would|should|have|has))\b',
    re.IGNORECASE,
)
_WH_DECLARATIVE_RE = re.compile(
    r'^(?:what|where|why|how|when)\s+(?:i|we|you|they|he|she|it|this|that|the\s+\w+)\s+(?!is\b|are\b|was\b|were\b|do\b|does\b|did\b|can\b|could\b|will\b|would\b|should\b|have\b|has\b)\w+.*\b(?:is|are|was|were)\b',
    re.IGNORECASE,
)
_TRANSITION_ADV_COMMA_RE = re.compile(
    r'^(However|Therefore|Meanwhile|Furthermore|Moreover|Additionally|Unfortunately|Fortunately)\s+'
    r'(?=(?:i|we|you|they|he|she|it|the|this|that|there|our|my|a|an)\b)',
)
_INTRO_SUBORDINATE_COMMA_RE = re.compile(
    r'^((?:If|When|While|Although|Because|Since|Once|After|Before|Unless)\s+'
    r'(?:the\s+|a\s+|an\s+|this\s+|that\s+|our\s+|my\s+|your\s+)?\w+(?:\s+\w+){1,8}?)\s+'
    r'(?=(?:then\s+)?(?:i|we|you|they|he|she|it|there|no\s+\w+)\s+'
    r'(?:am|is|are|was|were|have|has|had|will|would|can|could|should|may|might|must|need|want|stay|stayed|go|went|dropped|decreases|do|did|don\'?t|didn\'?t|won\'?t|buffered|checked|tested|found)\b)',
    re.IGNORECASE,
)
_COORD_CLAUSE_COMMA_RE = re.compile(
    r'^([^,;:]{15,}?)\s+(but|so)\s+'
    r'(?=(?:i|we|you|they|he|she|it|there|the\s+\w+)\s+'
    r'(?:am|is|are|was|were|have|has|had|will|would|can|could|should|need|want|got|did|didn\'?t|don\'?t|went|stayed|finished|deployed|buffered|tested|found)\b)',
    re.IGNORECASE,
)


def is_interrogative_sentence(sentence: str) -> bool:
    """
    Distinguishes true questions from declarative WH-clauses (e.g. 'What I need is...',
    'So, which can be easy...') while catching greeting-prefixed and comma-appended questions.
    """
    if not sentence:
        return False
    s = sentence.strip().rstrip('.!?')
    if not s:
        return False
    if _CONNECTIVE_REL_WHICH_RE.match(s):
        return False
    # Strip up to two leading greeting/interjection prefixes
    for _ in range(2):
        stripped = _GREETING_LEAD_RE.sub('', s, count=1).strip()
        if stripped == s or not stripped:
            break
        s = stripped
    if _WH_DECLARATIVE_RE.match(s):
        return False
    if (
        _AUX_QUESTION_RE.match(s)
        or _WH_DIRECT_Q_RE.match(s)
        or _WH_NP_Q_RE.match(s)
        or _HOW_DEG_Q_RE.match(s)
    ):
        return True
    # Catch natural run-on spoken questions ending with an auxiliary/WH clause after a comma:
    # e.g. "Hey, hello, ..., with respect to some procedures, can you just make sure it works correctly"
    if "," in s:
        tail_clause = s.rsplit(",", 1)[-1].strip()
        tail_clause = re.sub(r'^(?:and|or|so)\s+', '', tail_clause, flags=re.IGNORECASE).strip()
        if tail_clause and not _WH_DECLARATIVE_RE.match(tail_clause):
            if _AUX_QUESTION_RE.match(tail_clause) or _WH_DIRECT_Q_RE.match(tail_clause) or _WH_NP_Q_RE.match(tail_clause):
                return True
    return False


def apply_clause_boundary_punctuation(text: str) -> str:
    """
    Enhances clause-level comma placement for English dictation:
    - Transition adverbs at sentence start ('However, ...', 'Therefore, ...')
    - Introductory subordinate clauses ('Since the buffer was preserved, no frames were dropped')
    - Independent clauses joined by 'but' / 'so' ('..., but the frontend is pending')
    """
    if not text or not text.strip():
        return text
    lines = text.split("\n")
    out_lines = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith(("•", "-", "*", "http://", "https://")) or "@" in s:
            out_lines.append(line)
            continue
        # Process sentence-by-sentence while preserving separators
        parts = re.split(r'([.!?]+\s+)', line)
        rebuilt = []
        for idx in range(0, len(parts), 2):
            seg = parts[idx]
            sep = parts[idx + 1] if idx + 1 < len(parts) else ""
            seg_s = seg.strip()
            if seg_s and not seg_s.startswith(("__PIPELINE_SNIP_", "__SNIPPET_PLACEHOLDER_")):
                if seg_s[0].islower() and not seg_s.startswith(("http", "@", "__")):
                    seg_s = seg_s[0].upper() + seg_s[1:]
                if "," not in seg_s and ";" not in seg_s and len(seg_s.split()) >= 4:
                    seg_s = _TRANSITION_ADV_COMMA_RE.sub(r'\1, ', seg_s)
                    if "," not in seg_s and len(seg_s.split()) >= 7:
                        seg_s = _INTRO_SUBORDINATE_COMMA_RE.sub(r'\1, ', seg_s)
                    if "," not in seg_s and len(seg_s.split()) >= 7:
                        seg_s = _COORD_CLAUSE_COMMA_RE.sub(r'\1, \2 ', seg_s)
                if sep.startswith(".") and not sep.startswith("..") and is_interrogative_sentence(seg_s):
                    sep = "?" + sep[1:]
                elif not sep and seg_s.endswith(".") and not seg_s.endswith("..") and is_interrogative_sentence(seg_s):
                    seg_s = seg_s[:-1].rstrip() + "?"
            rebuilt.append((seg_s if seg_s else seg) + sep)
        out_lines.append("".join(rebuilt))
    return "\n".join(out_lines)


def _apply_dictionary_fast(
    text: str,
    dictionary: List[Dict[str, str]],
    active_scope: str = "global",
) -> str:
    """Zero-import fast path equivalent to GeminiEngine.apply_dictionary with app-scope filtering and cached regexes."""
    if not text or not dictionary:
        return text

    norm_scope = str(active_scope or "global").strip().lower()
    scoped_entries = []
    for e in dictionary:
        if not isinstance(e, dict):
            continue
        e_scope = str(e.get("app_scope", "global") or "global").strip().lower()
        if norm_scope != "global" and e_scope != "global" and e_scope != norm_scope:
            continue
        scoped_entries.append((e.get("spoken", "").strip(), e.get("replacement", "").strip()))

    pairs = sorted(scoped_entries, key=lambda pair: len(pair[0]), reverse=True)
    single_dict_cache = globals().setdefault("_SINGLE_DICT_PAT_CACHE", {})
    result = text
    low = result.lower()
    for spoken, replacement in pairs:
        if not spoken or not replacement:
            continue
        core_spoken = spoken.strip(" \t\r\n.,!?;:'\"()[]{}-")
        core_low = core_spoken.lower()
        spoken_low = spoken.lower()
        if (not core_low or core_low not in low) and (spoken_low not in low):
            continue
        cached = single_dict_cache.get(spoken)
        if cached is None:
            pat_core = re.compile(r'(?<!\w)' + re.escape(core_spoken) + r'(?!\w)', re.IGNORECASE) if core_spoken else None
            pat_lit = re.compile(re.escape(spoken), re.IGNORECASE) if spoken != core_spoken else None
            cached = (pat_core, pat_lit)
            if len(single_dict_cache) > 512:
                single_dict_cache.clear()
            single_dict_cache[spoken] = cached
        pat_core, pat_lit = cached
        if pat_core is not None and core_low in low:
            result = pat_core.sub(lambda _m, rep=replacement: rep, result)
            low = result.lower()
        if pat_lit is not None and spoken_low in low:
            result = pat_lit.sub(lambda _m, rep=replacement: rep, result)
            low = result.lower()
    return result


def _apply_custom_vocab_fast(text: str, custom_vocab: List[str]) -> str:
    """Applies custom_vocabulary exact casing using lazy per-term cached compiled regexes."""
    if not text or not custom_vocab:
        return text
    term_pat_cache = globals().setdefault("_SINGLE_VOCAB_PAT_CACHE", {})
    result = text
    low = result.lower()
    for raw_t in custom_vocab:
        if not isinstance(raw_t, str):
            continue
        t_clean = raw_t.strip()
        if not t_clean:
            continue
        t_low = t_clean.lower()
        if t_low not in low:
            continue
        pat = term_pat_cache.get(t_clean)
        if pat is None:
            pat = re.compile(r'\b' + re.escape(t_clean) + r'\b', re.IGNORECASE)
            if len(term_pat_cache) > 512:
                term_pat_cache.clear()
            term_pat_cache[t_clean] = pat
        result = pat.sub(lambda _m, rep=t_clean: rep, result)
        low = result.lower()
    return result


class UniversalPipeline:
    """
    Unified Orchestrator: Every recognition model feeds its raw hypothesis through this engine.
    """
    def __init__(self, config_manager=None):
        self.config = config_manager
        self.reconciler = StreamingHypothesisReconciler()

    def process(
        self,
        raw_text: str,
        mode: str = "clean_dictation",
        language: str = "en",
        snippets: Optional[List[Dict[str, str]]] = None,
        dictionary: Optional[List[Dict[str, str]]] = None,
        vocab_engine: Optional[Any] = None,
        cleanup_level: Optional[str] = None,
        app_name: Optional[str] = None,
        app_category: Optional[str] = None,
        timing_out: Optional[Dict[str, float]] = None,
        auto_routed: bool = False,
        writing_style: Optional[str] = None,
    ) -> str:
        t_pipeline_start = time.perf_counter()
        if not raw_text or not raw_text.strip():
            if timing_out is not None:
                timing_out["pipeline_total_ms"] = round((time.perf_counter() - t_pipeline_start) * 1000.0, 2)
            return ""

        if snippets is None and self.config:
            if hasattr(self.config, "get_snippets"):
                snippets = self.config.get_snippets()
            elif hasattr(self.config, "get"):
                snippets = self.config.get("snippets", [])

        if dictionary is None and self.config:
            if hasattr(self.config, "get_dictionary"):
                dictionary = self.config.get_dictionary()
            elif hasattr(self.config, "get"):
                dictionary = self.config.get("dictionary", [])

        level = "auto"
        if cleanup_level:
            level = cleanup_level.lower().strip()
        elif self.config and hasattr(self.config, "get_cleanup_level"):
            level = self.config.get_cleanup_level().lower().strip()
        elif self.config and hasattr(self.config, "get"):
            level = str(self.config.get("cleanup_level", "auto")).lower().strip()

        auto_style_override = writing_style.lower().strip() if writing_style else None
        was_auto_resolved = (level in ("auto", "")) or bool(auto_routed)
        if level in ("auto", ""):
            try:
                from app.intelligence.app_intelligence import AutoCleanupRouter
                level, auto_style_override, raw_text, _ = AutoCleanupRouter.decide(
                    raw_text,
                    app_name=app_name or "",
                    app_category=app_category or "",
                    configured_cleanup="auto",
                    configured_style=(
                        str(self.config.get("writing_style", "auto"))
                        if (self.config and hasattr(self.config, "get"))
                        else "auto"
                    ),
                )
            except Exception:
                level = "light"

        is_dev = False
        if app_category and app_category.lower() in ("developer", "code", "terminal", "ide", "dev"):
            is_dev = True
        elif app_name and any(ide in app_name.lower() for ide in (
            "code", "cursor", "windsurf", "antigravity", "zed", "cline", "continue",
            "visual studio", "terminal", "powershell", "pwsh", "windowsterminal",
            "cmd", "clion", "pycharm", "intellij",
        )):
            is_dev = True
        active_scope = "code" if is_dev else "prose"

        # Step 0: Expand Quick Text triggers & shield ALL snippet bodies BEFORE Steps 1-8
        # so deduplication, self-correction, grammar, dictionary, VocabEngine, IDE @tagging,
        # and terminal punctuation NEVER mutate formatting, newlines, or terms inside snippets.
        t_qt0 = time.perf_counter()
        work_text = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
        _snip_shields: Dict[str, str] = {}
        if snippets:
            work_text = VoiceTriggerExpander.expand_triggers(work_text, snippets)
            bodies = sorted(
                {
                    (s.get("content") or s.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
                    for s in snippets
                    if isinstance(s, dict) and (s.get("content") or s.get("text") or "").strip()
                },
                key=len,
                reverse=True,
            )
            for idx, body in enumerate(bodies):
                if body in work_text:
                    tok = f"__PIPELINE_SNIP_{idx}__"
                    _snip_shields[tok] = body
                    work_text = work_text.replace(body, tok)
        t_qt1 = time.perf_counter()

        # Wispr Flow Auto Cleanup Level: 'none' (Bypass all rewriting, apply only explicit snippets + dictionary with shielding)
        if level == "none" and not was_auto_resolved:
            text = work_text
            if dictionary:
                text = _apply_dictionary_fast(text, dictionary, active_scope=active_scope)
            try:
                from app.intelligence.post_processing import normalize_time_expressions
                text = normalize_time_expressions(text)
            except Exception:
                pass
            for tok, orig_snip in _snip_shields.items():
                text = text.replace(tok, orig_snip)
            return text

        if level == "none" and was_auto_resolved:
            # Smart Auto Dev/Code mode: bypass Steps 1-4 prose rewriting, keep URL shielding & IDE @filename tagging
            t0 = t1 = t2 = t3 = t4 = time.perf_counter()
            text = work_text
        else:
            # Step 1: Normalize Model Output
            t0 = time.perf_counter()
            text = ModelOutputNormalizer.normalize_text(work_text)
            t1 = time.perf_counter()

            # Step 2: Universal Duplicate Elimination
            text = UniversalDuplicateEliminator.eliminate_duplicates(text)
            t2 = time.perf_counter()

            # Step 3: Contextual Self-Correction & Sentence Replacement
            text = ContextualSelfCorrectionEngine.resolve(text)
            t3 = time.perf_counter()

            # Step 4: Grammar and Punctuation Processing
            text = GrammarAndPunctuationProcessor.process(text, mode=mode, language=language)
            if (
                level == "medium"
                and not is_dev
                and mode in ("clean_dictation", "quick_grammar")
                and bool(language)
                and str(language).lower() in ("en", "eng", "english")
            ):
                try:
                    from app.intelligence.ai_polish_brain import AIPolishBrain
                    text = AIPolishBrain.intelligent_structure_formatting(text)
                    text = AIPolishBrain.smart_bullet_formatter(text)
                except Exception:
                    pass
            t4 = time.perf_counter()

        t5 = time.perf_counter()

        # Shield URLs before dictionary & vocabulary replacements so URLs are never mutated
        _url_shields: Dict[str, str] = {}
        if "http://" in text or "https://" in text:
            def _shield_url(m: re.Match) -> str:
                tok = f"__URL_SHIELD_{len(_url_shields)}__"
                _url_shields[tok] = m.group(0)
                return tok
            text = _URL_SHIELD_RE.sub(_shield_url, text)

        # Step 6: Custom Phonetic Dictionary Replacement (app-scoped + protecting user technical terminology)
        if dictionary:
            text = _apply_dictionary_fast(text, dictionary, active_scope=active_scope)
        t6 = time.perf_counter()

        # Step 7: Vocabulary Engine Multi-Pass Enhancement
        try:
            from app.vocabulary.vocab_engine import VocabEngine
            v_eng = vocab_engine or VocabEngine.get_instance()
            if hasattr(v_eng, "normalize"):
                try:
                    text = v_eng.normalize(text, app_scope=active_scope)
                except TypeError:
                    text = v_eng.normalize(text)
            elif hasattr(v_eng, "apply_replacements"):
                text = v_eng.apply_replacements(text)
            dict_extra_terms = [
                str(d.get("replacement", "") or "").strip()
                for d in (dictionary or [])
                if isinstance(d, dict) and not d.get("auto_learned") and d.get("replacement")
            ]
            text = phonetic_repair_uncertain_terms(
                text,
                vocab_engine=v_eng,
                app_scope=active_scope,
                extra_terms=dict_extra_terms,
            )
        except Exception as ve_err:
            logger.debug(f"VocabEngine pipeline integration note: {ve_err}")

        # Also normalize custom_vocabulary terms from config
        if hasattr(self, 'config') and self.config:
            custom_vocab = self.config.get("custom_vocabulary")
            if custom_vocab and isinstance(custom_vocab, list):
                text = _apply_custom_vocab_fast(text, custom_vocab)
        t7 = time.perf_counter()

        # Step 7b: IDE File & Symbol Tagging (@filename)
        if is_dev:
            # Convert file mentions like "tag index.ts", "look at app.py" or file extensions to @filename
            text = _IDE_TAG_RE.sub(
                lambda m: f"{m.group(1) or ''}@{m.group(2)}" if not m.group(0).startswith("@") else m.group(0),
                text,
            )

        try:
            from app.intelligence.post_processing import normalize_time_expressions
            text = normalize_time_expressions(text)
        except Exception:
            pass

        for tok, orig_url in _url_shields.items():
            text = text.replace(tok, orig_url)

        # Step 8: Terminal Punctuation Enforcement & App-Aware Writing Styles
        is_messaging = False
        if app_category and app_category.lower() in ("personal", "messaging", "chat"):
            is_messaging = True
        elif app_name and any(msg in app_name.lower() for msg in ("whatsapp", "slack", "discord", "teams", "telegram", "messages", "signal")):
            is_messaging = True

        w_style = auto_style_override or (str(self.config.get("writing_style", "auto")).lower().strip() if (self.config and hasattr(self.config, "get")) else "auto")

        t_strip = text.strip()
        _only_snips = bool(t_strip and re.fullmatch(r'(?:(?:__PIPELINE_SNIP_\d+__|__SNIPPET_PLACEHOLDER_\d+__)\s*)+', t_strip))
        _ends_with_snip = bool(t_strip and re.search(r'(?:__PIPELINE_SNIP_\d+__|__SNIPPET_PLACEHOLDER_\d+__)$', t_strip))

        is_en_lang = bool(language) and str(language).strip().lower() in ("en", "eng", "english")
        if not _only_snips and mode in ("clean_dictation", "quick_grammar") and level != "none":
            if is_en_lang and not is_dev and level != "none":
                text = apply_clause_boundary_punctuation(text)
            t_strip = text.strip()
            # Extract final sentence to accurately punctuate multi-sentence dictations
            last_sent = re.split(r'(?<=[.!?])\s+|\n+', t_strip)[-1].strip() if t_strip else ""
            ends_with_question = is_interrogative_sentence(last_sent) if is_en_lang else t_strip.endswith(("?", "¿"))
            is_casual_style = (
                w_style in ("very_casual", "casual")
                or (is_messaging and w_style not in ("formal", "excited"))
            )
            if _ends_with_snip:
                # Never append or strip terminal punctuation on trailing Quick Text snippets
                pass
            elif is_dev:
                # In IDE/terminal dev apps, keep commands unpunctuated unless the speaker asked a natural question
                if ends_with_question and is_en_lang and not re.search(r'[)\]}\/;=]$', t_strip):
                    if t_strip.endswith(".") and not t_strip.endswith(".."):
                        text = t_strip[:-1].rstrip() + "?"
                    elif not t_strip.endswith(("!", "?", ":", ";", ",", "।", "。", "？")):
                        text = t_strip + "?"
            elif w_style == "excited" and t_strip:
                if t_strip.endswith("!"):
                    text = t_strip
                elif ends_with_question:
                    text = t_strip[:-1].rstrip() + "?" if t_strip.endswith(".") else (t_strip if t_strip.endswith("?") else t_strip + "?")
                elif t_strip.endswith((".", "।")):
                    text = t_strip[:-1].rstrip() + "!"
                elif not t_strip.endswith(("?", ":", ";", ",", "。", "！", "？")):
                    text = t_strip + "!"
            elif is_casual_style and not t_strip.endswith(("!", "?", "！", "？")):
                # In casual / very_casual flow (including messaging apps), omit stiff trailing period
                # while keeping '?' when the final sentence is a real question.
                if ends_with_question and not t_strip.endswith((".", "!", "?", ":", ";", ",", "।", "。")):
                    text = t_strip + "?"
                elif t_strip.endswith("."):
                    sentence_count = len([s for s in re.split(r'[.!?]+', t_strip) if s.strip()])
                    if ends_with_question:
                        text = t_strip[:-1].rstrip() + "?"
                    elif w_style == "very_casual" or (w_style == "casual" and sentence_count <= 10) or sentence_count <= 1 or is_messaging:
                        text = t_strip[:-1].rstrip()
            elif is_en_lang and t_strip and ends_with_question and t_strip.endswith(".") and not t_strip.endswith("..") and not re.search(r'(?:https?://\S+|\.[a-z]{1,4})$', t_strip, re.I):
                text = t_strip[:-1].rstrip() + "?"
            elif is_en_lang and t_strip and not t_strip.startswith("•") and "\n" not in t_strip and not t_strip.endswith((".", "!", "?", ":", ";", ",")) and "@" not in t_strip and not t_strip.startswith("http"):
                if ends_with_question:
                    text = t_strip + "?"
                else:
                    text = t_strip + "."

        for tok, orig_snip in _snip_shields.items():
            text = text.replace(tok, orig_snip)

        if timing_out is not None:
            t_end = time.perf_counter()
            timing_out.update({
                "normalize_ms": round((t1 - t0) * 1000.0, 2),
                "dedup_ms": round((t2 - t1) * 1000.0, 2),
                "self_correction_ms": round((t3 - t2) * 1000.0, 2),
                "grammar_punctuation_ms": round((t4 - t3) * 1000.0, 2),
                "quick_text_ms": round((t_qt1 - t_qt0) * 1000.0, 2),
                "dictionary_ms": round((t6 - t5) * 1000.0, 2),
                "vocabulary_ms": round((t7 - t6) * 1000.0, 2),
                "final_formatting_ms": round((t_end - t7) * 1000.0, 2),
                "pipeline_total_ms": round((t_end - t_pipeline_start) * 1000.0, 2),
            })

        return text.strip()


# Pre-warm compiled regexes at import time for <20ms post-ASR execution
ContextualSelfCorrectionEngine._get_pats()


_PHONETIC_SAFE_STOPWORDS: Set[str] = {
    "about", "above", "after", "again", "already", "also", "always", "another", "anything",
    "audio", "because", "before", "being", "below", "between", "build", "calls", "case",
    "check", "class", "clean", "clear", "codes", "comes", "could", "doing", "drops",
    "during", "error", "every", "exact", "falls", "feels", "field", "files", "fills",
    "finds", "first", "forms", "found", "gives", "going", "great", "hands", "having",
    "heads", "hears", "helps", "holds", "homes", "house", "items", "keeps", "kinds",
    "knows", "large", "level", "lines", "lists", "lives", "local", "looks", "makes",
    "means", "might", "model", "modes", "moves", "names", "needs", "never", "notes",
    "order", "other", "pages", "parts", "people", "picks", "place", "plans", "plays",
    "point", "pulls", "quick", "reads", "right", "rooms", "rules", "saves", "scale",
    "seems", "sends", "short", "should", "shows", "since", "small", "sorts", "sound",
    "speak", "spoke", "stage", "start", "state", "stays", "steps", "still", "stops",
    "study", "system", "table", "takes", "talks", "teams", "terms", "tests", "texts",
    "their", "there", "these", "thing", "think", "those", "three", "times", "today",
    "turns", "types", "under", "until", "users", "using", "value", "views", "voice",
    "waits", "walks", "wants", "water", "where", "which", "while", "words", "works",
    "world", "would", "write", "wrong", "wrote", "yesterday",
}


def get_phonetic_suggestions(
    spans: List[str],
    vocab_engine: Any = None,
    app_scope: str = "global",
    max_per_span: int = 4,
) -> Dict[str, List[str]]:
    """Returns candidate VocabEngine canonical terms matching each uncertain span's phonetic skeleton."""
    suggestions: Dict[str, List[str]] = {}
    if not spans:
        return suggestions
    try:
        from app.vocabulary.vocab_engine import VocabEngine, phonetic_key
        v_eng = vocab_engine or VocabEngine.get_instance()
        entries = getattr(v_eng, "entries", []) or []
    except Exception:
        return suggestions

    scope_low = (app_scope or "global").strip().lower()
    pk_map: Dict[str, List[str]] = {}
    for entry in entries:
        if not getattr(entry, "enabled", True):
            continue
        ct = (getattr(entry, "canonical_term", "") or "").strip()
        if len(ct) < 3 or " " in ct:
            continue
        e_scope = str(getattr(entry, "app_scope", "global") or "global").strip().lower()
        if e_scope not in ("global", "", scope_low):
            continue
        keys = set(getattr(entry, "phonetic_keys", []) or [])
        pk = phonetic_key(ct)
        if pk:
            keys.add(pk)
        for k in keys:
            pk_map.setdefault(k, [])
            if ct not in pk_map[k]:
                pk_map[k].append(ct)

    for sp in spans:
        clean_sp = re.sub(r'^[^\w]+|[^\w]+$', '', str(sp or "").strip())
        if len(clean_sp) < 3:
            continue
        sp_pk = phonetic_key(clean_sp)
        cands = [c for c in pk_map.get(sp_pk, []) if c.lower() != clean_sp.lower()]
        if cands:
            suggestions[sp] = cands[:max_per_span]
    return suggestions


_COMMON_CAPITALIZED_EN_STOPWORDS: Set[str] = {
    "about", "above", "actually", "after", "again", "against", "almost", "already", "also",
    "although", "always", "another", "anything", "application", "april", "august", "because",
    "before", "below", "between", "could", "december", "during", "english", "every", "february",
    "first", "friday", "google", "hello", "however", "january", "july", "june", "march",
    "maybe", "monday", "morning", "never", "november", "october", "other", "please",
    "procedure", "procedures", "python", "question", "really", "respect", "right", "saturday",
    "september", "should", "since", "something", "sorry", "sunday", "thank", "thanks",
    "their", "there", "these", "thing", "think", "those", "though", "three", "thursday",
    "today", "tomorrow", "tuesday", "under", "until", "wednesday", "where", "whether",
    "which", "while", "windows", "without", "would", "yesterday",
}


def phonetic_repair_uncertain_terms(
    text: str,
    vocab_engine: Any = None,
    app_scope: str = "global",
    target_terms: Optional[List[str]] = None,
    extra_terms: Optional[List[str]] = None,
) -> str:
    """
    Deterministic phonetic_key repair pass:
    Replaces unambiguous single-token ASR homophones/misspellings with their unique
    in-scope VocabEngine/dictionary canonical_term when phonetic skeletons or
    proper-noun phonetic variants match unambiguously.
    """
    if not text or not text.strip():
        return text
    try:
        from app.vocabulary.vocab_engine import VocabEngine, phonetic_key
        v_eng = vocab_engine or VocabEngine.get_instance()
        entries = getattr(v_eng, "entries", []) or []
    except Exception:
        entries = []
        phonetic_key = None

    if (not entries and not extra_terms) or phonetic_key is None:
        return text

    scope_low = (app_scope or "global").strip().lower()
    canonical_lows: Set[str] = set()
    pk_to_terms: Dict[str, List[str]] = {}
    proper_terms: List[str] = []
    seen_proper: Set[str] = set()

    def _index_candidate(cand_term: str, multi_word_split: bool = False) -> None:
        ct = (cand_term or "").strip()
        if len(ct) < 4:
            return
        if " " in ct:
            if multi_word_split and len(ct.split()) <= 3:
                for sub_tok in ct.split():
                    if len(sub_tok) >= 5 and sub_tok[0].isupper() and sub_tok.lower() not in _PHONETIC_SAFE_STOPWORDS and sub_tok.lower() not in _COMMON_CAPITALIZED_EN_STOPWORDS:
                        _index_candidate(sub_tok, multi_word_split=False)
            return
        canonical_lows.add(ct.lower())
        pk = phonetic_key(ct)
        if pk and len(pk) >= 3:
            pk_to_terms.setdefault(pk, [])
            if ct not in pk_to_terms[pk]:
                pk_to_terms[pk].append(ct)
        if ct[0].isupper() and len(ct) >= 5 and ct.lower() not in _PHONETIC_SAFE_STOPWORDS and ct.lower() not in _COMMON_CAPITALIZED_EN_STOPWORDS:
            if ct.lower() not in seen_proper:
                seen_proper.add(ct.lower())
                proper_terms.append(ct)

    for entry in entries:
        if not getattr(entry, "enabled", True):
            continue
        ct = (getattr(entry, "canonical_term", "") or "").strip()
        e_scope = str(getattr(entry, "app_scope", "global") or "global").strip().lower()
        if e_scope not in ("global", "", scope_low):
            continue
        is_personal = str(getattr(entry, "category", "") or "").strip().lower() == "personal"
        _index_candidate(ct, multi_word_split=is_personal)

    for ex in (extra_terms or []):
        _index_candidate(ex, multi_word_split=True)

    # Keep only unique phonetic keys (1-to-1 unambiguous repair)
    unique_pk: Dict[str, str] = {
        pk: terms[0]
        for pk, terms in pk_to_terms.items()
        if len(terms) == 1
    }
    if not unique_pk and not proper_terms:
        return text

    target_set = {
        re.sub(r'^[^\w]+|[^\w]+$', '', t).lower()
        for t in (target_terms or [])
        if t and t.strip()
    }

    import difflib

    def _replace_tok(match: re.Match) -> str:
        tok = match.group(0)
        low = tok.lower()
        if low in canonical_lows or low in _PHONETIC_SAFE_STOPWORDS or low in _COMMON_CAPITALIZED_EN_STOPWORDS:
            return tok
        if target_set and low not in target_set:
            return tok
        pk = phonetic_key(tok)
        cand = unique_pk.get(pk)
        if cand:
            cand_low = cand.lower()
            same_initial = (low[0] == cand_low[0]) or ({low[0], cand_low[0]} in ({"c", "k"}, {"f", "p"}))
            if same_initial and abs(len(cand_low) - len(low)) <= 2:
                min_ratio = 0.62 if target_set else 0.70
                if difflib.SequenceMatcher(None, low, cand_low).ratio() >= min_ratio:
                    return cand

        # Capitalized proper-noun (or explicit name-introducer) rescue for ASR initial-cluster substitution
        pre_ctx = text[:match.start()]
        is_name_slot = bool(re.search(r'(?:\b(?:i[\'’]?m|i\s+am|name\s+is|this\s+is)\s+)$', pre_ctx, re.IGNORECASE))
        if (tok[0].isupper() or is_name_slot) and len(tok) >= 5 and proper_terms:
            tok_norm = low.replace("v", "w").replace("sh", "s")
            best_c = None
            best_score = 0.0
            tie_count = 0
            for pt in proper_terms:
                pt_low = pt.lower()
                if abs(len(pt_low) - len(low)) > 2:
                    continue
                pt_norm = pt_low.replace("v", "w").replace("sh", "s")
                sc = difflib.SequenceMatcher(None, tok_norm, pt_norm).ratio()
                if sc >= 0.74:
                    if sc > best_score + 0.01:
                        best_score = sc
                        best_c = pt
                        tie_count = 1
                    elif abs(sc - best_score) <= 0.01:
                        tie_count += 1
            if best_c and tie_count == 1:
                return best_c
        return tok

    return re.sub(r'\b[A-Za-z][A-Za-z0-9]{3,}\b', _replace_tok, text)
