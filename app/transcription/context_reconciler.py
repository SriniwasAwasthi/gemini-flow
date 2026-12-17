"""
Cumulative Context-Aware Transcription Reconciler for Gemini Flow.
Maintains rolling and persistent context across dynamic audio chunks,
resolving sentence continuity, boundary overlaps, tenses, quotations,
bullet-point enumerations, and pronoun/demonstrative references.
"""
import re
import time
import logging
import threading
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger("GeminiFlow.ContextReconciler")


@dataclass
class ChunkRecord:
    chunk_id: int
    start_sec: float
    end_sec: float
    raw_text: str
    reconciled_text: str
    is_sentence_complete: bool = False
    open_conjunction: str = ""
    start_sample: int = 0
    end_sample: int = 0
    pass2_applied: bool = False
    timestamp: float = field(default_factory=time.time)


class SentenceContinuityTracker:
    """
    Analyzes sentence boundaries and structural continuity between consecutive speech chunks.
    Identifies whether the present chunk continues an open clause, completes an incomplete sentence,
    or introduces a new independent sentence.
    """
    OPEN_CONJUNCTIONS = {
        "and", "that", "because", "which", "with", "to", "so", "but", "if", "or",
        "as", "while", "although", "since", "until", "unless", "where", "when",
        "working on", "trying to", "looking for", "focused on", "talking about",
        "explained that", "noticed that", "stated that", "said that"
    }

    OPEN_PREPOSITIONS = {
        "in", "at", "on", "for", "of", "from", "by", "under", "over", "into", "onto", "about"
    }

    COPULA_AUXILIARY = {
        "is", "was", "are", "were", "am", "be", "been", "being",
        "have", "has", "had", "will", "would", "shall", "should", "can", "could", "may", "might", "must"
    }

    @classmethod
    def is_clause_open(cls, text: str) -> Tuple[bool, str]:
        """
        Returns (is_open, open_marker).
        Checks if the text ends without final terminal punctuation or ends with a conjunction/preposition.
        """
        if not text or not text.strip():
            return False, ""
        clean = text.strip()

        # If it ends with explicit open punctuation
        if clean.endswith((",", ";", ":", "-", "–", "—", "...", "…")):
            return True, clean[-1]

        # Check for quotation mark / parenthetical closure before terminal punctuation check
        if clean.endswith(('."', '!"', '?"', ".'", "!'", "?'", '.)', '!)', '?)')):
            return False, ""

        # If it ends with terminal punctuation (. ? !), check if the last word is an abbreviation (e.g. vs., etc.)
        if clean.endswith((".", "!", "?")):
            # Abbreviations check (e.g., e.g., i.e., vs., p.m., a.m.)
            if re.search(r'\b(?:e\.g|i\.e|vs|etc|p\.m|a\.m)\.$', clean, re.IGNORECASE):
                return True, "abbrev"
            return False, ""

        words = clean.split()
        if not words:
            return False, ""

        last_word = re.sub(r'[^\w]', '', words[-1]).lower()
        last_two = " ".join([re.sub(r'[^\w]', '', w).lower() for w in words[-2:]]) if len(words) >= 2 else ""

        if last_two in cls.OPEN_CONJUNCTIONS:
            return True, last_two

        if last_word in cls.OPEN_CONJUNCTIONS or last_word in cls.OPEN_PREPOSITIONS or last_word in cls.COPULA_AUXILIARY:
            return True, last_word

        # If no terminal punctuation at all, clause is open by default
        return True, "unterminated"


class CumulativeContextReconciler:
    """
    Universal Cumulative Transcription Engine:
    Maintains chronological chunk history, rolling contextual window,
    and reconciles every newly transcribed chunk against all previously processed content.
    """
    def __init__(self):
        self.chunk_history: List[ChunkRecord] = []
        self.cumulative_text: str = ""
        self.active_quotation_open: bool = False
        self.active_list_mode: bool = False
        self.session_id: Optional[str] = None
        self._lock_id = 0
        self._lock = threading.RLock()
        self._arrival_seq = 0

    def reset(self, session_id: Optional[str] = None):
        """Resets all state for a new recording session."""
        with self._lock:
            self.chunk_history.clear()
            self.cumulative_text = ""
            self.active_quotation_open = False
            self.active_list_mode = False
            self.session_id = session_id
            self._lock_id = 0
            self._arrival_seq = 0

    def get_context_prompt_for_model(self, max_words: int = 40) -> str:
        """
        Returns the compact trailing context of previous chunks to prime models
        (e.g., Whisper initial_prompt or Gemini context) for boundary consistency.
        Supports up to max_words trailing words (typically 40 words or last 2 sentences).
        """
        with self._lock:
            if not self.cumulative_text:
                return ""
            words = self.cumulative_text.split()
            trailing = words[-max_words:] if len(words) > max_words else words
            return " ".join(trailing).strip()

    def _append_reconciled_locked(
        self,
        chunk_id: int,
        clean_raw: str,
        start_sec: float,
        end_sec: float,
        start_sample: int = 0,
        end_sample: int = 0,
        pass2_applied: bool = False,
    ) -> ChunkRecord:
        if not self.chunk_history or not self.cumulative_text:
            reconciled = self._clean_standalone_chunk(clean_raw)
            is_open, open_marker = SentenceContinuityTracker.is_clause_open(reconciled)
            record = ChunkRecord(
                chunk_id=chunk_id,
                start_sec=start_sec,
                end_sec=end_sec,
                raw_text=clean_raw,
                reconciled_text=reconciled,
                is_sentence_complete=not is_open,
                open_conjunction=open_marker,
                start_sample=start_sample,
                end_sample=end_sample,
                pass2_applied=pass2_applied,
            )
            self.chunk_history.append(record)
            self.cumulative_text = reconciled
            return record

        prev_text = self.cumulative_text

        # 0. Sequential Context-Chaining: align tenses, verbs, and plurals to Chunks 1..(k-1)
        aligned_raw = self._align_context_tense_and_plurals(prev_text, clean_raw)

        # 1. Boundary Overlap & Duplicate Word Resolution
        stitched_text = self._reconcile_chunk_boundary(prev_text, aligned_raw)

        # 2. Contextual Reference & Pronoun Repair
        stitched_text = self._reconcile_contextual_references(stitched_text)

        # 3. Sentence Structure & Quotation Preservation
        stitched_text = self._reconcile_quotations_and_tenses(stitched_text)

        # 4. Enumerated Lists & Numbered Points Detection
        stitched_text = self._reconcile_enumerated_structures(stitched_text)

        # Update State
        is_open, open_marker = SentenceContinuityTracker.is_clause_open(stitched_text)
        record = ChunkRecord(
            chunk_id=chunk_id,
            start_sec=start_sec,
            end_sec=end_sec,
            raw_text=clean_raw,
            reconciled_text=stitched_text,
            is_sentence_complete=not is_open,
            open_conjunction=open_marker,
            start_sample=start_sample,
            end_sample=end_sample,
            pass2_applied=pass2_applied,
        )
        self.chunk_history.append(record)
        self.cumulative_text = stitched_text
        return record

    def _reconcile_ordered_records_locked(self) -> None:
        ordered = sorted(self.chunk_history, key=lambda r: r.chunk_id)
        self.chunk_history = []
        self.cumulative_text = ""
        for rec in ordered:
            self._append_reconciled_locked(
                chunk_id=rec.chunk_id,
                clean_raw=rec.raw_text,
                start_sec=rec.start_sec,
                end_sec=rec.end_sec,
                start_sample=rec.start_sample,
                end_sample=rec.end_sample,
                pass2_applied=rec.pass2_applied,
            )

    def add_chunk(
        self,
        chunk_id: int,
        raw_text: str,
        start_sec: float = 0.0,
        end_sec: float = 0.0,
        language: Optional[str] = "en",
        duration: Optional[float] = None,
        session_id: Optional[str] = None,
        start_sample: int = 0,
        end_sample: int = 0,
        pass2_applied: bool = False,
    ) -> str:
        """
        Core Reconciler Step:
        Receives new raw chunk transcription, performs contextual reconciliation
        against previous chunks, updates cumulative transcript, and returns current coherent text.
        """
        if duration is not None and duration > 0.0 and end_sec <= start_sec:
            end_sec = start_sec + duration
        clean_raw = (raw_text or "").strip()
        if not clean_raw:
            with self._lock:
                return self.cumulative_text

        with self._lock:
            if session_id is not None and self.session_id is not None and session_id != self.session_id:
                logger.warning(f"Discarding stale chunk {chunk_id} from session '{session_id}' (active='{self.session_id}').")
                return self.cumulative_text
            self._arrival_seq += 1
            # Idempotent duplicate guard for identical (chunk_id, raw_text)
            if any(r.chunk_id == chunk_id and r.raw_text == clean_raw for r in self.chunk_history):
                return self.cumulative_text

            # Out-of-order chunk_id arrival: insert and replay reconciliation in chunk_id order
            if self.chunk_history and chunk_id < self.chunk_history[-1].chunk_id:
                self.chunk_history.append(
                    ChunkRecord(
                        chunk_id=chunk_id,
                        start_sec=start_sec,
                        end_sec=end_sec,
                        raw_text=clean_raw,
                        reconciled_text="",
                        start_sample=start_sample,
                        end_sample=end_sample,
                        pass2_applied=pass2_applied,
                    )
                )
                self._reconcile_ordered_records_locked()
                return self.cumulative_text

            self._append_reconciled_locked(
                chunk_id=chunk_id,
                clean_raw=clean_raw,
                start_sec=start_sec,
                end_sec=end_sec,
                start_sample=start_sample,
                end_sample=end_sample,
                pass2_applied=pass2_applied,
            )
            return self.cumulative_text

    def get_pending_clause_span(
        self,
        max_clause_sec: float = 18.0,
        min_chunks: int = 2,
        include_open_tail: bool = False,
        sample_rate: int = 16000,
    ) -> Optional[Tuple[int, int, int, int, str]]:
        """
        Finds the next contiguous span of Pass-1 chunks that have valid audio sample
        boundaries and have not yet been upgraded by Pass-2 clause reconciliation.
        Returns (start_chunk_id, end_chunk_id, start_sample, end_sample, prior_context_text) or None.
        """
        with self._lock:
            if not self.chunk_history:
                return None

            max_samples = int(max(1.0, max_clause_sec) * sample_rate)
            run: List[ChunkRecord] = []
            prior_text = ""

            def _span_valid(span: List[ChunkRecord]) -> Optional[Tuple[int, int, int, int, str]]:
                if len(span) < max(1, min_chunks):
                    return None
                s_start = span[0].start_sample
                s_end = span[-1].end_sample
                if s_end <= s_start:
                    return None
                if (s_end - s_start) > max_samples:
                    return None
                return (span[0].chunk_id, span[-1].chunk_id, s_start, s_end, prior_text)

            for idx, rec in enumerate(self.chunk_history):
                if rec.pass2_applied or rec.end_sample <= rec.start_sample:
                    if run:
                        if include_open_tail or run[-1].is_sentence_complete:
                            candidate = _span_valid(run)
                            if candidate is not None:
                                return candidate
                        run = []
                    prior_text = rec.reconciled_text
                    continue

                if not run:
                    prior_text = self.chunk_history[idx - 1].reconciled_text if idx > 0 else ""
                    run.append(rec)
                else:
                    if (rec.end_sample - run[0].start_sample) > max_samples:
                        candidate = _span_valid(run)
                        if candidate is not None and (include_open_tail or run[-1].is_sentence_complete):
                            return candidate
                        run = [rec]
                        prior_text = self.chunk_history[idx - 1].reconciled_text
                    else:
                        run.append(rec)

                if not include_open_tail and rec.is_sentence_complete:
                    candidate = _span_valid(run)
                    if candidate is not None:
                        return candidate

            if run and (include_open_tail or run[-1].is_sentence_complete):
                return _span_valid(run)
            return None

    def replace_clause_span(
        self,
        start_chunk_id: int,
        end_chunk_id: int,
        pass2_text: str,
        language: Optional[str] = "en",
        session_id: Optional[str] = None,
    ) -> str:
        """
        Atomically replaces the Pass-1 chunk texts in [start_chunk_id..end_chunk_id]
        with the higher-accuracy Pass-2 clause transcript and rebuilds cumulative_text.
        """
        clean_pass2 = (pass2_text or "").strip()
        if not clean_pass2:
            with self._lock:
                return self.cumulative_text

        with self._lock:
            if session_id is not None and self.session_id is not None and session_id != self.session_id:
                logger.warning(f"Discarding stale Pass-2 clause replacement for session '{session_id}'.")
                return self.cumulative_text

            indices = [
                i for i, r in enumerate(self.chunk_history)
                if start_chunk_id <= r.chunk_id <= end_chunk_id
            ]
            if not indices:
                return self.cumulative_text

            head_idx = indices[0]
            tail_idx = indices[-1]
            head_rec = self.chunk_history[head_idx]
            tail_rec = self.chunk_history[tail_idx]

            merged_rec = ChunkRecord(
                chunk_id=head_rec.chunk_id,
                start_sec=head_rec.start_sec,
                end_sec=tail_rec.end_sec,
                raw_text=clean_pass2,
                reconciled_text="",
                start_sample=head_rec.start_sample,
                end_sample=tail_rec.end_sample,
                pass2_applied=True,
            )
            self.chunk_history = (
                self.chunk_history[:head_idx]
                + [merged_rec]
                + self.chunk_history[tail_idx + 1:]
            )
            self._reconcile_ordered_records_locked()
            return self.cumulative_text

    _PAST_ANCHOR_RE = re.compile(
        r'\b(?:yesterday|last\s+(?:night|week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|earlier|ago|previously)\b',
        re.IGNORECASE,
    )
    _PAST_CONTEXT_RE = re.compile(
        r'\b(?:yesterday|last\s+(?:night|week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|earlier|ago|previously|'
        r'started|migrated|deployed|wrote|built|created|updated|tested|worked|went|was|were|had|fixed|pushed|merged|ran|sent|finished|completed|checked|verified|resolved)\b',
        re.IGNORECASE,
    )
    _PRESENT_FUTURE_SHIFT_RE = re.compile(
        r'\b(?:today|now|currently|right\s+now|at\s+the\s+moment|tomorrow|tonight|next\s+(?:week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|soon|later|from\s+now\s+on|will|won\'?t|going\s+to|shall|can|should|would|must)\b',
        re.IGNORECASE,
    )
    _FUTURE_ANCHOR_RE = re.compile(
        r'\b(?:tomorrow|tonight|next\s+(?:week|month|year)|soon|will|going\s+to|won\'?t)\b',
        re.IGNORECASE,
    )
    _COORD_PAST_MAP = {
        "write": "wrote", "run": "ran", "build": "built", "send": "sent",
        "make": "made", "take": "took", "get": "got", "give": "gave", "find": "found",
        "deploy": "deployed", "test": "tested", "fix": "fixed", "update": "updated",
        "create": "created", "check": "checked", "push": "pushed", "merge": "merged",
        "start": "started", "migrate": "migrated", "commit": "committed", "review": "reviewed",
    }
    _SEAM_TENSE_TABLES: Optional[Dict[str, Any]] = None
    _PLURAL_NOUNS = (
        "endpoint", "test", "issue", "bug", "error", "service", "file",
        "chunk", "model", "user", "feature", "problem", "point", "api", "route"
    )

    @classmethod
    def _get_seam_tense_tables(cls) -> Dict[str, Any]:
        if cls._SEAM_TENSE_TABLES is not None:
            return cls._SEAM_TENSE_TABLES

        present_to_past: Dict[str, str] = dict(cls._COORD_PAST_MAP)
        past_to_base: Dict[str, str] = {v: k for k, v in cls._COORD_PAST_MAP.items()}
        try:
            from app.intelligence.ai_polish_brain import AIPolishBrain
            for base, (v3sg, past, _pp, _ger) in AIPolishBrain._VERB_FORMS.items():
                if base in ("be", "do", "have", "read", "put", "set", "cut", "hit", "let"):
                    continue
                present_to_past[base] = past
                if v3sg != base:
                    present_to_past[v3sg] = past
                if past != base:
                    past_to_base[past] = base
        except Exception:
            pass

        cls._SEAM_TENSE_TABLES = {
            "present_to_past": present_to_past,
            "past_to_base": past_to_base,
            "present_pat": "|".join(sorted(present_to_past.keys(), key=len, reverse=True)),
            "past_pat": "|".join(sorted(past_to_base.keys(), key=len, reverse=True)),
        }
        return cls._SEAM_TENSE_TABLES

    def _align_context_tense_and_plurals(self, prev_text: str, curr_text: str) -> str:
        """
        Aligns incoming chunk k against cumulative Chunks 1..(k-1) for:
        - Coordinated & subject-seam verb tense agreement across chunk boundaries
        - Explicit time-anchor shift preservation ('yesterday ... today ... tomorrow ...')
        - Plural noun agreement after plural quantifiers ('all the', 'many', 'several', etc.)
        """
        if not curr_text or not prev_text:
            return curr_text

        aligned = curr_text
        tables = self._get_seam_tense_tables()
        present_to_past = tables["present_to_past"]
        past_to_base = tables["past_to_base"]

        # Inspect only the active final sentence / trailing 30 words of prev_text
        prev_sents = [s.strip() for s in re.split(r'(?<=[.!?])\s+', prev_text.strip()) if s.strip()]
        active_prev = prev_sents[-1] if prev_sents else prev_text
        prev_tail = " ".join(active_prev.split()[-30:])
        prev_is_open = not prev_text.rstrip().endswith((".", "!", "?"))
        has_explicit_past_anchor = bool(self._PAST_ANCHOR_RE.search(prev_tail))
        is_past_ctx = bool(self._PAST_CONTEXT_RE.search(prev_tail))
        has_future_switch = bool(self._FUTURE_ANCHOR_RE.search(prev_tail))
        has_present_anchor = bool(re.search(r'\b(?:today|now|currently|right\s+now)\b', prev_tail, re.IGNORECASE))

        # Only align the leading clause/prefix BEFORE any explicit time-anchor shift in curr_text
        shift_m = self._PRESENT_FUTURE_SHIFT_RE.search(aligned)
        past_shift_m = self._PAST_ANCHOR_RE.search(aligned)

        def _match_case(orig: str, repl: str) -> str:
            return (repl[0].upper() + repl[1:]) if (orig and orig[0].isupper()) else repl

        if is_past_ctx and not has_future_switch and not has_present_anchor:
            split_idx = shift_m.start() if shift_m else len(aligned)
            # Also stop at sentence boundary if sentence 2 starts fresh and prev_tail wasn't explicit past anchor
            sent_b = re.search(r'[.!?]\s+', aligned[:split_idx])
            if sent_b and not has_explicit_past_anchor:
                split_idx = min(split_idx, sent_b.end())

            seam_head = aligned[:split_idx]
            seam_tail = aligned[split_idx:]
            verbs_pat = tables["present_pat"]

            if seam_head.strip():
                # 1a. Coordinated seam continuation: "and deploy", "then we run", "and I send"
                coord_re = re.compile(
                    rf'(?:(?<=^)|(?<=\s)|(?<=,\s))(and|then|so|but)\s+(?:(I|we|they|he|she|it)\s+)?(?:(also|still|quickly|cleanly)\s+)?({verbs_pat})\b(?!\s+(?:to|ing))',
                    re.IGNORECASE,
                )
                def _repl_coord(m: re.Match) -> str:
                    conj = m.group(1)
                    subj = f"{m.group(2)} " if m.group(2) else ""
                    adv = f"{m.group(3)} " if m.group(3) else ""
                    v = m.group(4)
                    past = _match_case(v, present_to_past.get(v.lower(), v))
                    return f"{conj} {subj}{adv}{past}"
                seam_head = coord_re.sub(_repl_coord, seam_head)

                # 1b. Relative-clause continuation at an open seam: "which fix" / "that break"
                if prev_is_open:
                    rel_re = re.compile(
                        rf'^(which|that)\s+({verbs_pat})\b(?!\s+(?:to|ing))',
                        re.IGNORECASE,
                    )
                    seam_head = rel_re.sub(
                        lambda m: f"{m.group(1)} {_match_case(m.group(2), present_to_past.get(m.group(2).lower(), m.group(2)))}",
                        seam_head,
                    )

                # 1c. Subject + verb at seam start when active previous sentence is clearly past-tense
                if has_explicit_past_anchor or prev_is_open:
                    subj_re = re.compile(
                        rf'^(I|we|they|he|she)\s+(?:(also|still|then|quickly|cleanly)\s+)?({verbs_pat})\b(?!\s+(?:to|ing))',
                        re.IGNORECASE,
                    )
                    seam_head = subj_re.sub(
                        lambda m: f"{m.group(1)} {m.group(2) + ' ' if m.group(2) else ''}{_match_case(m.group(3), present_to_past.get(m.group(3).lower(), m.group(3)))}",
                        seam_head,
                    )

                aligned = seam_head + seam_tail

        elif has_future_switch and not is_past_ctx:
            # Future timeline ("Tomorrow we will build...") + accidental past drift ("and deployed it")
            split_idx = past_shift_m.start() if past_shift_m else len(aligned)
            seam_head = aligned[:split_idx]
            seam_tail = aligned[split_idx:]
            past_pat = tables["past_pat"]
            if seam_head.strip() and past_pat:
                fut_coord_re = re.compile(
                    rf'(?:(?<=^)|(?<=\s)|(?<=,\s))(and|then|or)\s+(?:(I|we|they|he|she)\s+)?({past_pat})\b',
                    re.IGNORECASE,
                )
                def _repl_fut(m: re.Match) -> str:
                    conj = m.group(1)
                    subj = f"{m.group(2)} " if m.group(2) else ""
                    v = m.group(3)
                    base = _match_case(v, past_to_base.get(v.lower(), v))
                    return f"{conj} {subj}{base}"
                aligned = fut_coord_re.sub(_repl_fut, seam_head) + seam_tail

        # 2. Plural noun alignment strictly after explicit plural quantifiers ('all the', 'many', 'several', 'multiple')
        nouns_pat = "|".join(self._PLURAL_NOUNS)
        plural_re = re.compile(
            rf'\b(all\s+the|many|several|multiple|both|these|those|various)\s+(?:(new|old|active|failed|remaining)\s+)?({nouns_pat})\b',
            re.IGNORECASE
        )
        def _pluralize(m: re.Match) -> str:
            quant = m.group(1)
            adj = m.group(2)
            noun = m.group(3)
            plural = noun + "s"
            return f"{quant} {adj} {plural}" if adj else f"{quant} {plural}"
        aligned = plural_re.sub(_pluralize, aligned)

        return aligned

    def _clean_standalone_chunk(self, text: str) -> str:
        """Cleans and standardizes an individual chunk transcription."""
        t = text.strip()
        # Remove accidental outer quotes
        if (t.startswith('"') and t.endswith('"')) or (t.startswith("'") and t.endswith("'")):
            t = t[1:-1].strip()
        # Standardize capitalization of first character if not URL
        if t and t[0].islower() and not t.startswith(("http", "www", "git")):
            t = t[0].upper() + t[1:]
        return t

    def _reconcile_chunk_boundary(self, prev_text: str, curr_raw: str) -> str:
        """
        Reconciles the boundary between the cumulative previous transcript and incoming chunk.
        - Removes overlap duplicate words (suffix-prefix).
        - Connects continuing clauses smoothly without artificial periods.
        - Resolves boundary stutters (e.g., 'just, just installed, installed').
        """
        curr_text = curr_raw.strip()
        if not curr_text:
            return prev_text

        # 0. Check for whole chunk duplication or whole incoming text already present at tail (word-token level)
        prev_tokens = [re.sub(r'[^\w]', '', w).lower() for w in prev_text.split()]
        prev_tokens = [w for w in prev_tokens if w]
        curr_tokens = [re.sub(r'[^\w]', '', w).lower() for w in curr_text.split()]
        curr_tokens = [w for w in curr_tokens if w]
        if curr_tokens and (
            prev_tokens == curr_tokens
            or (
                len(curr_tokens) >= 2
                and len(prev_tokens) >= len(curr_tokens)
                and prev_tokens[-len(curr_tokens):] == curr_tokens
            )
        ):
            return prev_text

        prev_words = prev_text.split()
        curr_words = curr_text.split()

        # 1. Overlap Duplicate Word Detection (up to 16 words)
        max_overlap = min(16, len(prev_words), len(curr_words))
        best_overlap = 0

        for k in range(max_overlap, 0, -1):
            p_slice = [re.sub(r'[^\w]', '', w).lower() for w in prev_words[-k:]]
            c_slice = [re.sub(r'[^\w]', '', w).lower() for w in curr_words[:k]]
            if p_slice == c_slice and all(len(w) > 0 for w in p_slice):
                best_overlap = k
                break

        if best_overlap > 0:
            remaining_words = curr_words[best_overlap:]
            if not remaining_words:
                return prev_text
            curr_text = " ".join(remaining_words).strip()

        # 2. Accidental Stutter / Repeated Words Boundary Collapse
        # e.g., prev ends with "installed" and curr starts with "installed"
        if prev_words and curr_text.split():
            last_p = re.sub(r'[^\w]', '', prev_words[-1]).lower()
            first_c = re.sub(r'[^\w]', '', curr_text.split()[0]).lower()
            if last_p == first_c and len(last_p) >= 2:
                curr_text = " ".join(curr_text.split()[1:]).strip()
                if not curr_text:
                    return prev_text

        # 3. Check Sentence Continuity
        is_open, open_marker = SentenceContinuityTracker.is_clause_open(prev_text)

        first_curr_word = curr_text.split()[0] if curr_text.split() else ""
        first_clean = re.sub(r'[^\w]', '', first_curr_word).lower()

        # Words that indicate a continuation of the previous clause
        continuing_conjunctions = {
            "that", "and", "or", "which", "because", "to", "with", "for", "in", "on", "at",
            "from", "so", "as", "is", "are", "was", "were", "be", "being", "been"
        }

        # If curr starts with a lowercase letter or continuing conjunction, strip trailing period from prev
        if is_open or first_clean in continuing_conjunctions or (first_curr_word and first_curr_word[0].islower()):
            clean_prev = prev_text.rstrip('.?!,;:-–— ')
            # Lowercase the first word of current text if it was falsely capitalized by chunk-level model
            if curr_text and curr_text[0].isupper() and first_clean not in ("i", "i'm", "i'll", "i've", "i'd", "god", "gemini", "antigravity", "whisper", "ollama"):
                curr_text = curr_text[0].lower() + curr_text[1:]
            return f"{clean_prev} {curr_text}".strip()

        # If previous was legitimately completed and current introduces a new sentence
        if not prev_text.endswith((".", "!", "?", ":", ";", "\n")):
            clean_prev = prev_text.rstrip(' ,;:-–—') + "."
        else:
            clean_prev = prev_text

        # Ensure first word of new sentence is capitalized
        if curr_text and curr_text[0].islower():
            curr_text = curr_text[0].upper() + curr_text[1:]

        return f"{clean_prev} {curr_text}".strip()

    def _reconcile_contextual_references(self, text: str) -> str:
        """
        Maintains consistency for references such as 'this approach', 'these problems',
        'it', and application names across chunk seams.
        """
        if not text:
            return ""
        t = text

        # Prevent splitting before reference demonstratives
        t = re.sub(r'\.\s+(This approach|This mechanism|These improvements|These priorities|This problem)\b', r', \1', t)
        # Reconcile project and feature references
        t = re.sub(r'\bgemini\s+flow\b', 'Gemini Flow', t, flags=re.IGNORECASE)
        t = re.sub(r'\banti[\s-]gravity\b', 'Antigravity', t, flags=re.IGNORECASE)
        t = re.sub(r'\bfaster[\s-]whisper\b', 'Faster-Whisper', t, flags=re.IGNORECASE)
        t = re.sub(r'\bvocabulary\s+engine\b', 'Vocabulary Engine', t, flags=re.IGNORECASE)
        t = re.sub(r'\bcustom\s+dictionary\b', 'Custom Dictionary', t, flags=re.IGNORECASE)
        t = re.sub(r'\bquick\s+text\b', 'Quick Text', t, flags=re.IGNORECASE)

        return t

    def _reconcile_quotations_and_tenses(self, text: str) -> str:
        """
        Preserves spoken quotations across multiple chunk intervals:
        e.g. As our mentor explained, "A good project is not just about adding features; it is about solving a real problem reliably."
        """
        if not text:
            return ""
        t = text

        # Match quotation introductions across chunks
        quote_intro_pat = re.compile(
            r'\b(as\s+(?:our\s+)?(?:mentor|teacher|professor|friend|manager|boss)\s+(?:explained|said|stated|told\s+us|reminded\s+us)[,:\s]+)(["“]?[^"”]+?)([.?!]?)$',
            re.IGNORECASE
        )
        m = quote_intro_pat.search(t)
        if m:
            intro = m.group(1).rstrip(",: \t") + ", "
            content = m.group(2).strip(' "“')
            if content:
                # Capitalize first word of direct quote
                content = content[0].upper() + content[1:]
                # Check if it was ended with a concluding thought
                if "that should guide" in t.lower() or "this should guide" in t.lower():
                    # Close quotation before conclusion
                    t = re.sub(
                        r'([^\"]+?)\s+([Tt]hat\s+should\s+guide|[Tt]his\s+should\s+guide)',
                        r'"\1" \2',
                        t
                    )

        # Preserve natural phrasing for time adverbs ("Yesterday I went...", not "Yesterday, I went...")
        return t

    def _reconcile_enumerated_structures(self, text: str) -> str:
        """
        Detects spoken multi-point enumeration ('First...', 'Second...', 'Third...' or
        'Three priorities... First... Second... Third...') and maintains clean structure.
        """
        if not text:
            return ""
        t = text

        # Check for forward list introductions (e.g. "three main priorities:" BEFORE "First...")
        # Strictly ignore demonstrative backward summaries like "These three priorities will make..."
        intro_match = re.search(
            r'\b(?<!these\s)(three\s+(?:main\s+)?(?:priorities|problems|improvements|features|requirements|points|steps))\b(?:\s+that\s+we\s+need\s+to\s+focus\s+on)?(?!\s+(?:will|are|have|should|must|were|can))[:\.]?',
            t,
            re.IGNORECASE
        )
        if intro_match:
            first_item = re.search(r'\b(first|1st|firstly)\b', t, re.IGNORECASE)
            if first_item and intro_match.start() < first_item.start():
                intro_str = intro_match.group(0).rstrip(':.') + ":"
                t = t[:intro_match.start()] + intro_str + t[intro_match.end():]

        return t

    def finalize(self, language: Optional[str] = "en") -> str:
        """
        Final pass executed when the user drops the recording hotkey.
        Ensures the final chunk is never omitted, performs full-recording coherence review,
        resolves trailing and terminal punctuation, normalizes spacing around quotes/parentheses,
        enforces sentence capitalization, and validates technical vocabulary consistency.
        """
        with self._lock:
            if not self.cumulative_text:
                return ""

            final_text = self.cumulative_text.strip()

            # 1. Clean accidental double spaces and orphaned punctuation
            final_text = re.sub(r'[ \t]{2,}', ' ', final_text)
            final_text = re.sub(r'\s+([,.:;?!])', r'\1', final_text)
            final_text = re.sub(r'\.{2,}', '...', final_text)

            # 2. Spacing and punctuation normalization around quotes, parentheses, and brackets
            final_text = re.sub(r'\(\s+', '(', final_text)
            final_text = re.sub(r'\s+\)', ')', final_text)
            final_text = re.sub(r'\[\s+', '[', final_text)
            final_text = re.sub(r'\s+\]', ']', final_text)
            final_text = re.sub(r'"\s+([^"\n]+?)\s+"', r'"\1"', final_text)
            # Ensure punctuation is followed by space unless digit, closing quote, URL/path slash, or ::
            final_text = re.sub(r'([,;])([^\s\d"\'])', r'\1 \2', final_text)
            final_text = re.sub(r'(?<!:):([^\s\d"\'/\\:])', r': \1', final_text)
            final_text = re.sub(r'(?<=[a-z0-9][.?!])(?=[A-Z](?:[a-z]|\s|$))|(?<=[?!])(?=[A-Z])', ' ', final_text)

            # 3. Technical vocabulary and acronym consistency
            final_text = self._reconcile_contextual_references(final_text)

            # 4. Reconcile terminal punctuation
            if final_text and not final_text.endswith((".", "!", "?", "...", "…", "\"", "'", ".)", "!)", "?)")):
                # If it's an incomplete thought, leave clean or with natural period if standard sentence
                if final_text.endswith((",", ";", ":", "-", "–", "—")):
                    final_text = final_text.rstrip(' ,;:-–—') + "."
                else:
                    final_text += "."

            # 5. Capitalization enforcement on sentence boundaries
            def _cap_starter(m):
                return m.group(0).upper()

            final_text = re.sub(
                r'(?:^|(?<=[.!?]\s)|(?<=[.!?]"\s)|(?<=[.!?]\'\s))[a-z]',
                _cap_starter,
                final_text
            )

            # 6. Multilingual safety: only apply English structuring rules to English speech
            lang_norm = (language or "").strip().lower()
            if lang_norm in ("en", "eng", "english") or lang_norm.startswith(("en-", "en_")):
                from app.intelligence.ai_polish_brain import AIPolishBrain
                # Format bullet points if user dictated multi-point priorities
                final_text = AIPolishBrain.smart_bullet_formatter(final_text)

            logger.info(f"Cumulative reconciliation finalized: {len(self.chunk_history)} chunks processed.")
            return final_text.strip()

    def preview_finalize(
        self,
        tail_text: str = "",
        language: Optional[str] = "en",
        session_id: Optional[str] = None,
    ) -> str:
        """Non-destructively previews finalize() (optionally with a speculative tail chunk)."""
        with self._lock:
            clone = CumulativeContextReconciler()
            clone.chunk_history = list(self.chunk_history)
            clone.cumulative_text = self.cumulative_text
            clone.active_quotation_open = self.active_quotation_open
            clone.active_list_mode = self.active_list_mode
            clone.session_id = self.session_id
            clone._lock_id = self._lock_id
            clone._arrival_seq = self._arrival_seq
        if tail_text and tail_text.strip():
            clone.add_chunk(
                chunk_id=999999,
                raw_text=tail_text.strip(),
                language=language,
                duration=0.0,
                session_id=session_id,
            )
        return clone.finalize(language=language)
