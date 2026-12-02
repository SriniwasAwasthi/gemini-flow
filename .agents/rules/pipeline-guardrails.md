---
trigger: model_decision
description: "Persistent architectural guardrails for streaming chunking, Quick Text token shielding, fast-fail vs failover routing, and zero-bypass fallback isolation."
---

# Pipeline Guardrails & Latency Invariants

## 1. Always Stream from t=0; Never Accumulate Monolithic Audio
- Emit streaming chunks on natural pause boundaries starting from $t = 2.5\text{s}$ (`min_sec=2.0s`, `max_sec=3.2s`, `interval=0.30s`).
- Accumulate stable committed text in `CumulativeContextReconciler`.
- Never impose artificial freeze gates (e.g. `if current_dur < 25.0: return None`) or unconditional double-pass CPU transcription on audio $> 60\text{s}$ when Strategy A already achieved full coverage.
- Enforce `SAFETY_CAP_SECONDS = 600.0` (`max_recording_seconds = 600`, 10 minutes) for memory safety and Whisper acoustic window stability.

## 2. Token Shielding for Quick Text Snippets
- Expand Quick Text triggers *before* general custom dictionary substitutions so dictionary replacements cannot mutate snippet trigger phrases.
- Support both `"text"` and `"content"` snippet schemas, and merge both `"dictionary"` and `"custom_dictionary"` entries.
- When passing text to Tier-2 LLM polish, shield expanded snippet bodies with sentinel placeholders (`__SNIPPET_PLACEHOLDER_<idx>__`) and restore the original snippet contents verbatim afterward.

## 3. Fast-Fail vs Resilient Failover Protocol
- **Fast-Fail on Auth**: HTTP 400 (`API_KEY_INVALID`), 401, and 403 on cloud models MUST fast-fail immediately to `offline-whisper` without retrying secondary cloud models with the same invalid credentials.
- **Failover on Quota / Transient Errors**: HTTP 429 or 503 MUST attempt cloud failover to the secondary cloud model before rescuing via offline Whisper.
- **Metadata Contract**: Every fallback path MUST set `transcript.metadata["fallback_occurred"] = True` and `transcript.metadata["requested_model"] = requested_model`.

## 4. Zero-Bypass Error Isolation
- Wrap Tier-2 and Tier-3 transformations in isolated fallback handlers so LLM network timeouts or parsing errors never lose the Tier-1 transcript.
- Always route rescued or fallback transcripts through `UniversalPipeline.process` with configured snippets, custom dictionary, and vocabulary so user formatting is never bypassed.
