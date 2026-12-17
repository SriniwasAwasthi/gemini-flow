# Gemini Flow Speech Pipeline Algorithms & Invariants

This document specifies the algorithms implemented to eliminate Whisper/ASR hallucinations (random data subdomains, prompt echoes), ensure QuickText / Custom Dictionary / Vocabulary Engine reliability, and guarantee grammatical accuracy across all 12 tenses and structured LLM polish.

---

## 1. ASR Confidence Gating & Prompt-Bias Echo Protection
**Modules:** `app/transcription/engine.py`, `app/transcription/chunker.py`

### 1.1 Always-On Segment Telemetry (`_transcribe_groq`)
- All Groq `whisper-large-v3-turbo` calls request `response_format="verbose_json"` in both streaming and final modes so per-segment acoustic metadata is always available.
- Segments are filtered deterministically before concatenation:
  - Drop if `no_speech_prob > 0.60` (high non-speech / silence probability).
  - Drop if `no_speech_prob > 0.45` and `avg_logprob < -1.10`.
  - Drop if `compression_ratio > 2.4` (repetitive token decoder loop).
  - Drop if `detect_hallucination_loop(segment_text)` returns `True`.
- Prompt biasing (`_build_whisper_prompt`) is bounded (`max_terms=15`, `max_chars=650` on Groq) to limit prior-induced drift during ordinary dictation.

### 1.2 Prompt-Bias Echo Filter (`_is_prompt_bias_echo`)
- Rejects short transcripts matching Whisper initial-prompt boilerplate (`"this is a properly punctuated..."`, `"grammatically correct english dictation"`, etc.).
- Rejects outputs where `>= 80%` of tokens (`len >= 3`) echo injected biasing terms under weak acoustics (`avg_logprob < -0.75` or `max_no_speech >= 0.40`) or long lists (`>= 4` terms). High-confidence single- or two-word intentional dictations remain unaffected.

### 1.3 URL & Subdomain Ghost Filter (`detect_hallucination_loop`)
- Detects known Whisper hallucination domains (`amara.org`, `amazonaws.com`, `googleapis.com`, `subtitles.*`, `youtu.be`).
- Rejects isolated URLs and multi-label random data subdomains (`([a-z0-9-]+\.){2,}<tld>`) when fewer than 2 non-URL content words remain or multiple subdomain tokens appear without domain-reference verbs (`open`, `visit`, `check`, `api`, `endpoint`, `deploy`, etc.).

---

## 2. SNR-Aware Studio Bypass & Continuous Noise Floor Tracking
**Module:** `app/audio/noise_suppressor.py`

- `should_bypass_denoise(audio)` evaluates 20 ms frame RMS percentiles (`90th` vs `10th` percentile) via `estimate_snr_db(audio)` regardless of whether a neural denoiser (`gtcrn_simple.onnx` / RNNoise) is loaded.
- Clean microphones (`SNR >= clean_snr_bypass_db` and `_noise_floor_rms < 0.006`) bypass both neural and spectral denoising to preserve unvoiced consonants (`/s/`, `/t/`, `/f/`).
- `process(...)` always runs `estimate_snr_db(conditioned)` on quiet frames so `_noise_floor_rms` adapts even when neural denoising executes.

---

## 3. QuickText, Custom Dictionary, Vocabulary Engine & AutoLearner
**Modules:** `app/config.py`, `app/transcription/universal_pipeline.py`, `app/vocabulary/vocab_engine.py`, `app/vocabulary/auto_learner.py`, `app/ui/settings_dialog.py`

### 3.1 QuickText Deleted-Default Persistence & Exact Triggering
- `ConfigManager.set_snippets` tracks removed `DEFAULT_SNIPPETS` triggers in `deleted_default_snippets`; `ConfigManager.get_snippets()` honors this exclusion list so deleted built-in snippets do not reappear.
- `VoiceTriggerExpander.expand_triggers` matches full trigger tokens (fuzzy `len >= 5` truncation fallback removed) to prevent accidental mid-sentence expansions on partial phrase matches.

### 3.2 Content-Hashed Vocabulary Regex Cache
- `VocabularyEngine._get_compiled_normalize_rules` keys its cache on `(self._version, content_signature)` across entry IDs, canonical terms, aliases, enablement, casing, and scopes, eliminating stale pattern reuse after in-place edits (`SettingsDialog._on_edit_vocab_term` also increments `_version`).

### 3.3 Bounded Phonetic Repair (`phonetic_repair_uncertain_terms`)
- Applies single-token consonant-skeleton repair (`phonetic_key`) ONLY when:
  1. The phonetic key maps unambiguously (`1-to-1`) to an enabled, in-scope canonical term.
  2. The initial letter matches (`low[0] == cand[0]`, or `c/k`, `f/p` phonetic equivalents).
  3. Character length delta `<= 2`.
  4. `difflib.SequenceMatcher` ratio `>= 0.72` (unscoped) or `>= 0.62` (for ASR-flagged uncertain tokens).

### 3.4 Fragment-Safe Passive Auto-Learning (`AutoLearner.evaluate_correction`)
- Rejects partial suffix noise where `< 3` replacement characters are typed unless it is an exact-width `1–2` character typo swap (`cut == len(new_word) <= 2` with similarity `>= 0.80`), preventing truncated fragments (e.g., `programmab`) from entering the dictionary or vocabulary.

---

## 4. Grammar, 12-Tense Agreement, Compound Backtracking & JSON Polish Guard
**Modules:** `app/intelligence/ai_polish_brain.py`, `app/transformation/gemini_transform_service.py`

### 4.1 Compound Self-Correction & Grammar Consistency
- `AIPolishBrain._get_correction_pats()["pat_time_gen"]` makes trailing `a.m./p.m./o'clock` optional on the replacement time so 24h/plain numeric overrides (`"at 2:00 or actually 3:00 tomorrow"` -> `"at 3:00 tomorrow"`) resolve cleanly, while standalone `"no"` or `"actually"` in ordinary prose never triggers deletion.
- `AIPolishBrain._get_grammar_rules()` adds deterministic rules for 3rd-person singular auxiliaries (`he/she/it do not` -> `does not`, `haven't` -> `hasn't`), subjunctive (`If I/he/she was you` -> `were you`), sentence-initial wh-question inversion (`Why you are not ...?` -> `Why aren't you ...?`), and `go/went to office` -> `to the office`.

### 4.2 Resilient Structured LLM Polish (`GeminiTransformService.polish_strict_verbatim`)
- Extracted shared helper `_parse_strict_polish_response(raw_text, detect_uncertain)` handling markdown fences, leading commentary, `"cleaned_text"` or `"corrected_text"`, and `json.loads(..., strict=False)`.
- Applied across BOTH single-chunk AND `> 1200`-character parallel chunk paths so raw JSON envelopes never leak into final transcripts, falling back to offline deterministic polish on malformed JSON.
