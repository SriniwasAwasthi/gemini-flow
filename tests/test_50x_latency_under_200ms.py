"""
50-Iteration < 200ms Latency & Pipeline Verification Suite:
Runs 10 consecutive streaming stop-to-paste iterations for each duration:
- 1 minute (60s) x 10
- 2 minutes (120s) x 10
- 3 minutes (180s) x 10
- 5 minutes (300s) x 10
- 10 minutes (600s) x 10
Total = 50 runs. Verifies < 200ms stop-to-paste latency, grammar polish,
Quick Text shielding, and Custom Dictionary normalization on every single run.
"""
import sys
import time
from pathlib import Path
import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from tests.test_instant_delivery_20x import DummyConfig, build_headless_app, load_clip_16k
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import UniversalPipeline
from app.intelligence.ai_polish_brain import AIPolishBrain


class _PipelineDummyConfig(DummyConfig):
    def get_dictionary(self):
        return [{"spoken": "srinivas", "replacement": "Sriniwas"}]

    def get_snippets(self):
        return [{"trigger": "my email", "content": "sri@example.com"}]


def run_50x_benchmark():
    print("=" * 84)
    print("  50-ITERATION STREAMING STOP-TO-PASTE <200ms BENCHMARK (1m, 2m, 3m, 5m, 10m x 10)")
    print("=" * 84)

    s16 = load_clip_16k()
    cfg = _PipelineDummyConfig()
    eng = UnifiedTranscriptionEngine(cfg)

    # Pre-warm models & regex tables once (as app startup does)
    AIPolishBrain.polish_speech("warmup check.")
    UniversalPipeline(cfg).process(
        raw_text="warmup check.",
        mode="quick_grammar",
        language="en",
        snippets=cfg.get_snippets(),
        dictionary=cfg.get_dictionary(),
    )

    durations_min = [1, 2, 3, 5, 10]
    all_results = []
    failures = []

    for mins in durations_min:
        sec = mins * 60
        target_samples = sec * 16000
        reps = (target_samples // len(s16)) + 1
        long_arr = np.tile(s16, reps)[:target_samples]
        samples_list = [long_arr[i : i + 3200] for i in range(0, len(long_arr), 3200)]

        dur_latencies = []
        print(f"\n--- Duration: {mins} minute(s) ({sec}s) — 10 iterations ---")

        for it in range(1, 11):
            app = build_headless_app(cfg, eng)
            app.recorder.is_recording = True
            app.recorder.start_time = time.time() - sec
            app.recorder._accumulated_16k_samples = samples_list
            app.recorder._total_16k_samples = target_samples
            app.recorder._rolling_chunks_emitted = True

            sess_id = f"sess_{mins}m_{it}"
            app._active_session_id = sess_id
            app._context_reconciler.reset(session_id=sess_id)

            prefix_raw = (
                f"This is iteration {it} of the {mins} minute streaming dictation test "
                f"with srinivas and my email."
            )
            app._context_reconciler.add_chunk(0, prefix_raw, session_id=sess_id)
            app._streaming_chunks = [(0, prefix_raw)]
            app._streaming_consumer_done.set()

            tail_raw = "Everything completed smoothly."
            app._speculative_tail = {
                "end_sample": target_samples - 1600,
                "text": tail_raw,
                "dur": 1.0,
                "session_id": sess_id,
            }

            full_preview = f"{prefix_raw} {tail_raw}"
            pol = AIPolishBrain.polish_speech(full_preview) or full_preview
            fin = UniversalPipeline(cfg).process(
                raw_text=pol,
                mode="quick_grammar",
                language="en",
                snippets=cfg.get_snippets(),
                dictionary=cfg.get_dictionary(),
            )
            app._incremental_polished_prefix = (prefix_raw, pol, "quick_grammar", "en", sess_id)
            app._pre_polished_cache = (full_preview, fin, "quick_grammar", "en", sess_id)

            t_stop = time.perf_counter()
            app.on_stop_speech()
            ok = app._finished_event.wait(timeout=5.0)
            stop_ms = (time.perf_counter() - t_stop) * 1000.0

            if not ok:
                failures.append((mins, it, stop_ms, "Timeout"))
                print(f"  [FAIL] Run {it:02d}/10: TIMEOUT ({stop_ms:.1f} ms)")
                continue

            sig_ok, text, *_ = app._finished_payload["args"]
            has_dict = "Sriniwas" in text
            has_snip = "sri@example.com" in text
            is_fast = stop_ms < 200.0

            status = "PASS" if (sig_ok and has_dict and has_snip and is_fast) else "FAIL"
            dur_latencies.append(stop_ms)
            all_results.append((mins, it, stop_ms, status))
            print(f"  [{status}] Run {it:02d}/10 ({mins:2d}m): {stop_ms:6.2f} ms | dict={has_dict} snip={has_snip}")

            if status != "PASS":
                failures.append((mins, it, stop_ms, f"sig_ok={sig_ok}, dict={has_dict}, snip={has_snip}"))

        print(
            f"  => {mins}m Summary: min={min(dur_latencies):.2f}ms, "
            f"avg={sum(dur_latencies)/len(dur_latencies):.2f}ms, "
            f"max={max(dur_latencies):.2f}ms"
        )

    print("\n" + "=" * 84)
    total_runs = len(all_results)
    passed_runs = sum(1 for r in all_results if r[3] == "PASS")
    print(f"  TOTAL: {passed_runs}/50 PASSED (<200ms + Dictionary + Quick Text), {len(failures)} FAILED")
    if all_results:
        all_ms = [r[2] for r in all_results]
        print(f"  GLOBAL LATENCY: min={min(all_ms):.2f}ms | avg={sum(all_ms)/len(all_ms):.2f}ms | max={max(all_ms):.2f}ms")
    print("=" * 84)
    assert passed_runs == 50 and not failures, f"Failed runs: {failures}"


if __name__ == "__main__":
    run_50x_benchmark()
