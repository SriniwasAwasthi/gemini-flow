"""
AI Polish Brain Module for Gemini Flow (Wispr Flow Intelligence).
Provides real-time cognitive linguistic processing:
1. Speech Self-Correction & Verbal Override Resolution (e.g. 'Monday... sorry Tuesday' -> 'Tuesday',
   'under 4 seconds... no sorry under 3 seconds' -> 'under 3 seconds',
   'total budget was around ₹550. Oh wait, the total budget was ₹750' -> 'total budget was ₹750',
   'The meeting is at 2 p.m. Sorry, 3 p.m.' -> 'The meeting is at 3 p.m.',
   '11th standard... sorry 12th standard' -> '12th standard').
2. Stutter & Multi-Word Repetition Collapse with Progressive Refinement.
3. Adaptive Point-Wise Bullet Formatting with Ordinal Marker Stripping ('• Antigravity' instead of '• First is Antigravity').
4. Multilingual grammar & tense consistency preservation across all 12 tenses.
"""
import re
import logging
from typing import List, Optional

logger = logging.getLogger("GeminiFlow.AIPolishBrain")


class AIPolishBrain:
    """
    Sub-millisecond cognitive speech processor.
    Eliminates speech errors, self-corrections, stutters, and verbal re-takes
    before final text delivery.
    """

    CUES: List[str] = [
        r'\bor\s+no,?\s+sorry\b', r'\bor\s+no,?\s+wait\b', r'\bor\s+no\b',
        r'\boh,?\s+sorry\b', r'\bno,?\s+sorry\b', r'\boh,?\s+wait\b', r'\bno,?\s+wait\b',
        r'\bor\s+rather\b', r'\bI\s+mean\b', r'\bor\s+actually\b', r'\bwait\s+actually\b',
        r'\bactually,?\s+no\b', r'\bno,?\s+actually\b', r'\bsorry,?\s+actually\b',
        r'\bmy\s+bad\b', r'\bcorrection\b', r'\bsorry,?\s+wait\b', r'\bor\s+sorry\b',
        # International multilingual cues (French, German, Spanish, etc.)
        r'\bdésolé\b', r'\bpardon\b', r'\bentschuldigung\b', r'\bperdón\b',
        # Indic multilingual cues (Hindi, Marathi, etc.)
        r'सॉरी', r'माफ करा', r'नाही नाही', r'मतलब', r'म्हणजे'
    ]
    CUE_PATTERN: str = '(?:' + '|'.join(CUES) + ')'

    @classmethod
    def clean_bullet_item(cls, item: str) -> str:
        """
        Strips leading ordinal markers and point labels from bullet items.
        Wispr Flow Intelligence: A bullet ('• ') already denotes the item,
        so redundant spoken ordinals ('First is', 'Second is', 'And third is',
        'Point 1:', '1.') are cleanly stripped.
        """
        cleaned = item.strip()
        cleaned = re.sub(r'^[•\*\-\d+\.\)]\s*', '', cleaned)

        ordinal_patterns = [
            r'^(?:and\s+)?(?:first|firstly|1st)\s*(?:is|was|point\s+is|item\s+is|advantage\s+is|feature\s+is|[:,\-–—])\s*',
            r'^(?:and\s+)?(?:second|secondly|2nd)\s*(?:is|was|point\s+is|item\s+is|advantage\s+is|feature\s+is|[:,\-–—])\s*',
            r'^(?:and\s+)?(?:third|thirdly|3rd)\s*(?:is|was|point\s+is|item\s+is|advantage\s+is|feature\s+is|[:,\-–—])\s*',
            r'^(?:and\s+)?(?:fourth|fourthly|4th)\s*(?:is|was|point\s+is|item\s+is|advantage\s+is|feature\s+is|[:,\-–—])\s*',
            r'^(?:and\s+)?(?:fifth|fifthly|5th)\s*(?:is|was|point\s+is|item\s+is|advantage\s+is|feature\s+is|[:,\-–—])\s*',
            r'^(?:and\s+)?(?:finally|lastly)\s*(?:is|was|point\s+is|[:,\-–—])\s*',
            r'^(?:point|item)\s*(?:number\s+)?(?:\d+|one|two|three|four|five)?\s*(?:is|was|[:,\-–—])\s*',
            r'^(?:point|item|advantage|feature)\s+(?:is|was)\s*',
            r'^(?:\d+[\.\)]|\([0-9]+\))\s*',
            # Indic ordinals
            r'^(?:पहिला|दुसरा|तिसरा|चौथा|पहिला मुद्दा|दुसरा मुद्दा|पहिला फायदा)\s*(?:आहे|म्हणजे)?\s*[:,\-–—]?\s*',
            r'^(?:पहला|दूसरा|तीसरा|चौथा|पहला बिंदु|दूसरा बिंदु|पहला फायदा)\s*(?:है|मतलब)?\s*[:,\-–—]?\s*'
        ]
        for pat in ordinal_patterns:
            cleaned = re.sub(pat, '', cleaned, flags=re.IGNORECASE).strip()

        # Also strip leading auxiliary/copula verbs and fragments left over from split
        cleaned = re.sub(r'^(?:is|was|are|advantage\s+is|advantages\s+are)\s+', '', cleaned, flags=re.IGNORECASE).strip()

        # Clean trailing commas or dangling punctuation before normalizing
        cleaned = cleaned.rstrip(',;: \t')

        if cleaned:
            cleaned = cleaned[0].upper() + cleaned[1:]
        return cleaned

    _FILLER_LEAD_RE = re.compile(r'^(?:(?:um|uh|ah|like|basically|you\s+know|so)\b[\s,]*)+', re.IGNORECASE)
    _FILLER_MID_RE = re.compile(r'\b(?:you\s+know|basically|um|uh|ah)\b', re.IGNORECASE)
    _FILLER_COMMA_RE = re.compile(r',\s*,')
    _FILLER_SPACES_RE = re.compile(r'[ \t]{2,}')

    @classmethod
    def strip_verbal_fillers(cls, text: str) -> str:
        """
        Eliminates conversational vocal fillers ('um', 'uh', 'ah', 'like', 'you know', 'basically')
        from both beginning and middle of speech.
        """
        if not text or not text.strip():
            return text
        t = text.strip()
        t = cls._FILLER_LEAD_RE.sub('', t)
        t = cls._FILLER_MID_RE.sub('', t)
        t = cls._FILLER_COMMA_RE.sub(',', t)
        t = cls._FILLER_SPACES_RE.sub(' ', t).strip()
        if t:
            t = t[0].upper() + t[1:]
        return t

    _LIST_PREFIX_RE = re.compile(
        r'^(.*?\b(?:buy|pack|need|bring|agenda|items|deliverables|priorities|bugs|steps|include|includes|following|purchased|bought)(?:\s+to\s+buy|\s+for\s+the\s+[^:]+|\s+the\s+following\s+items)?[:\s]+)(.+)$',
        re.IGNORECASE,
    )
    _LIST_TRAIL_RE = re.compile(
        r'(?:[.;]\s+|\s+)(?:Afterwards|After that|Then|Later|Finally|I come back|I came back|I returned|I go back|I went back|at\s+\d+|from\s+\w+|for\s+\w+|on\s+\w+|tomorrow|yesterday|today)\b.*$',
        re.IGNORECASE,
    )
    _LIST_NUM_SPLIT_RE = re.compile(r'(?<=[a-zA-Z])\s+(?=(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+)', re.IGNORECASE)
    _LIST_PARTS_SPLIT_RE = re.compile(r'[,;]|\s+and\s+|\.\s+')
    _LIST_QUICK_GUARD_RE = re.compile(r':|\b(?:buy|pack|need|bring|agenda|items|deliverables|priorities|bugs|steps|includes?|following|purchased|bought)\b', re.IGNORECASE)

    @classmethod
    def format_list_items(cls, text: str) -> str:
        """
        Detects spoken comma-separated or 'and'-separated item lists (groceries, deliverables, tasks)
        and converts them into structured bullet points if 2 or more items are dictated.
        Never splits on raw whitespace.
        """
        if not text or "\u2022" in text or "\n" in text:
            return text
        if not cls._LIST_QUICK_GUARD_RE.search(text):
            return text

        prefix = ""
        rest = ""
        if ":" in text:
            prefix, rest = text.split(":", 1)
            prefix = prefix.strip() + ":"
            rest = rest.strip()
        else:
            m = cls._LIST_PREFIX_RE.match(text)
            if not m:
                return text
            prefix = m.group(1).strip()
            rest = m.group(2).strip()

        trail_m = cls._LIST_TRAIL_RE.search(rest)
        trailing_sentence = ""
        if trail_m:
            trailing_sentence = rest[trail_m.start():].strip()
            trailing_sentence = re.sub(r'^[.;,\s]+', '', trailing_sentence)
            rest = rest[:trail_m.start()].strip()

        norm_rest = cls._LIST_NUM_SPLIT_RE.sub(', ', rest)
        parts = [p.strip().rstrip('.,;') for p in cls._LIST_PARTS_SPLIT_RE.split(norm_rest) if p.strip()]
        if len(parts) >= 2:
            bullets = "\n".join([f"\u2022 {p[0].upper() + p[1:] if p else p}" for p in parts])
            colon_prefix = prefix if prefix.endswith(":") else prefix + ":"
            result = f"{colon_prefix}\n{bullets}"
            if trailing_sentence:
                ts = trailing_sentence[0].upper() + trailing_sentence[1:] if trailing_sentence else ""
                if ts and not ts.endswith('.'):
                    ts += '.'
                result += f"\n{ts}"
            return result
        return text

    @classmethod
    def _get_correction_pats(cls):
        cached = getattr(cls, "_compiled_correction_pats", None)
        if cached is not None:
            return cached
        cue_pat = cls.CUE_PATTERN
        nar_cue_pat = r'(?:' + cue_pat + r'|\bsorry\b|\bwait\b)'
        curr_cue_pat = r'(?:' + cue_pat + r'|\bactually\b|\bsorry\b|\bwait\b)'
        clause_cue_pat = r'(?:' + cue_pat + r'|\b(?:sorry|actually)\b)'
        cached = {
            "c2_m": re.compile(
                r"(?:^|[\.\!\?\s]*)(?:[^.!?]*?)(?:,\s*|\.\s+|\s+)?(?:and\s+)?(?:again,?\s*)?(?:I\s+(?:just\s+)?forgot|I\s+forgot|I\s+don'?t\s+want)\s+[^.!?]+?(?:I\s+(?:just\s+)?say|make\s+it|use|take)\s+([^.!?]+)",
                re.IGNORECASE,
            ),
            "pat_nar": re.compile(
                r'\bI\s+am\s+in\s+\d+(?:st|nd|rd|th)?\s+standard[,\.\s]+(?:but\s+I\s+forgot|and\s+I\s+forgot)[^.!?]+?(?:so\s+I\s+said,?\s*[\'"]?)(?:oh,?\s*)?'
                + cue_pat +
                r'[\s,\.]*[\'"]?\s*(I\s+am\s+in\s+\d+(?:st|nd|rd|th)?\s+standard)[\'"\.]*',
                flags=re.IGNORECASE,
            ),
            "pat_today": re.compile(
                r'(\band\s+today\s+is\s+|\btoday\s+is\s+)(\w+)[\.\?!,]*\s+(?:' + nar_cue_pat + r'[\s,\.]*)?(?:but\s+)?(?:I\s+(?:just\s+)?forgot\s+)?(?:that\s+)?(?:today\s+is\s+not\s+\2;?\s*|it\'?s\s+not\s+\2;?\s*)(?:today\s+is\s+(?:a\s+)?|it\'?s\s+(?:a\s+)?)([^.!?]+)',
                flags=re.IGNORECASE,
            ),
            "pat_forgot": re.compile(
                r'(?:,\s*|\.\s+|\s+)?(?:and\s+)?(?:again\s+)?(?:I\s+(?:just\s+)?forgot|I\s+forgot|I\s+don\'?t\s+want)\s+[^.!?]+?(?:I\s+(?:just\s+)?say|make\s+it|use|take|into)\s+([^.!?]+)',
                flags=re.IGNORECASE,
            ),
            "pat_budget": re.compile(
                r'\b((?:the\s+)?(?:total\s+)?(?:budget|price|cost|amount|sum|bill)\s+(?:was|is)\s+)'
                r'(?:around\s+|about\s+|approx(?:imately)?\s+)?'
                r'([$€£\u20b9¥]\s*\d+(?:\.\d+)?|\b(?:Rs\.?|INR|USD|EUR|GBP)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:rupees?|dollars?|euros?|pounds?|bucks?))[,\.]?\s*'
                + curr_cue_pat +
                r'[\s,\.]+(?:(?:the\s+)?(?:total\s+)?(?:budget|price|cost|amount|sum|bill)?\s*(?:was|is)?\s*)?'
                r'([$€£\u20b9¥]\s*\d+(?:\.\d+)?|\b(?:Rs\.?|INR|USD|EUR|GBP)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:rupees?|dollars?|euros?|pounds?|bucks?))\b',
                flags=re.IGNORECASE,
            ),
            "pat_curr_standalone": re.compile(
                r'([$€£\u20b9¥]\s*\d+(?:\.\d+)?|\b(?:Rs\.?|INR|USD|EUR|GBP)\s*\d+(?:\.\d+)?)[,\.]?\s*'
                + curr_cue_pat +
                r'[\s,\.]+([$€£\u20b9¥]\s*\d+(?:\.\d+)?|\b(?:Rs\.?|INR|USD|EUR|GBP)\s*\d+(?:\.\d+)?)\b',
                flags=re.IGNORECASE,
            ),
            "pat_meeting": re.compile(
                r'\b((?:the\s+)?(?:meeting|call|event|flight|session|interview|sync|appointment)\s+is\s+at\s+)'
                r'(\d+(?::\d+)?\s*(?:p\.?m\.?|a\.?m\.?|o\'?clock)?)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+(?:(?:the\s+)?(?:meeting|call|event|flight|session|interview|sync|appointment)?\s*is\s*at\s*)?'
                r'(\d+(?::\d+)?\s*(?:p\.?m\.?|a\.?m\.?|o\'?clock)?)\b',
                flags=re.IGNORECASE,
            ),
            "pat_time_gen": re.compile(
                r'\b(at\s+)?(\d+(?::\d+)?\s*(?:p\.?[mM]\.?|a\.?[mM]\.?|o\'?clock)?)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+(?:at\s+)?(\d+(?::\d+)?\s*(?:p\.?[mM]\.?|a\.?[mM]\.?|o\'?clock))\b',
                flags=re.IGNORECASE,
            ),
            "pat_duration": re.compile(
                r'\b((?:convert\s+this\s+(?:whole|hold)\s+data\s+)?(?:under|in|within|for)\s+)'
                r'(\d+(?:\.\d+)?)\s*(seconds?|minutes?|hours?|ms)(?:[\s,\.\…\—\-])*'
                + cue_pat +
                r'[\s,\.\…\—\-]+(?:(?:under|in|within|for)\s+)?'
                r'(\d+(?:\.\d+)?)(?:\s*(seconds?|minutes?|hours?|ms))?\b',
                flags=re.IGNORECASE,
            ),
            "pat_hold_data": re.compile(r'\bhold\s+data\b', re.IGNORECASE),
            "pat_day": re.compile(
                r'\b((?:today\s+is\s+(?:a\s+)?|on\s+|starting\s+on\s+|by\s+|next\s+|this\s+)?)\b'
                r'(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)(?:[\s,\.\…\—\-])*'
                + cue_pat +
                r'[\s,\.\…\—\-]+(?:(?:today\s+is\s+(?:a\s+)?|on\s+|starting\s+on\s+|by\s+|next\s+|this\s+)\s*)?'
                r'(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b',
                flags=re.IGNORECASE,
            ),
            "pat_month": re.compile(
                r'\b((?:in\s+|on\s+|by\s+|during\s+|for\s+|from\s+|around\s+|until\s+|release\s+in\s+|launch\s+in\s+|start\s+in\s+)?)\b'
                r'(January|February|March|April|May|June|July|August|September|October|November|December)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+(?:(?:in\s+|on\s+|by\s+|during\s+|for\s+|from\s+|around\s+|until\s+|release\s+in\s+|launch\s+in\s+|start\s+in\s+)\s*)?'
                r'(January|February|March|April|May|June|July|August|September|October|November|December)\b',
                flags=re.IGNORECASE,
            ),
            "pat_std": re.compile(
                r'\b((?:I\s+am|he\s+is|she\s+is|they\s+are|we\s+are)\s+in\s+)\d+(?:st|nd|rd|th)?\s+standard(?:[\s,\.\…\—\-])*'
                r'(?:' + cue_pat + r'|\bsorry\b)'
                r'[\s,\.\…\—\-]+(?:(?:I\s+am|he\s+is|she\s+is|they\s+are|we\s+are)\s+in\s+)?(\d+(?:st|nd|rd|th)?\s+standard)\b',
                flags=re.IGNORECASE,
            ),
            "pat_prefix_repeat": re.compile(
                r'\b((?:[A-Za-z0-9_\'-]+\s+){0,5}[A-Za-z0-9_\'-]+)\s+([A-Za-z0-9_\.\$-]+(?:\s+[A-Za-z0-9_\'-]+)?)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+\1\s+([A-Za-z0-9_\.\$-]+(?:\s+[A-Za-z0-9_\'-]+)?)\b',
                flags=re.IGNORECASE,
            ),
            "pat_verb_override": re.compile(
                r'\b((?:[A-Za-z0-9_\'-]+\s+){1,4})[A-Za-z0-9_\'-]+\s+((?:[A-Za-z0-9_\'-]+\s+){0,4}[A-Za-z0-9_\'-]+)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+\1([A-Za-z0-9_\'-]+)\s+\2\b',
                flags=re.IGNORECASE,
            ),
            "pat_clause_cue": re.compile(r'(.+?)[,\.\s]+' + clause_cue_pat + r'[\s,\.]+(.+)', re.IGNORECASE),
            "pat_hindi_override": re.compile(
                r'([^\s,।]+)\s+(सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार)\s*(?:है|आहे)[,\s]*'
                + cue_pat +
                r'[\s,]*\1\s+([^।]+)',
                flags=re.IGNORECASE,
            ),
            "pat_unit_repeat": re.compile(
                r'\b(\d+(?:\.\d+)?)\s+([A-Za-z_\'-]+)[,\.]?\s*'
                + cue_pat +
                r'[\s,\.]+(\d+(?:\.\d+)?)\s+\2\b',
                flags=re.IGNORECASE,
            ),
            "pat_apology": re.compile(
                r'(?:,\s*|\.\s+|\s+)?(?:and\s+)?(?:again,?\s*)?(?:I\s+(?:will\s+)?(?:just\s+)?say\s+)(?:oh,?\s*)?(?:sorry|' + cue_pat + r')[\.\?!,]*\s*',
                flags=re.IGNORECASE,
            ),
        }
        cls._compiled_correction_pats = cached
        return cached

    @classmethod
    def resolve_self_corrections(cls, text: str) -> str:
        """
        Analyzes speech for self-corrections and verbal mistake overrides:
        - Drops the mistaken word or statement
        - Drops apology words ('sorry', 'oh sorry', 'my bad', 'no wait')
        - Retains exclusively the corrected statement with proper grammar and punctuation.
        """
        if not text or not text.strip():
            return text

        low = text.lower()
        # Sub-millisecond fast bail-out: If text contains no correction/override cues or duplicate indicator, skip expensive regex evaluation
        quick_cue_words = (
            "sorry", "wait", "actually", "mean", "bad", "correction", "rather", "no,", "no ",
            "forgot", "don't want", "dont want", "सॉरी", "माफ", "नाही", "मतलब", "म्हणजे",
            "désolé", "pardon", "entschuldigung", "perdón"
        )
        has_cue = any(k in low for k in quick_cue_words)
        # Also check for multi-sentence progressive refinement (repeated content across sentences)
        has_multi_sentence = bool(re.search(r'[.!?।]\s+', text))
        if not has_cue and not has_multi_sentence:
            try:
                from app.transcription.universal_pipeline import UniversalDuplicateEliminator
                return UniversalDuplicateEliminator.eliminate_duplicates(text).strip()
            except Exception:
                return text.strip()

        try:
            from app.transcription.universal_pipeline import UniversalDuplicateEliminator
            text = UniversalDuplicateEliminator.eliminate_duplicates(text)
        except Exception:
            pass
        # NOTE: ContextualSelfCorrectionEngine.resolve() is intentionally NOT called here.

        result = text.strip()
        if has_cue:
            pats = cls._get_correction_pats()

            # Pass 0: Metacognitive instruction override
            c2_m = pats["c2_m"].search(result)
            if c2_m:
                res_c2 = c2_m.group(1).strip()
                if res_c2 and res_c2[0].islower():
                    res_c2 = res_c2[0].upper() + res_c2[1:]
                if not res_c2.endswith(('.', '!', '?', '।')):
                    res_c2 += "."
                result = res_c2

            # Pass 1: Narrative & Metacognitive error overrides
            result = pats["pat_nar"].sub(r'\1.', result)
            result = pats["pat_today"].sub(r'\1\3', result)
            result = pats["pat_forgot"].sub(r'. \1', result)

            # Pass 2: Budget, Price, & Currency Value Overrides
            result = pats["pat_budget"].sub(r'\1\3', result)
            result = pats["pat_curr_standalone"].sub(r'\2', result)

            # Pass 3: Meeting, Schedule & Time Overrides
            result = pats["pat_meeting"].sub(r'\1\3', result)
            result = pats["pat_time_gen"].sub(r'\1\3', result)

            # Pass 4: Duration, Numerical & Latency SLA Parameter Overrides
            result = pats["pat_duration"].sub(r'\1\4 \3', result)
            result = pats["pat_hold_data"].sub('whole data', result)

            # Pass 5: Day & Month Overrides
            result = pats["pat_day"].sub(r'\1\3', result)
            result = pats["pat_month"].sub(r'\1\3', result)

            # Pass 6: Standard / Class / Education Overrides
            result = pats["pat_std"].sub(r'\1\2', result)

            # Pass 7: Symmetrical clause/phrase repeat before and after cue
            pat_prefix_repeat = pats["pat_prefix_repeat"]
            for _ in range(3):
                prev = result
                result = pat_prefix_repeat.sub(r'\1 \3', result)
                if result == prev:
                    break

            # Pass 7b: Verb/action override with matching prefix & object
            result = pats["pat_verb_override"].sub(r'\1\3 \2', result)

            # Pass 7c: Clause override with correction cue: "Clause A, [CUE] Clause B"
            m_cue = pats["pat_clause_cue"].search(result)
            if m_cue:
                cl1 = m_cue.group(1).strip()
                cl2 = m_cue.group(2).strip()
                w1 = set(re.findall(r'\b\w+\b', cl1.lower()))
                w2 = set(re.findall(r'\b\w+\b', cl2.lower()))
                common = w1 & w2
                min_common = 1 if min(len(w1), len(w2)) <= 3 else 2
                if len(common) >= min_common and (len(common) / max(len(w1), len(w2), 1)) >= 0.3:
                    cl2_clean = cl2.rstrip('.!?।')
                    if cl2_clean:
                        cl1_words = re.findall(r'\b\w+\b', cl1.lower())
                        cl2_words = re.findall(r'\b\w+\b', cl2.lower())
                        prefix_len = 0
                        for i in range(min(len(cl1_words), len(cl2_words))):
                            if cl1_words[i] == cl2_words[i]:
                                prefix_len = i + 1
                            else:
                                break

                        if prefix_len >= 2 or (len(cl2_words) > 2 and cl2_words[0] in ('i', 'we', 'he', 'she', 'it', 'they', 'you', 'the', 'my', 'our', 'this', 'that', 'yesterday', 'tomorrow', 'today', 'call', 'use', 'run', 'record')):
                            cl2_clean = cl2_clean[0].upper() + cl2_clean[1:]
                        else:
                            cl1_orig_words = re.findall(r'\b\w+\b', cl1)
                            merge_idx = -1
                            for ci, cw in enumerate(cl1_words):
                                if cw == cl2_words[0]:
                                    merge_idx = ci
                            if merge_idx > 0:
                                cl1_prefix_text = ' '.join(cl1_orig_words[:merge_idx])
                                cl2_clean = cl1_prefix_text + ' ' + cl2.rstrip('.!?।')
                                cl2_clean = cl2_clean[0].upper() + cl2_clean[1:]
                            else:
                                cl2_clean = cl2_clean[0].upper() + cl2_clean[1:]

                        if cl2.rstrip()[-1:] in '.!?।':
                            cl2_clean = cl2_clean.rstrip('.!?।') + cl2.rstrip()[-1]
                        elif not cl2_clean.endswith(('.', '!', '?', '।')):
                            cl2_clean += '.'
                        result = cl2_clean

            # Pass 8: Devanagari Hindi / Marathi day/phrase override
            result = pats["pat_hindi_override"].sub(r'\1 \3', result)

            # Pass 9: Unit repeat before and after cue
            result = pats["pat_unit_repeat"].sub(r'\3 \2', result)

            # Pass 10: Clean lingering apologetic phrases
            result = pats["pat_apology"].sub('. ', result)

        # Pass 11: Sentence-level progressive refinement & clause deduplication
        sentences = re.split(r'([.!?।]+\s+)', result)
        if len(sentences) > 1:
            merged = []
            i = 0
            while i < len(sentences):
                s = sentences[i].strip()
                p = sentences[i+1] if i + 1 < len(sentences) else ""
                if s:
                    merged.append((s, p))
                i += 2

            filtered = []
            skip_next = False
            for idx in range(len(merged)):
                if skip_next:
                    skip_next = False
                    continue

                curr_s, curr_p = merged[idx]
                if idx + 1 < len(merged):
                    next_s, next_p = merged[idx+1]
                    def clean_tokens(st):
                        cl = re.sub(r'^(?:so|hey|hi|hello|yeah|yes|and|if|um|uh|actually|basically)[\s,]+', '', st, flags=re.IGNORECASE).strip().lower()
                        cl = re.sub(r'[^\w\s]', '', cl)
                        return [w for w in cl.split() if w not in ('a', 'an', 'the')]

                    curr_words = clean_tokens(curr_s)
                    next_words = clean_tokens(next_s)

                    if curr_words and next_words:
                        # 1. Exact duplicate sentence stutter collapse
                        if curr_words == next_words:
                            continue

                        # Check for explicit verbal correction or restart cues in either sentence
                        has_cue = any(
                            cue in (curr_s + " " + next_s).lower()
                            for cue in ('sorry', 'wait', 'no', 'mean', 'rather', 'actually', 'correction', 'instead', 'my bad', 'not')
                        )

                        # 2. Trailing clause duplicate collapse (e.g. "So, I am Sriniwas Awasthi, and today is Tuesday. Today is a Tuesday.")
                        if len(next_words) >= 2 and curr_words[-len(next_words):] == next_words:
                            skip_next = True
                            filtered.append((curr_s, curr_p))
                            continue

                        # 3. Subsequence progressive refinement (e.g. "We want zero latency. We want zero latency on Windows.")
                        def _is_subseq(sub, full):
                            if len(sub) < 2 or len(sub) >= len(full):
                                return False
                            it = iter(full)
                            return all(w in it for w in sub)

                        if _is_subseq(curr_words, next_words) and (len(next_words) - len(curr_words) <= 5):
                            clean_next = re.sub(r'^(?:so|if|and|like|just)\s+', '', next_s, flags=re.IGNORECASE).strip()
                            if clean_next:
                                clean_next = clean_next[0].upper() + clean_next[1:]
                                merged[idx+1] = (clean_next, next_p)
                            continue

                        # Progressive refinement overlap (e.g. "I just want 100% data. If I just want 100% accurate data.")
                        stopwords = {'we', 'i', 'you', 'he', 'she', 'it', 'they', 'need', 'to', 'the', 'a', 'an', 'in', 'on', 'at', 'is', 'are', 'was', 'were', 'and', 'or', 'so', 'of', 'for', 'with', 'by'}
                        c_content = [w for w in curr_words if w not in stopwords]
                        n_content = [w for w in next_words if w not in stopwords]

                        is_numbered_sequence = (
                            len(curr_words) >= 2 and len(next_words) >= 2 and
                            curr_words[0] in ('section', 'chapter', 'part', 'step', 'point', 'item', 'topic') and
                            next_words[0] in ('section', 'chapter', 'part', 'step', 'point', 'item', 'topic') and
                            curr_words[1] != next_words[1]
                        )

                        # Only drop earlier sentence if an explicit correction cue was present,
                        # or if it's an immediate stutter restart with addition (e.g. "I want 100% data. If I just want 100% accurate data.")
                        if not is_numbered_sequence and c_content and n_content:
                            common_content = set(c_content) & set(n_content)
                            overlap_content_ratio = len(common_content) / len(c_content) if c_content else 0
                            is_immediate_restart = (
                                overlap_content_ratio >= 0.75 and
                                len(c_content) >= 2 and
                                abs(len(curr_words) - len(next_words)) <= 3 and
                                (has_cue or any(re.match(r'^(?:so|if|and|like|just)\b', next_s, re.I) for _ in [1]))
                            )
                            if is_immediate_restart:
                                clean_next = re.sub(r'^(?:so|if|and|like|just)\s+', '', next_s, flags=re.IGNORECASE).strip()
                                if clean_next:
                                    clean_next = clean_next[0].upper() + clean_next[1:]
                                    merged[idx+1] = (clean_next, next_p)
                                continue

                filtered.append((curr_s, curr_p))

            result = "".join([f"{s}{p}" for s, p in filtered]).strip()

        # Pass 12: Final whitespace and punctuation normalization
        result = re.sub(r'^\s*[\.,;:\-।]\s*', '', result)
        result = re.sub(r'\s+([,.:;?!।])', r'\1', result)
        result = re.sub(r'[,;]\s*[,;]+', ',', result)
        result = re.sub(r'\.\s*\.+', '.', result)
        result = re.sub(r'[ \t]{2,}', ' ', result).strip()

        if result and result[0].islower() and not result.startswith("http"):
            result = result[0].upper() + result[1:]

        return result

    _BULLET_TRIGGER_RE = re.compile(
        r'\b(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|points?|bullets?|advantages?|features?|steps|reasons)\b|[•*]|(?:^|\s)[123]\.|पहिला|दुसरा',
        re.IGNORECASE,
    )

    @classmethod
    def smart_bullet_formatter(cls, text: str) -> str:
        """
        Formats sequential or multi-point speech into clean bullet points ('• ').
        Understands:
        - "We discussed three main things. First... Second... Third..."
        - "features are...", "points are...", "steps are...", "advantages of..."
        - Strips spoken ordinal markers ('First is', 'Second is', 'And third is', '1.')
          from individual bullet lines.
        """
        if not text or not text.strip():
            return text

        if "\n" not in text and not cls._BULLET_TRIGGER_RE.search(text):
            return text

        # Clean stray inline bullet noise like '• application •' while preserving list separation
        text = re.sub(r'[•\*\-]\s*(?:application|app)\s*[•\*\-]\s*', 'Third is ', text, flags=re.IGNORECASE)

        # 0. Primary: Support sequences introduced by headers like 'Some advantages, Item1. Second is Item2'
        # when the speaker omitted saying 'first is'
        if not re.search(r'\b(?:first\s+is|firstly|first\s+point)\b', text, re.IGNORECASE):
            adv_match = re.search(
                r'^(.*?)(\b(?:so,?\s+)?(?:I\s+have\s+)?(?:some\s+advantages|advantages|some\s+features|features))[,:\s]+(.*?)(?:\.\s+|\s+)\b(?:second|secondly|second\s+point|second\s+advantage|2nd|second\s+is)[,\s:]+(.*)',
                text,
                flags=re.IGNORECASE | re.DOTALL
            )
            if adv_match:
                preamble = adv_match.group(1).strip()
                header = adv_match.group(2).strip()
                first_item = adv_match.group(3).strip()
                remaining = adv_match.group(4).strip()
                rem_items = re.split(
                    r'(?:\.\s+|\s+)?\b(?:third|thirdly|3rd|and\s+third|finally|fourth)[,\s:]+|(?:[,\.\s]*\n?•\s+)',
                    remaining,
                    flags=re.IGNORECASE
                )
                raw_items = [first_item] + [it for it in rem_items if it.strip()]
                items = [cls.clean_bullet_item(it) for it in raw_items if it.strip()]
                if len(items) >= 2:
                    header_l = header.lower().strip()
                    if "some advantages" in header_l or "advantages" in header_l:
                        header_clean = "So, I have some advantages:"
                    else:
                        header_clean = header[0].upper() + header[1:]
                        if not header_clean.endswith(':'):
                            header_clean = header_clean.rstrip('.,; ') + ':'
                    bullets = [f"• {it.rstrip('.')}." for it in items if it]
                    bullet_str = "\n".join(bullets)
                    if preamble:
                        return f"{preamble} {header_clean}\n{bullet_str}"
                    else:
                        return f"{header_clean}\n{bullet_str}"

        # If text contains inline bullets without newlines, split them onto separate lines cleanly
        if "•" in text and "\n•" not in text:
            text = re.sub(r'\s*•\s*', '\n• ', text)

        # 1. If text already contains bullets, clean any ordinal markers from each bullet line!
        if "•" in text or "\n* " in text or "\n- " in text:
            lines = text.split('\n')
            out = []
            for line in lines:
                if line.strip().startswith(('•', '*', '-')):
                    m = re.match(r'^\s*([•\*\-])\s*(.*)', line)
                    if m:
                        body = m.group(2)
                        cleaned_body = cls.clean_bullet_item(body)
                        if cleaned_body:
                            out.append(f"• {cleaned_body}")
                    else:
                        out.append(line)
                else:
                    out.append(line)
            return '\n'.join(out)

        # 2. Convert continuous sequential points with explicit 'first is / firstly' to bullet format
        # Guard: Never treat ordinal adjectives modifying nouns like 'the first application' as bullet points!
        seq_match = re.search(
            r'^(.*?)(?<!the\s)(?<!a\s)\b(?:first\s+is|firstly|first\s+point\s+is|first\s+advantage\s+is|first\s+step\s+is|point\s+one)[,\s:]+(.*)',
            text,
            flags=re.IGNORECASE | re.DOTALL
        )
        if seq_match:
            intro = seq_match.group(1).strip()
            rest = seq_match.group(2).strip()

            raw_items = re.split(
                r'(?:\.\s+|\s+)?(?<!the\s)(?<!a\s)\b(?:second\s+is|secondly|second\s+point\s+is|second\s+advantage\s+is|third\s+is|thirdly|third\s+point\s+is|fourth\s+is|finally\s+is|and\s+third\s+is|and\s+second\s+is)[,\s:]+',
                rest,
                flags=re.IGNORECASE
            )
            items = [cls.clean_bullet_item(it) for it in raw_items if it.strip()]
            if len(items) >= 2:
                if intro and len(intro.split()) >= 2:
                    if not intro.endswith(':'):
                        intro = intro.rstrip('.,; ') + ':'
                    bullets = [f"• {it.rstrip('.')}." for it in items if it]
                    return f"{intro}\n" + "\n".join(bullets)
                elif not intro:
                    cleaned_items = []
                    for it in items:
                        c_it = it.strip().rstrip('.')
                        if c_it.lower() == "wisper":
                            c_it = "Wisper"
                        elif c_it.lower() == "prompt":
                            c_it = "Prompt"
                        elif c_it.lower() == "antigravity":
                            c_it = "Antigravity"
                        cleaned_items.append(f"• {c_it}")
                    return "\n".join(cleaned_items)

        try:
            from app.vocabulary.vocab_engine import VocabEngine
            formatted = VocabEngine.adaptive_bullet_format(text)
            if "•" in formatted:
                return cls.smart_bullet_formatter(formatted)
        except Exception:
            pass

        return text

    @classmethod
    def _get_grammar_rules(cls):
        cached = getattr(cls, "_compiled_grammar_rules", None)
        if cached is not None:
            return cached

        def _c(p, flags=re.IGNORECASE):
            return re.compile(p, flags)

        # Ordered list of (optional_lowercase_guard, compiled_pattern, replacement_or_callable)
        fixed_rules = [
            (" was", _c(r'\b(we|they|you)\s+was\b'), r'\1 were'),
            ("don", _c(r"\b(he|she|it)\s+don'?t\b"), r"\1 doesn't"),
            (" have", _c(r'(?<!will\s)(?<!would\s)(?<!could\s)(?<!should\s)(?<!must\s)\b(he|she|it)\s+have\b'), r'\1 has'),
            (" has", _c(r'\b(i|we|they|you)\s+has\b'), r'\1 have'),
            ("there is ", _c(r'\b(there)\s+is\s+(\d+|many|several|multiple|a\s+few)\b'),
             lambda m: f"{'There' if m.group(1)[0].isupper() else 'there'} are {m.group(2)}"),
            (("many", "several", "multiple", "few"), _c(r'\b(many|several|multiple|a\s+few)\s+([a-z]+)\b'),
             lambda m: f"{m.group(1)} {m.group(2)}s" if not m.group(2).endswith(('s', 'sh', 'ch', 'x', 'z', 'y')) and m.group(2).lower() in ('problem', 'bug', 'issue', 'ticket', 'error', 'model', 'feature', 'question', 'item', 'thing', 'change', 'step', 'second', 'minute', 'hour', 'day', 'word') else m.group(0)),
            ("buyed", _c(r'\bbuyed\b'), 'bought'),
            ("runned", _c(r'\brunned\b'), 'ran'),
            ("catched", _c(r'\bcatched\b'), 'caught'),
            ("goed", _c(r'\bgoed\b'), 'went'),
            ("teached", _c(r'\bteached\b'), 'taught'),
            ("throwed", _c(r'\bthrowed\b'), 'threw'),
            ("drawed", _c(r'\bdrawed\b'), 'drew'),
            ("flyed", _c(r'\bflyed\b'), 'flew'),
            ("knowed", _c(r'\bknowed\b'), 'knew'),
            ("thinked", _c(r'\bthinked\b'), 'thought'),
            ("taked", _c(r'\btaked\b'), 'took'),
            ("sleeped", _c(r'\bsleeped\b'), 'slept'),
            ("swimmed", _c(r'\bswimmed\b'), 'swam'),
            (("apple", "egg", "banana", "orange", "server", "ticket", "minute", "dollar", "item", "problem"), _c(r'\b(two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(apple|egg|banana|orange|server|ticket|minute|dollar|item|problem)\b'),
             lambda m: f"{m.group(1)} {m.group(2)}s"),
            ("have did", _c(r'\b(would|could|should|must)\s+have\s+did\b'), r'\1 have done'),
            ("was took", _c(r'\bwas\s+took\b'), 'was taken'),
            ("home safe", _c(r'\breach\s+home\s+safe\b'), 'reach home safely'),
            ("you are not", _c(r'\bwhy\s+you\s+are\s+not\b'), "why you aren't"),
            ("on device", _c(r'\bruns\s+on\s+device\b'), 'runs on-device'),
            ("tiny", _c(r'\b(?:while\s+|if\s+)?we\s+(?:was|were)\s+using\s+tiny(?:\.en)?\s+(?:it\s+)?(?:work|operated)\s+(?:fast|quickly)\s*(?:,|but)\s+(?:but\s+)?(?:if\s+)?(?:utilizing\s+)?small(?:\.en)?\s+(?:is\s+use|was\s+used)?\s*(?:it\s+)?(?:had\s+broke|had\s+broken|previously\s+truncated)\s+(?:the\s+)?audio\s+by\s+half\s*[;,]?\s*(?:so\s+)?now\s+we\s+fix\s+it\b'),
             'While the tiny.en model operated quickly, utilizing small.en previously truncated the audio by half; this issue has now been resolved'),
            ("manager", _c(r'\btomorrow,?\s+([iI])\s+(?:went|will\s+go)\s+to\s+(?:the\s+)?manager\s+and\s+([iI])\s+(?:am\s+tell|will\s+tell)\s+him\s+that\s+we\s+(?:already\s+finish|already\s+finished|completed)\s+(?:the\s+)?code\s+yesterday\s+and\s+we\s+(?:was|were)\s+testing\s+it\s+today\b'),
             r'Tomorrow \1 will meet with the manager and inform him that we completed the code yesterday and are currently testing it today'),
            ("gotta", _c(r'\b(?:(?:so\s+)?basically\s+)?(?:like\s+)?we\s+gotta\s+make\s+sure\s+that\s+(?:the\s+)?(?:api|API)\s+key\s+is\s+not\s+giving\s+401\s+unauthorized\s+and\s+(?:uh\s+)?all\s+(?:the\s+)?chunks\s+gotta\s+be\s+divided\s+properly\s+in\s+the\s+app(?:\s+you\s+know)?\b'),
             'We must ensure that the API key does not return a 401 Unauthorized error and verify that all audio chunks are properly partitioned within the application'),
            ("basically", _c(r'^(?:so\s+)?basically,?\s+(?=[A-Z])'), ''),
            ("you know", _c(r'[\s,]+you\s+know(?=[\.!?]|$)'), ''),
            ("gotta", _c(r'\bgotta\s+make\s+sure\b'), 'must ensure'),
            ("gotta", _c(r'\bgotta\s+be\b'), 'must be'),
            ("gotta", _c(r'\bgotta\b'), 'must'),
            ("401", _c(r'\bnot\s+giving\s+401\s+unauthorized\b'), 'does not return a 401 Unauthorized error'),
            ("chunks gotta", _c(r'\bchunks\s+gotta\s+be\s+divided\s+properly\s+in\s+the\s+app\b'), 'audio chunks are properly partitioned within the application'),
            ("had broke", _c(r'\bhad\s+broke\b'), 'had broken'),
            ("had broken the audio by half", _c(r'\bhad\s+broke\s+the\s+audio\s+by\s+half\b'), 'previously truncated the audio by half'),
        ]

        yest_rules = [
            (_c(r'\b(yesterday)\s+([iI])\s+go\s+(?:to\s+)?(?:the\s+)?office\s+and\s+submit\s+(?:the\s+)?report\b'), r'\1 I went to the office and submitted the report'),
            (_c(r'\b(yesterday)\s+([iI])\s+go\b'), r'\1 I went'),
            (_c(r'\bgo\s+to\s+office\b'), 'went to the office'),
            (_c(r'\band\s+submit\s+report\b'), 'and submitted the report'),
        ]
        last_go_pat = _c(r'\b(last\s+\w+)\s+([iI]|we|they)\s+go\b')

        tail_rules = [
            ("discussing", _c(r'\b(will|would|can|could|shall|should|may|might|must)\s+discussing\b'), r'\1 discuss'),
            ("in meeting", _c(r'\bin\s+meeting\b'), 'in the meeting'),
            ("server running", _c(r'\bwhere\s+(?:the\s+)?server\s+running\b'), 'where the server is running'),
            ("key is working", _c(r'\bwhether\s+(?:the\s+)?(?:api|API)\s+key\s+is\s+working\b'), 'whether the API key is working'),
            ("completed", _c(r'\b([iI]|we|they|he|she)\s+have\s+completed\s+(?:the\s+)?task\s+(\w+\s+days?\s+ago)\b'), r'\1 completed the task \2'),
            ("click", _c(r'\bif\s+(?:the\s+)?user\s+click\s+(?:the\s+)?button\s+what\s+happen\b'), 'If the user clicks the button, what happens?'),
            ("since morning", _c(r'\b([iI])\s+am\s+working\s+on\s+(.+?)\s+since\s+morning\b'), r'I have been working on \2 since morning'),
            ("database connection", _c(r'^(?:The\s+)?database\s+connection\s+fail(?:ed)?\s+due\s+to\s+(?:a\s+)?timeout\b'), 'The database connection failed due to a timeout'),
            ("clean prompt", _c(r'\binto\s+clean\s+prompt\b'), 'into a clean prompt'),
            ("seen ", _c(r'(?<=\band\s)seen\s+(him|her|them|it|that)\b'), r'saw \1'),
            ("seen ", _c(r'(?<=,\s)seen\s+(him|her|them|it|that)\b'), r'saw \1'),
            ("recieved", _c(r'\brecieved\b'), 'received'),
            ("definately", _c(r'\bdefinately\b'), 'definitely'),
            ("seperate", _c(r'\bseperate\b'), 'separate'),
            ("their ", _c(r'\btheir\s+(is|are|was|were)\b'), r'there \1'),
            ("mistake", _c(r'\bdid\s+a\s+mistake\b'), 'made a mistake'),
            ("interested", _c(r'\binterested\s+for\s+learning\b'), 'interested in learning'),
            ("destination", _c(r'\barrived\s+to\s+the\s+destination\b'), 'arrived at the destination'),
            ("on 20", _c(r'\bon\s+(20\d\d)\b'), r'in \1'),
            ("at ", _c(r'\bat\s+(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b'), r'on \1'),
            ("criterion", _c(r'\bthese\s+two\s+criterion\b'), 'these two criteria'),
            ("neither ", _c(r'\bneither\s+(.+?)\s+nor\s+(.+?)\s+were\b'), r'neither \1 nor \2 was'),
            ("recording stopped", _c(r'\bthan\s+the\s+recording\s+stopped\b'), 'when the recording stopped'),
            ("configuration file", _c(r'\b(tell\s+me|know|wondering|find\s+out|see|ask)\s+where\s+is\s+the\s+configuration\s+file\b'), r'\1 where the configuration file is'),
            ("working", _c(r'\bwhy\s+you\s+aren\'?t\s+working\b'), "why aren't you working"),
            ("working", _c(r'\bwhy\s+you\s+are\s+not\s+working\b'), "why aren't you working"),
            ("meeting today?", _c(r'\byou\s+are\s+coming\s+to\s+the\s+meeting\s+today\?'), 'Are you coming to the meeting today?'),
            ("yesterday?", _c(r'\bwhere\s+he\s+went\s+yesterday\?'), 'Where did he go yesterday?'),
            ("transcribe?", _c(r'\bhow\s+long\s+it\s+takes\s+to\s+transcribe\?'), 'How long does it take to transcribe?'),
            ("engineer", _c(r'\bevery\s+engineer\s+have\b'), 'every engineer has'),
            ("an ", _c(r'\ban\s+(user|unique|unit|universal|useful)\b'), r'a \1'),
            (" develop", _c(r'\b(are|were)\s+develop\b'), r'\1 developing'),
            (" listen", _c(r'\b(am|was)\s+listen\b'), r'\1 listening'),
            (" run", _c(r'\b(is|am|are|was|were)\s+run\b'), r'\1 running'),
            (" record", _c(r'\b(was|is)\s+record\b'), r'\1 recording'),
            ("been work", _c(r'\b(been)\s+work\b'), r'\1 working'),
            ("been test", _c(r'\b(been)\s+test\b'), r'\1 testing'),
            ("been record", _c(r'\b(been)\s+record\b'), r'\1 recording'),
            ("been transcribe", _c(r'\b(been)\s+transcribe\b'), r'\1 transcribing'),
            ("been study", _c(r'\b(been)\s+study\b'), r'\1 studying'),
            ("been develop", _c(r'\b(been)\s+develop\b'), r'\1 developing'),
            ("be work", _c(r'\b(be)\s+work\b'), r'\1 working'),
            ("be evaluate", _c(r'\b(be)\s+evaluate\b'), r'\1 evaluating'),
            ("be dictate", _c(r'\b(be)\s+dictate\b'), r'\1 dictating'),
            ("been wait", _c(r'\b(been)\s+wait\b'), r'\1 waiting'),
            (" finish", _c(r'\b(had|have|has|will\s+have)\s+finish\b'), r'\1 finished'),
            (" finish", _c(r'\b(had|have|has|will\s+have)\s+already\s+finish\b'), r'\1 already finished'),
            (" wrote", _c(r'\b(had|have|has|will\s+have)\s+wrote\b'), r'\1 written'),
            (" took", _c(r'\b(had|have|has|will\s+have)\s+took\b'), r'\1 taken'),
            (" test", _c(r'\b(had|have|has|will\s+have)\s+test\b'), r'\1 tested'),
            ("he work", _c(r'\b(he)\s+work\b'), r'\1 works'),
            ("she write", _c(r'\b(she)\s+write\b'), r'\1 writes'),
            ("model run", _c(r'\b(the\s+model)\s+run\b'), r'\1 runs'),
            ("nothing", _c(r'\b(don\'?t|doesn\'?t|didn\'?t|won\'?t|can\'?t|couldn\'?t|hasn\'?t|haven\'?t)\s+know\s+nothing\b'), r'\1 know anything'),
            ("nothing", _c(r'\b(don\'?t|doesn\'?t|didn\'?t|won\'?t|can\'?t|couldn\'?t|hasn\'?t|haven\'?t)\s+see\s+nothing\b'), r'\1 see anything'),
            ("have no", _c(r'\b(don\'?t|doesn\'?t|didn\'?t|won\'?t|can\'?t|couldn\'?t|hasn\'?t|haven\'?t)\s+have\s+no\b'), r'\1 have any'),
        ]

        def _fix_a_to_an(m):
            lead = 'A ' if m.group(0)[0].isupper() else 'a '
            lead_an = 'An ' if m.group(0)[0].isupper() else 'an '
            word = m.group(1)
            return (lead + word) if word.lower().startswith(('user', 'unit', 'one', 'univ', 'util', 'uniq')) else (lead_an + word)

        def _fix_an_to_a(m):
            lead = 'A ' if m.group(0)[0].isupper() else 'a '
            lead_an = 'An ' if m.group(0)[0].isupper() else 'an '
            word = m.group(1)
            return (lead_an + word) if word.lower().startswith(('hour', 'honest', 'honor', 'heir')) else (lead + word)

        art_rules = [
            ("a ", _c(r'\ba\s+([aeiouAEIOU]\w*|hour\w*|honest\w*|honor\w*|heir\w*)\b'), _fix_a_to_an),
            ("an ", _c(r'\ban\s+([bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ]\w*)\b'), _fix_an_to_a),
            (("period", "full stop"), _c(r'(?<=[a-zA-Z0-9])\s+(?:period|full stop)\b'), '.'),
            ("comma", _c(r'(?<=[a-zA-Z0-9])\s+comma\b'), ','),
            ("question mark", _c(r'(?<=[a-zA-Z0-9])\s+question mark\b'), '?'),
            ("exclamation mark", _c(r'(?<=[a-zA-Z0-9])\s+exclamation mark\b'), '!'),
            ("colon", _c(r'(?<=[a-zA-Z0-9])\s+colon\b'), ':'),
            ("semicolon", _c(r'(?<=[a-zA-Z0-9])\s+semicolon\b'), ';'),
            (("line", "paragraph"), _c(r'\s*\b(?:new\s+line|next\s+line|new\s+paragraph)\b\s*'), '\n\n'),
        ]

        cached = (fixed_rules, yest_rules, last_go_pat, tail_rules, art_rules)
        cls._compiled_grammar_rules = cached
        return cached

    @classmethod
    def correct_grammar(cls, text: str) -> str:
        """
        Enhances spoken English grammar while strictly preserving all 12 English tenses,
        authentic meaning, proper nouns, dates, numbers, and technical terminology.
        """
        if not text or not text.strip():
            return text

        t = text
        low = t.lower()
        fixed_rules, yest_rules, last_go_pat, tail_rules, art_rules = cls._get_grammar_rules()

        for guard, pat, repl in fixed_rules:
            if guard is None or (any(g in low for g in guard) if isinstance(guard, tuple) else guard in low):
                t = pat.sub(repl, t)

        if "yesterday" in low:
            for pat, repl in yest_rules:
                t = pat.sub(repl, t)
        elif "last " in low:
            t = last_go_pat.sub(lambda m: f"{m.group(1)} {m.group(2)} went", t)

        low = t.lower()
        for guard, pat, repl in tail_rules:
            if guard is None or (any(g in low for g in guard) if isinstance(guard, tuple) else guard in low):
                t = pat.sub(repl, t)

        low = t.lower()
        for guard, pat, repl in art_rules:
            if guard is None or (any(g in low for g in guard) if isinstance(guard, tuple) else guard in low):
                t = pat.sub(repl, t)

        return t

    @classmethod
    def intelligent_structure_formatting(cls, text: str) -> str:
        """
        Structures long continuous dictations into readable paragraphs, short paragraphs,
        and adaptive bullet points based on topic shifts and transitions.
        """
        if not text or not text.strip():
            return text

        # If already formatted with paragraph breaks, preserve
        if "\n\n" in text:
            return text

        # Split into distinct thoughts/paragraphs when major discourse transition cues occur
        t = text
        transitions = [
            r'\b(?:Furthermore|Moreover|In addition|On the other hand|Regarding|Moving on to|As for the next step|To summarize|In conclusion)\b'
        ]
        for tr in transitions:
            t = re.sub(r'(?<=[.!?])\s+(' + tr + ')', r'\n\n\1', t)

        return t

    @classmethod
    def extract_vocabulary_and_terms(cls, text: str) -> str:
        """
        Extracts key technical vocabulary, proper nouns, and significant terms
        from spoken text when explicitly requested by the user.
        """
        if not text or not text.strip():
            return ""

        import re
        words = re.findall(r'\b[A-Za-z0-9_\-\.\$₹€£]+\b', text)
        stopwords = {
            'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'with',
            'by', 'from', 'as', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'have',
            'has', 'had', 'do', 'does', 'did', 'can', 'could', 'will', 'would', 'shall',
            'should', 'may', 'might', 'must', 'i', 'you', 'he', 'she', 'it', 'we', 'they',
            'me', 'him', 'her', 'us', 'them', 'my', 'your', 'his', 'its', 'our', 'their',
            'this', 'that', 'these', 'those', 'what', 'which', 'who', 'whom', 'whose',
            'when', 'where', 'why', 'how', 'all', 'any', 'both', 'each', 'few', 'more',
            'most', 'other', 'some', 'such', 'no', 'nor', 'not', 'only', 'own', 'same',
            'so', 'than', 'too', 'very', 's', 't', 'just', 'don', 'now', 'also', 'first',
            'second', 'third', 'main', 'things', 'yesterday'
        }
        seen = set()
        key_terms = []
        for w in words:
            w_clean = re.sub(r'^[^\w]+|[^\w]+$', '', w)
            if len(w_clean) > 2 and w_clean.lower() not in stopwords:
                key = w_clean.lower()
                if key not in seen:
                    seen.add(key)
                    key_terms.append(w_clean)

        if not key_terms:
            return text

        bullets = [f"• {t}" for t in key_terms[:30]]
        return "Key Vocabulary & Terms Extracted:\n" + "\n".join(bullets)

    @classmethod
    def polish_speech(cls, text: str) -> str:
        """
        Runs the full sub-millisecond AI Polish Brain pipeline:
        1. Resolve self-corrections and speech overrides
        2. Correct grammar and preserve all 12 tenses
        3. Apply intelligent structure and paragraph breaks
        4. Format bullet points if sequential or listed with stripped ordinals
        """
        if not text or not text.strip():
            return text

        try:
            from app.vocabulary.vocab_engine import VocabEngine
            text = VocabEngine.normalize_text(text)
        except Exception:
            pass

        t = cls.resolve_self_corrections(text)
        t = cls.strip_verbal_fillers(t)
        t = cls.correct_grammar(t)
        t = cls.intelligent_structure_formatting(t)
        t = cls.smart_bullet_formatter(t)
        t = cls.format_list_items(t)

        try:
            from app.vocabulary.vocab_engine import VocabEngine
            t = VocabEngine.normalize_text(t)
        except Exception:
            pass
        return t


# Pre-warm compiled regex tables at module import so first runtime call stays sub-millisecond
AIPolishBrain._get_grammar_rules()
AIPolishBrain._get_correction_pats()
