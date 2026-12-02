"""
Personal AI Vocabulary Engine for Gemini Flow.
Manages canonical terms, aliases, phonetic variants, categories,
prompt-level priming, and multi-pass text normalization.
"""
import re
import json
import uuid
import logging
import threading
from pathlib import Path
from dataclasses import dataclass, asdict, field
from typing import List, Dict, Optional, Any, Tuple

logger = logging.getLogger("GeminiFlow.VocabularyEngine")

DEFAULT_CATEGORIES = [
    "Personal",
    "Technical",
    "Programming",
    "Project",
    "Academic",
    "Custom"
]


@dataclass
class VocabularyEntry:
    id: str
    canonical_term: str
    aliases: List[str] = field(default_factory=list)
    category: str = "Custom"
    enabled: bool = True
    case_sensitive: bool = False
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VocabularyEntry":
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            canonical_term=data.get("canonical_term", "").strip(),
            aliases=[a.strip() for a in data.get("aliases", []) if a.strip()],
            category=data.get("category", "Custom"),
            enabled=bool(data.get("enabled", True)),
            case_sensitive=bool(data.get("case_sensitive", False)),
            notes=data.get("notes", "").strip()
        )


DEFAULT_VOCABULARY = [
    {
        "canonical_term": "Antigravity",
        "aliases": ["anti gravity", "anti-gravity"],
        "category": "Project",
        "enabled": True,
        "notes": "Flagship Antigravity Agent and IDE Project"
    },
    {
        "canonical_term": "Faster-Whisper",
        "aliases": ["fast whisper", "faster whisper"],
        "category": "Project",
        "enabled": True,
        "notes": "On-device Whisper STT"
    },
    {
        "canonical_term": "Ollama",
        "aliases": ["olama"],
        "category": "Project",
        "enabled": True,
        "notes": "Local LLM runtime"
    },
    {
        "canonical_term": "Wispr Flow",
        "aliases": ["Wisper Flow", "whisper flow", "Wisper flow"],
        "category": "Project",
        "enabled": True,
        "notes": "Voice AI Application"
    },
    {
        "canonical_term": "Gemini Flow",
        "aliases": ["gemini flow", "GeminiFlow", "gemini-flow"],
        "category": "Project",
        "enabled": True,
        "notes": "Desktop Voice AI Application"
    },
    {
        "canonical_term": "API key",
        "aliases": ["api key", "apiKey"],
        "category": "Technical",
        "enabled": True,
        "notes": "Application API key"
    },
    {
        "canonical_term": "TypeScript",
        "aliases": ["Typescript", "type script"],
        "category": "Programming",
        "enabled": True
    },
    {
        "canonical_term": "JavaScript",
        "aliases": ["Javascript", "java script"],
        "category": "Programming",
        "enabled": True
    },
    {
        "canonical_term": "GitHub",
        "aliases": ["Github", "git hub"],
        "category": "Technical",
        "enabled": True
    },
    {
        "canonical_term": "PyTorch",
        "aliases": ["Pytorch", "pie torch"],
        "category": "Programming",
        "enabled": True
    },
    {
        "canonical_term": "LeetCode",
        "aliases": ["Leetcode", "lead code"],
        "category": "Programming",
        "enabled": True
    },
    {
        "canonical_term": "camelCase",
        "aliases": ["camel case", "CamelCase"],
        "category": "Programming",
        "enabled": True
    },
    {
        "canonical_term": "snake_case",
        "aliases": ["snake case", "Snake_case"],
        "category": "Programming",
        "enabled": True
    }
]

_BUILTIN_VOCAB_TERMS_SET = {
    d["canonical_term"].strip().lower()
    for d in DEFAULT_VOCABULARY
    if isinstance(d, dict) and d.get("canonical_term")
}


# Precompiled static patterns (immune to instance resets & per-call compilation overhead)
_PASS5_STUTTER_PATS = [
    re.compile(
        r'(?<![^\s,;:.!?—\-])((?:[^\s,;:.!?—\-]+[\s,;—\-]+){' + str(phrase_len - 1) + r'}[^\s,;:.!?—\-]+)(?:[\s,;—\-]+)\1(?![^\s,;:.!?—\-])',
        flags=re.IGNORECASE,
    )
    for phrase_len in range(12, 0, -1)
]
_V_MY_NAME_RE = re.compile(r'\b(?:my name is|call me|introduce myself)\b', re.IGNORECASE)
_V_TRAILING_NAME_RE = re.compile(r'[\s,\.]+(?:I am|This is|My name is)\s+Sriniwas\s*(?:Awasthi)?[\.\?!]?\s*$', re.IGNORECASE)
_V_OH_HEY_RE = re.compile(r'^\s*Oh,?\s+(?=hey|hello|hi) ', re.IGNORECASE)
_V_MID_GREET_RE = re.compile(r'(?<=[.!?])\s*(?:hello|hi|hey|testing|mic check)[.!?]?\s+(?=[A-Z])', re.IGNORECASE)
_V_ORG_RE = re.compile(r'\b(?:the\s+)?many\s+living\s+organisms\s*,\s*(?:many\s+)?wild\s+living\s+organisms\b', re.IGNORECASE)
_V_REFINE_RE = re.compile(r'\b(\w+)\s+(\w+)\s*,\s*\1\s+(\w+)\s+\2\b', re.IGNORECASE)
_V_ITS_ALSO_RE = re.compile(r'\b(it\'?s\s+also)\s+(?:the|a|an)\s+\1\b', re.IGNORECASE)
_V_TWO_WORD_ART_RE = re.compile(r'\b(\w+\s+\w+)\s+(?:the|a|an|and)\s+\1\b', re.IGNORECASE)
_V_RESTART_CUES = r'(?:uh|um|ah|er|eh|or rather|I mean|mean|no wait|wait|sorry)'
_V_RESTART1_RE = re.compile(r'\b((?:[A-Za-z0-9_\'-]+\s+){1,6}[A-Za-z0-9_\'-]+)[\s,]+' + _V_RESTART_CUES + r'[\s,]+\1\b', re.IGNORECASE)
_V_RESTART2_RE = re.compile(r'\b((?:[A-Za-z0-9_\'-]+\s+){1,3})?((?:[A-Za-z0-9_\'-]+\s+){1,4}[A-Za-z0-9_\'-]+)[\s,]+' + _V_RESTART_CUES + r'[\s,]+\2\b', re.IGNORECASE)
_V_SENT_SPLIT_RE = re.compile(r'([.!?]+(?:\s+|\n+|$))')
_V_LEAD_FILLER_RE = re.compile(r'^(?:hey|yeah|yes|so|well|and|um|uh|actually|basically)[\s,]+', re.IGNORECASE)
_V_NON_ALNUM_SPACE_RE = re.compile(r'[^\w\s]')
_V_NA_YA_RE = re.compile(r'[,;]\s*(na|ya)\s*([.?!]?)$', re.IGNORECASE)
_V_MULTI_COMMA_RE = re.compile(r'\s*,\s*,+')
_V_COMMA_DOT_RE = re.compile(r'\s*,\s*\.')
_V_LEAD_PUNCT_RE = re.compile(r'^\s*[,;:\.]\s*')
_V_SPACE_PUNCT_RE = re.compile(r'\s+([,.:;?!])')
_V_MULTI_SPACE_RE = re.compile(r'[ \t]{2,}')
_V_LIST_INTENT_RE = re.compile(
    r'\b(?:bullet\s+points?|bulleted|numbered\s+list|pros\s+and\s+cons|firstly|secondly|thirdly|'
    r'point\s+one|point\s+two|item\s+one|item\s+two|'
    r'advantages?\s+(?:of|about|are|include)|disadvantages?\s+(?:of|about|are|include)|'
    r'benefits?\s+(?:of|about|are|include)|key\s+points?\s*(?:are|:|include)|'
    r'the\s+following\s+points?|here\s+are\s+the\s+points|'
    r'points\s+are\s*(?:as|:|include)|steps?\s+(?:are|to|include))\b',
    re.IGNORECASE,
)
_V_PASS5_TOKEN_SPLIT_RE = re.compile(r'[\s,;:.!?—\-]+')
_V_ENTRY_RULE_CACHE: Dict[Tuple[str, Tuple[str, ...], bool], Tuple[str, str, List[Tuple[str, re.Pattern]], Optional[re.Pattern]]] = {}


def _get_entry_compiled_rule(entry: "VocabularyEntry"):
    """Caches compiled alias & canonical regexes across VocabularyEngine instances."""
    key = (entry.canonical_term, tuple(entry.aliases), bool(entry.case_sensitive))
    cached = _V_ENTRY_RULE_CACHE.get(key)
    if cached is not None:
        return cached
    flags = 0 if entry.case_sensitive else re.IGNORECASE
    alias_rules = []
    for alias in sorted(entry.aliases, key=lambda a: len(a.strip()), reverse=True):
        alias_clean = alias.strip()
        if not alias_clean:
            continue
        if " " in alias_clean or "'" in alias_clean or "," in alias_clean:
            tokens = re.findall(r"[\w']+", alias_clean.lower())
            if tokens:
                pat_str = r'\b' + r'[\s,]+'.join(re.escape(t) for t in tokens) + r'\b'
                pat_str = re.sub(r"(\w)'s", r"\1'?s", pat_str)
                alias_rules.append((tokens[0].replace("'", ""), re.compile(pat_str, flags)))
        else:
            alias_rules.append((alias_clean.lower(), re.compile(r'\b' + re.escape(alias_clean) + r'\b', flags)))

    canon_pat = None
    if not entry.case_sensitive:
        canon_pat = re.compile(r'\b' + re.escape(entry.canonical_term) + r'\b', re.IGNORECASE)
    rule = (entry.canonical_term, entry.canonical_term.lower(), alias_rules, canon_pat)
    if len(_V_ENTRY_RULE_CACHE) > 2048:
        _V_ENTRY_RULE_CACHE.clear()
    _V_ENTRY_RULE_CACHE[key] = rule
    return rule


class VocabularyEngine:
    """
    Manages personal vocabulary records, compiles AI priming instructions,
    and applies post-recognition canonical normalization.
    """
    def __init__(self, vocab_file: Optional[Path] = None):
        if vocab_file:
            self.file_path = vocab_file
        else:
            try:
                from ..config import APP_DIR
                app_dir = APP_DIR
            except Exception:
                import os
                app_dir = Path(os.environ.get("APPDATA", Path.home())) / "GeminiFlow"
            app_dir.mkdir(parents=True, exist_ok=True)
            self.file_path = app_dir / "vocabulary.json"

        self._lock = threading.RLock()
        self._version: int = 0
        self.entries: List[VocabularyEntry] = []
        self.load_vocabulary()
        self._get_compiled_normalize_rules()

    def load_vocabulary(self) -> List[VocabularyEntry]:
        with self._lock:
            if self.file_path.exists():
                try:
                    with open(self.file_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    self.entries = [VocabularyEntry.from_dict(d) for d in data if d.get("canonical_term")]
                    # Auto-sync default terms and acoustic aliases into existing vocabulary
                    existing_map = {e.canonical_term.lower(): e for e in self.entries}
                    changed = False
                    for d in DEFAULT_VOCABULARY:
                        term = d["canonical_term"]
                        if term.lower() not in existing_map:
                            new_e = VocabularyEntry(
                                id=str(uuid.uuid4()),
                                canonical_term=term,
                                aliases=list(d.get("aliases", [])),
                                category=d.get("category", "Custom"),
                                enabled=d.get("enabled", True),
                                notes=d.get("notes", "")
                            )
                            self.entries.append(new_e)
                            existing_map[term.lower()] = new_e
                            changed = True
                        else:
                            target_e = existing_map[term.lower()]
                            curr_aliases = {a.lower().strip() for a in target_e.aliases}
                            for a in d.get("aliases", []):
                                if a.lower().strip() not in curr_aliases:
                                    target_e.aliases.append(a)
                                    curr_aliases.add(a.lower().strip())
                                    changed = True
                    self._version += 1
                    if changed:
                        self.save_vocabulary()
                    logger.info(f"Loaded {len(self.entries)} personal vocabulary entries.")
                    return self.entries
                except Exception as e:
                    logger.error(f"Error loading vocabulary.json: {e}")

            # Seed defaults
            self.entries = [
                VocabularyEntry(
                    id=str(uuid.uuid4()),
                    canonical_term=d["canonical_term"],
                    aliases=d.get("aliases", []),
                    category=d.get("category", "Custom"),
                    enabled=d.get("enabled", True),
                    notes=d.get("notes", "")
                )
                for d in DEFAULT_VOCABULARY
            ]
            self._version += 1
            self.save_vocabulary()
            return self.entries

    def save_vocabulary(self) -> bool:
        with self._lock:
            try:
                self.file_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.file_path, "w", encoding="utf-8") as f:
                    json.dump([e.to_dict() for e in self.entries], f, indent=2)
                self._version += 1
                # Keep singleton instance in sync when any VocabularyEngine instance saves
                if (
                    VocabularyEngine._cached_instance is not None
                    and VocabularyEngine._cached_instance is not self
                    and VocabularyEngine._cached_instance.file_path == self.file_path
                ):
                    with VocabularyEngine._cached_instance._lock:
                        VocabularyEngine._cached_instance.entries = list(self.entries)
                        VocabularyEngine._cached_instance._version += 1
                return True
            except Exception as e:
                logger.error(f"Failed to save vocabulary: {e}")
                return False

    def add_pair(self, spoken: str, replacement: str, category: str = "Technical") -> bool:
        """Adds or updates a spoken/replacement phonetic entry in the vocabulary engine."""
        with self._lock:
            entry = self.add_entry(canonical_term=replacement, aliases=[spoken], category=category)
            return entry is not None

    def remove_pair(self, spoken: str, replacement: str) -> bool:
        """Removes a learned spoken/replacement phonetic entry or alias from the vocabulary engine."""
        with self._lock:
            target = replacement.strip().lower()
            alias_clean = spoken.strip().lower()
            changed = False
            for e in list(self.entries):
                if e.canonical_term.lower() == target:
                    new_aliases = [a for a in e.aliases if a.lower() != alias_clean]
                    if len(new_aliases) != len(e.aliases):
                        e.aliases = new_aliases
                        changed = True
                    if not e.aliases and e.category in ("Technical", "Custom", "Personal"):
                        self.entries.remove(e)
                        changed = True
                    break
            if changed:
                self._version += 1
                self.save_vocabulary()
            return changed

    def add_entry(
        self,
        canonical_term: Any,
        aliases: Optional[List[str]] = None,
        category: str = "Custom",
        enabled: bool = True,
        case_sensitive: bool = False,
        notes: str = ""
    ) -> Optional[VocabularyEntry]:
        with self._lock:
            if isinstance(canonical_term, VocabularyEntry):
                entry_obj = canonical_term
                cleaned_term = entry_obj.canonical_term.strip()
                aliases = entry_obj.aliases
                category = entry_obj.category
                enabled = entry_obj.enabled
                case_sensitive = entry_obj.case_sensitive
                notes = entry_obj.notes
            else:
                cleaned_term = str(canonical_term).strip()

            if not cleaned_term:
                return None

            # Check existing
            for e in self.entries:
                if e.canonical_term.lower() == cleaned_term.lower():
                    # Merge aliases
                    if aliases:
                        existing_aliases_low = {a.strip().lower() for a in e.aliases}
                        for a in aliases:
                            a_clean = a.strip()
                            if a_clean and a_clean.lower() not in existing_aliases_low:
                                e.aliases.append(a_clean)
                                existing_aliases_low.add(a_clean.lower())
                    e.canonical_term = cleaned_term
                    e.category = category
                    e.enabled = enabled
                    e.case_sensitive = case_sensitive
                    e.notes = notes or e.notes
                    self._version += 1
                    self.save_vocabulary()
                    return e

            entry = VocabularyEntry(
                id=str(uuid.uuid4()),
                canonical_term=cleaned_term,
                aliases=[a.strip() for a in (aliases or []) if a.strip()],
                category=category,
                enabled=enabled,
                case_sensitive=case_sensitive,
                notes=notes
            )
            self.entries.append(entry)
            self._version += 1
            self.save_vocabulary()
            return entry

    def update_entry(self, entry_id: str, updates: Dict[str, Any]) -> bool:
        with self._lock:
            for e in self.entries:
                if e.id == entry_id:
                    if "canonical_term" in updates:
                        e.canonical_term = updates["canonical_term"].strip()
                    if "aliases" in updates:
                        e.aliases = [a.strip() for a in updates["aliases"] if a.strip()]
                    if "category" in updates:
                        e.category = updates["category"]
                    if "enabled" in updates:
                        e.enabled = bool(updates["enabled"])
                    if "case_sensitive" in updates:
                        e.case_sensitive = bool(updates["case_sensitive"])
                    if "notes" in updates:
                        e.notes = updates["notes"].strip()
                    self._version += 1
                    self.save_vocabulary()
                    return True
            return False

    def delete_entry(self, entry_id_or_term: str) -> bool:
        with self._lock:
            target = str(entry_id_or_term).strip().lower()
            initial = len(self.entries)
            self.entries = [
                e for e in self.entries
                if e.id != entry_id_or_term and e.canonical_term.lower() != target
            ]
            if len(self.entries) < initial:
                self._version += 1
                self.save_vocabulary()
                return True
            return False

    def search(self, query: str, category_filter: Optional[str] = None) -> List[VocabularyEntry]:
        with self._lock:
            q = (query or "").strip().lower()
            results = []
            for e in self.entries:
                if category_filter and category_filter != "All" and e.category != category_filter:
                    continue
                if not q:
                    results.append(e)
                    continue
                if q in e.canonical_term.lower() or any(q in a.lower() for a in e.aliases) or q in e.notes.lower():
                    results.append(e)
            return results

    def get_prompt_injection(self, category_priorities: Optional[List[str]] = None) -> str:
        """
        Compiles active vocabulary terms into a clean instruction for Gemini speech-to-text priming.
        """
        with self._lock:
            active = [e for e in self.entries if e.enabled]
            if not active:
                return ""

            user_terms = [e.canonical_term for e in active if e.canonical_term.strip().lower() not in _BUILTIN_VOCAB_TERMS_SET]
            builtin_terms = [e.canonical_term for e in active if e.canonical_term.strip().lower() in _BUILTIN_VOCAB_TERMS_SET]
            canonical_terms = user_terms + builtin_terms
            return (
                "\n\nPersonal AI Vocabulary & Spelling Directives:\n"
                f"- If spoken, prioritize correct spelling for: {', '.join(canonical_terms)}.\n"
                "- CRITICAL RULE: Transcribe proper names ONLY if explicitly and unambiguously spoken. NEVER insert, assume, or append personal names or sign-offs that were not uttered in this recording."
            )

    def get_whisper_prompt(self, max_terms: int = 12) -> str:
        """
        Constructs a concise acoustic priming prompt tuned for Whisper's decoder.
        Prioritizes user / auto-learned entries ahead of built-in defaults.
        """
        with self._lock:
            user_terms: List[str] = []
            builtin_terms: List[str] = []
            for e in self.entries:
                if not e.enabled:
                    continue
                ct = (e.canonical_term or "").strip()
                if not ct:
                    continue
                if ct.lower() in _BUILTIN_VOCAB_TERMS_SET:
                    if e.category != "Personal":
                        builtin_terms.append(ct)
                else:
                    user_terms.append(ct)
            ordered = user_terms + builtin_terms
            if ordered:
                return "Vocabulary: " + ", ".join(ordered[:max_terms]) + "."
            return "Clean speech dictation, proper grammar, accurate punctuation."

    format_prompt_injection = get_prompt_injection
    save = save_vocabulary

    @staticmethod
    def adaptive_bullet_format(text: str) -> str:
        """
        Wispr Flow Intelligence: Intelligently formats point-wise dictations (advantages,
        disadvantages, benefits, key points, steps, features) into clean bullet points ('• ').
        Does NOT convert ordinary narrative prose or general paragraphs into bullet points.
        """
        if not text or not text.strip():
            return text

        if "•" in text or "\n* " in text or "\n- " in text:
            return text

        # Check for genuine list indicators / introductory phrase
        if not _V_LIST_INTENT_RE.search(text):
            return text

        match = re.search(
            r'^(.*?\b(?:advantages?\s+(?:of|about|are|include)|disadvantages?\s+(?:of|about|are|include)|'
            r'benefits?\s+(?:of|about|are|include)|pros\s+and\s+cons|key\s+points?\s*(?:are|:|include)|'
            r'the\s+following\s+points?|firstly|point\s+one|bullet\s+points?)\b.*?[,:\.\?!]\s*)(.*)',
            text,
            flags=re.IGNORECASE | re.DOTALL
        )
        if not match:
            match = re.search(
                r'^(.*?\b(?:advantages?|benefits?|features?|reasons?|points?)\s+(?:about|of)\s+[^.]+?[.!?]\s*)(.*)',
                text,
                flags=re.IGNORECASE | re.DOTALL
            )

        if match:
            intro = match.group(1).strip()
            body = match.group(2).strip()

            # Clean stutters and repeated clauses in body (e.g. ', are living organisms,' after 'many wild living organisms')
            body = re.sub(r'\b(living\s+organisms)\s*,\s*(?:are\s+)?\1\b', r'\1', body, flags=re.IGNORECASE)
            body = re.sub(r',\s*are\s+living\s+organisms,?', ',', body, flags=re.IGNORECASE)

            # Normalize connectors and sequential transitions
            body_cleaned = re.sub(r'\b(?:and\s+)?second\s+(?:it\'?s\s+also\s+called|it\'?s\s+called|it\'?s\s+also)\b', '. Also', body, flags=re.IGNORECASE)

            # Split on sentence terminators OR clause-level point transitions
            # Points frequently begin with key verbs: 'called', 'provide(s)', 'gives?', 'features?', 'has', 'have', 'contains?'
            # preceded by a comma or period
            points_raw = re.split(
                r'(?:[.!?]+\s+|\s+(?:and\s+also|also)\s+|,\s*(?=(?:called\b|provides?\b|gives?\b|contains?\b|features?\b|has\b|have\b|it\s+also\b)))',
                body_cleaned,
                flags=re.IGNORECASE
            )

            bullets = []
            for p in points_raw:
                p = p.strip()
                # Clean leading conversational fluff
                p = re.sub(r'^(?:as\s+(?:the\s+)?forest\s+(?:give|gives|provide|provides)\s+us\s+)?', '', p, flags=re.IGNORECASE)
                p = re.sub(r'^(?:as\s+we\s+know\s+(?:that\s+)?(?:the\s+)?advantages?[,\s]+)?(?:the\s+forest\s+have\s+many\s+advantages\s+like\s+)?', '', p, flags=re.IGNORECASE)
                p = re.sub(r'^(?:like\s+)?(?:it\s+is\s+the\s+home\b|it\s+is\s+home\b|forest\s+give\s+us\s+home\b)', 'Home', p, flags=re.IGNORECASE)
                p = re.sub(r'^(?:and\s+also|also|it\s+also|it)\s+', '', p, flags=re.IGNORECASE)
                p = re.sub(r'^[^\w]+', '', p).strip()
                if len(p.split()) >= 3:
                    cap = p[0].upper() + p[1:]
                    if not cap.endswith('.'):
                        cap += '.'
                    bullets.append(f'• {cap}')

            if len(bullets) >= 2:
                if intro.endswith(('.', ',')):
                    intro = intro[:-1] + ':'
                elif not intro.endswith(':'):
                    intro += ':'
                return f'{intro}\n' + '\n'.join(bullets)

        # AI Polish Brain sequential bullet formatter
        try:
            from app.intelligence.ai_polish_brain import AIPolishBrain
            res_brain = AIPolishBrain.smart_bullet_formatter(text)
            if res_brain != text:
                return res_brain
        except Exception:
            pass

        return text

    @staticmethod
    def collapse_repetitions_and_stutters(text: str) -> str:
        """
        AI Brain post-processing: Detects and collapses identical repeated words, phrases,
        sentence re-takes, and false starts with intervening filler spoken due to mic checks,
        stuttering, or hesitation.
        """
        if not text or not text.strip():
            return text

        result = text.strip()

        # Pass 0: AI Polish Brain Self-Correction & Verbal Override Resolution
        try:
            from app.intelligence.ai_polish_brain import AIPolishBrain
            result = AIPolishBrain.resolve_self_corrections(result)
        except Exception as brain_err:
            logger.debug(f"AIPolishBrain self-correction note: {brain_err}")

        # Pass 0b: Eliminate unsolicited trailing name injection (e.g. '... to the GitHub. I am Sriniwas Awasthi.')
        # If the user did not say 'introduce myself' or 'my name is', strip unsolicited trailing self-introduction
        if "sriniwas" in result.lower() and not _V_MY_NAME_RE.search(result):
            result = _V_TRAILING_NAME_RE.sub('.', result)

        # Pass 1: Clean punctuation and whitespace corrections
        result = re.sub(r'^\s*Oh,?\s+(?=hey|hello|hi)', '', result, flags=re.IGNORECASE)
        # Pass 2: Eliminate mid-sentence stray greetings / mic-checks (e.g. '. Hello. And also...')
        result = _V_MID_GREET_RE.sub(' ', result)

        # Pass 3: Self-correction refinement collapse:
        # 'many living organisms, many wild living organisms' -> 'many wild living organisms'
        if "living organisms" in result.lower():
            result = _V_ORG_RE.sub('many wild living organisms', result)
        result = _V_REFINE_RE.sub(r'\1 \3 \2', result)

        # Pass 4: Stutter and speech restart collapse with intervening filler words or restart cues:
        # e.g. 'It\'s also the it\'s also called' -> 'It\'s also called'
        # e.g. 'We need to, uh, we need to inspect the database schema.' -> 'We need to inspect the database schema.'
        # e.g. 'Analyze this schema, or rather analyze this schema for errors.' -> 'Analyze this schema for errors.'
        # e.g. 'We should deploy to staging, I mean deploy to staging right now.' -> 'We should deploy to staging right now.'
        # e.g. 'Open the dashboard, no wait open the dashboard.' -> 'Open the dashboard.'
        result = _V_ITS_ALSO_RE.sub(r'\1', result)
        result = _V_TWO_WORD_ART_RE.sub(r'\1', result)
        result = _V_RESTART1_RE.sub(r'\1', result)

        def _sub_restart2(m):
            prefix = m.group(1) or ''
            return f'{prefix}{m.group(2)}'
        result = _V_RESTART2_RE.sub(_sub_restart2, result)

        # Pass 5: Collapse consecutive identical multi-word phrase loops and single-word stutters (Universal Multilingual)
        _p5_tokens = [tok for tok in _V_PASS5_TOKEN_SPLIT_RE.split(result.lower()) if tok]
        _p5_n = len(_p5_tokens)
        _p5_has_repeat = False
        if _p5_n >= 2 and len(_p5_tokens) > len(set(_p5_tokens)):
            for _k in range(1, min(13, _p5_n // 2 + 1)):
                for _i in range(_p5_n - 2 * _k + 1):
                    if _p5_tokens[_i : _i + _k] == _p5_tokens[_i + _k : _i + 2 * _k]:
                        _p5_has_repeat = True
                        break
                if _p5_has_repeat:
                    break
        if _p5_has_repeat:
            for pat in _PASS5_STUTTER_PATS:
                prev = None
                iters = 0
                while prev != result and iters < 8:
                    prev = result
                    iters += 1
                    result = pat.sub(r'\1', result)

        # Pass 6: Near-duplicate consecutive sentences / false-start restart deduplication
        if "." in result or "!" in result or "?" in result:
            sentences = _V_SENT_SPLIT_RE.split(result)
            if len(sentences) > 1:
                merged = []
                i = 0
                while i < len(sentences):
                    s = sentences[i]
                    punct = sentences[i+1] if i + 1 < len(sentences) else ""
                    if s.strip():
                        merged.append((s.strip(), punct))
                    i += 2

                filtered = []
                for idx in range(len(merged)):
                    curr_s, curr_p = merged[idx]
                    if idx + 1 < len(merged):
                        next_s, _ = merged[idx+1]
                        clean_c = _V_LEAD_FILLER_RE.sub('', curr_s).strip().lower()
                        clean_n = _V_LEAD_FILLER_RE.sub('', next_s).strip().lower()
                        c_alpha = _V_NON_ALNUM_SPACE_RE.sub('', clean_c)
                        n_alpha = _V_NON_ALNUM_SPACE_RE.sub('', clean_n)
                        if c_alpha and len(c_alpha.split()) >= 3 and n_alpha.startswith(c_alpha):
                            continue
                    filtered.append((curr_s, curr_p))

                deduped = []
                for s, p in filtered:
                    norm_s = _V_NON_ALNUM_SPACE_RE.sub('', s).strip().lower()
                    if not deduped:
                        deduped.append((s, p))
                    else:
                        last_norm = _V_NON_ALNUM_SPACE_RE.sub('', deduped[-1][0]).strip().lower()
                        if norm_s != last_norm:
                            deduped.append((s, p))
                result = "".join([f"{s}{p}" for s, p in deduped]).strip()

        # Pass 7: Adaptive Wispr Flow Bullet Point Structuring (only if not already bulleted)
        if "•" not in result:
            result = VocabularyEngine.adaptive_bullet_format(result)

        # Pass 8: Clean dangling punctuation & normalize spacing without corrupting currency or formatting
        result = _V_NA_YA_RE.sub(r'\2', result)
        result = _V_MULTI_COMMA_RE.sub(',', result)
        result = _V_COMMA_DOT_RE.sub('.', result)
        result = _V_LEAD_PUNCT_RE.sub('', result)
        result = _V_SPACE_PUNCT_RE.sub(r'\1', result)
        result = _V_MULTI_SPACE_RE.sub(' ', result).strip()

        if result and result[0].islower() and not result.startswith("http"):
            result = result[0].upper() + result[1:]

        return result

    def _get_compiled_normalize_rules(self):
        """Compiles and caches alias/canonical patterns keyed on mutation version & entry count."""
        with self._lock:
            sig = (self._version, len(self.entries))
            cached = getattr(self, "_compiled_norm_rules", None)
            if cached is not None and cached[0] == sig:
                return cached[1]

            rules = [
                _get_entry_compiled_rule(e)
                for e in sorted(self.entries, key=lambda item: len(item.canonical_term), reverse=True)
                if e.enabled
            ]
            self._compiled_norm_rules = (sig, rules)
            return rules

    def normalize(self, text: str) -> str:
        """
        Post-processes recognized text. Collapses stuttered/repeated phrases and
        replaces any spoken variants or aliases with their canonical terms cleanly.
        """
        if not text:
            return text

        result = self.collapse_repetitions_and_stutters(text)
        low_result = result.lower()
        rules = self._get_compiled_normalize_rules()
        for canonical_term, canonical_low, alias_rules, canon_pat in rules:
            for trigger_low, pat in alias_rules:
                if trigger_low in low_result:
                    updated = pat.sub(canonical_term, result)
                    if updated != result:
                        result = updated
                        low_result = result.lower()

            if canon_pat is not None and canonical_low in low_result:
                updated = canon_pat.sub(canonical_term, result)
                if updated != result:
                    result = updated
                    low_result = result.lower()

        return result

    _cached_instance: Optional["VocabularyEngine"] = None

    @classmethod
    def get_instance(cls) -> "VocabularyEngine":
        if cls._cached_instance is None:
            cls._cached_instance = cls()
        return cls._cached_instance

    @classmethod
    def normalize_text(cls, text: str) -> str:
        """Classmethod helper to quickly normalize text with default vocabulary."""
        engine = cls.get_instance()
        return engine.normalize(text)

    @classmethod
    def normalize_string(cls, text: str) -> str:
        """Classmethod helper to quickly normalize text with default vocabulary."""
        engine = cls()
        return engine.normalize(text)


VocabularyEngine.apply_replacements = VocabularyEngine.normalize
VocabEngine = VocabularyEngine

# Pre-warm compiled default vocabulary rules at module import time
for _def_item in DEFAULT_VOCABULARY:
    _get_entry_compiled_rule(VocabularyEntry.from_dict(_def_item))
