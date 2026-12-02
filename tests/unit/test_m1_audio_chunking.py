"""
Unit tests for Milestone M1: Audio Capture, VAD, Noise Suppression, Chunker, and Context Reconciler.
"""
import io
import os
import sys
import time
import wave
import shutil
import tempfile
import threading
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio_recorder import AudioRecorder, apply_dsp_filters
from app.audio.noise_suppressor import NoiseSuppressor
from app.transcription.chunker import (
    get_audio_info,
    divide_into_dynamic_chunks,
    split_at_silence_boundaries,
    merge_overlapping_transcripts,
    detect_hallucination_loop,
)
from app.transcription.context_reconciler import (
    CumulativeContextReconciler,
    SentenceContinuityTracker,
)


def _make_pcm_wav(samples_f32: np.ndarray, sr: int = 16000, channels: int = 1, sampwidth: int = 2) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sr)
        clipped = np.clip(samples_f32, -1.0, 1.0)
        if sampwidth == 1:
            data = np.clip((clipped * 127.0) + 128.0, 0, 255).astype(np.uint8)
        elif sampwidth == 2:
            data = (clipped * 32767.0).astype(np.int16)
        else:
            data = (clipped * 2147483647.0).astype(np.int32)
        wf.writeframes(data.tobytes())
    return bio.getvalue()


def _load_clip_60s_f32() -> np.ndarray:
    clip_path = PROJECT_ROOT / "tests" / "audio_synthetic" / "clip_60s.wav"
    with wave.open(str(clip_path), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


class TestStreamingChunkingAndCursor(unittest.TestCase):
    def test_streaming_emits_before_25s_on_real_speech(self):
        samples = _load_clip_60s_f32()
        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True

        block_size = 512
        first_emit_sec = None
        emitted_count = 0
        for i in range(0, min(len(samples), 16000 * 12), block_size):
            blk = samples[i : i + block_size]
            with rec._buffer_lock:
                rec._accumulated_16k_samples.append(blk)
            chunk = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
            if chunk is not None:
                emitted_count += 1
                if first_emit_sec is None:
                    first_emit_sec = (i + len(blk)) / 16000.0

        self.assertIsNotNone(first_emit_sec, "Streaming must emit before 25s freeze")
        self.assertLess(first_emit_sec, 6.0, f"First chunk took too long: {first_emit_sec:.2f}s")
        self.assertGreaterEqual(emitted_count, 2)

    def test_no_mid_word_cut_before_max_sec_when_continuous(self):
        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True
        sr = 16000
        # 2.4s of continuous high-energy speech-like tone (no pause between min_sec=2.0 and max_sec=3.2)
        t = np.linspace(0, 2.4, int(sr * 2.4), endpoint=False)
        continuous = (0.3 * np.sin(2 * np.pi * 320 * t)).astype(np.float32)
        with rec._buffer_lock:
            rec._accumulated_16k_samples = [continuous]

        self.assertIsNone(
            rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4),
            "Continuous speech without pause must not cut mid-word before max_sec",
        )

        # Now add 0.25s pause -> pause-aligned split should emit immediately
        pause = np.zeros(int(sr * 0.25), dtype=np.float32)
        with rec._buffer_lock:
            rec._accumulated_16k_samples.append(pause)
        chunk = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNotNone(chunk)
        dur, _, _, _ = get_audio_info(chunk)
        self.assertGreaterEqual(dur, 2.0)
        self.assertLessEqual(dur, 3.2)

    def test_o1_cursor_scaling_10min_buffer(self):
        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True

        # 10 minutes = 600s = 9,600,000 samples across 18,750 blocks of 512 samples
        # Use stationary 0.2 DC/tone blocks so _check_speech_vad passes fast without needing 10m WAV file
        block = np.ones(512, dtype=np.float32) * 0.2
        num_blocks = 18750

        t0 = time.perf_counter()
        chunks = 0
        t_mid = None
        for idx in range(num_blocks):
            with rec._buffer_lock:
                rec._accumulated_16k_samples.append(block)
            if rec.get_next_streaming_chunk(min_sec=2.5, max_sec=3.2, overlap_sec=0.4) is not None:
                chunks += 1
            if idx == (num_blocks // 2) - 1:
                t_mid = time.perf_counter()
        elapsed = time.perf_counter() - t0
        half1 = t_mid - t0
        half2 = (t0 + elapsed) - t_mid

        self.assertGreater(chunks, 150)
        self.assertLess(elapsed, 15.0, f"10-min O(1) cursor streaming took {elapsed:.2f}s")
        self.assertLess(half2 / max(half1, 1e-4), 1.6, f"Non-O(1) scaling detected: half1={half1:.2f}s, half2={half2:.2f}s")

        # Tail aligns strictly with _last_chunk_sample_offset
        expected_tail_samples = (num_blocks * 512) - rec._last_chunk_sample_offset
        tail = rec.get_tail_chunk(min_sec=0.05)
        if expected_tail_samples >= int(0.05 * 16000):
            self.assertIsNotNone(tail)
            _, _, _, nf = get_audio_info(tail)
            self.assertEqual(nf, expected_tail_samples)

    def test_rolling_chunk_respects_max_sec_empty_guard_and_sync(self):
        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True
        speech = _load_clip_60s_f32()[: 16000 * 12]  # 12 seconds
        with rec._buffer_lock:
            rec._accumulated_16k_samples = [speech]

        chunk = rec.get_rolling_chunk(min_sec=5.0, max_sec=8.0)
        self.assertIsNotNone(chunk)
        dur, _, _, _ = get_audio_info(chunk)
        self.assertAlmostEqual(dur, 8.0, delta=0.05)

        # Remaining is 4.0s (< min_sec=5.0): must return None without ValueError
        self.assertIsNone(rec.get_rolling_chunk(min_sec=5.0, max_sec=8.0))

        # Tail must return the remaining ~4.0s without duplicating the 8.0s
        tail = rec.get_tail_chunk(min_sec=0.2)
        self.assertIsNotNone(tail)
        tail_dur, _, _, _ = get_audio_info(tail)
        self.assertAlmostEqual(tail_dur, 4.0, delta=0.05)

    def test_direct_buffer_mutation_sync_pair24(self):
        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True
        with rec._buffer_lock:
            rec._accumulated_16k_samples = [np.ones(16000, dtype=np.float32) * 0.1]
            rec._last_chunk_sample_offset = 8000
        tail = rec.get_tail_chunk(min_sec=0.2)
        self.assertIsNotNone(tail)
        self.assertGreater(len(tail), 16000)


class TestVadZeroSilenceAndSafetyCap(unittest.TestCase):
    def test_zero_silence_guarantee_zeros_and_broadband_noise(self):
        rng = np.random.default_rng(42)
        for label, signal in [
            ("zeros", np.zeros(32000, dtype=np.float32)),
            ("ambient_noise_002", rng.normal(0.0, 0.002, 32000).astype(np.float32)),
            ("loud_white_noise_008", rng.normal(0.0, 0.08, 32000).astype(np.float32)),
        ]:
            with self.subTest(signal=label):
                rec = AudioRecorder(enable_dsp=False)
                rec.is_recording = True
                rec.start_time = time.time() - 2.0
                with rec._buffer_lock:
                    rec._accumulated_16k_samples = [signal]
                self.assertIsNone(rec.get_next_streaming_chunk(min_sec=0.5, max_sec=1.5))
                self.assertIsNone(rec.get_tail_chunk(min_sec=0.2))
                path, wav_b, dur, cnt, rms = rec.stop_recording()
                self.assertEqual((path, wav_b, dur, cnt, rms), ("", b"", 0.0, 0, 0.0))

    def test_quiet_speech_preserved_by_calibrated_vad(self):
        speech = _load_clip_60s_f32()[: 16000 * 4]
        curr_rms = float(np.sqrt(np.mean(speech ** 2) + 1e-9))
        quiet_speech = (speech * (0.005 / curr_rms)).astype(np.float32)

        rec = AudioRecorder(enable_dsp=False)
        rec.is_recording = True
        rec.start_time = time.time() - 4.0
        with rec._buffer_lock:
            rec._accumulated_16k_samples = [quiet_speech]

        _, wav_b, dur, cnt, _ = rec.stop_recording()
        self.assertGreater(len(wav_b), 1000)
        self.assertGreater(cnt, 3200)
        self.assertGreater(dur, 0.2)

    def test_safety_cap_fires_once_and_self_join_safe(self):
        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)
        calls = []
        stop_result_holder = []

        rec = AudioRecorder(enable_dsp=False)
        rec.SAFETY_CAP_SECONDS = 0.5
        rec.device_sample_rate = 16000

        def _on_cap():
            calls.append(time.time())
            # Synchronous stop_recording from inside _writer_worker must NOT raise self-join RuntimeError
            stop_result_holder.append(rec.stop_recording())

        rec.on_safety_cap = _on_cap
        rec.is_recording = True
        rec.start_time = time.time()
        rec._stop_event.clear()
        rec._writer_thread = threading.Thread(target=rec._writer_worker, daemon=True)
        rec._writer_thread.start()

        tone_chunk = (np.ones((6400, 1), dtype=np.float32) * 0.2)  # 0.4s each -> 3 chunks = 1.2s
        for _ in range(3):
            rec._raw_queue.put(tone_chunk)
            time.sleep(0.05)

        rec._writer_thread.join(timeout=2.0)
        self.assertEqual(len(calls), 1, f"on_safety_cap must fire exactly once, fired {len(calls)} times")
        self.assertEqual(len(stop_result_holder), 1)
        _, wav_b, dur, cnt, _ = stop_result_holder[0]
        self.assertGreater(len(wav_b), 1000)
        self.assertGreater(cnt, 0)
        self.assertGreater(dur, 0.3)

    def test_disk_spooling_over_30s_prunes_ram_and_reads_back(self):
        temp_dir = Path(tempfile.mkdtemp(prefix="gf_m1_spool_"))
        try:
            with patch("app.audio_recorder.get_recordings_dir", return_value=temp_dir):
                rec = AudioRecorder(enable_dsp=False)
                rec.device_sample_rate = 16000
                rec.is_recording = True
                rec.start_time = time.time()
                rec._stop_event.clear()
                rec._writer_thread = threading.Thread(target=rec._writer_worker, daemon=True)
                rec._writer_thread.start()

                # Feed 34s of 1s stationary chunks while consuming streaming chunks
                chunk = np.ones((16000, 1), dtype=np.float32) * 0.15
                emitted = 0
                for _ in range(34):
                    rec._raw_queue.put(chunk)
                    time.sleep(0.015)
                    if rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.0, overlap_sec=0.3) is not None:
                        emitted += 1

                # Wait for writer queue to drain
                t_wait = time.time()
                while not rec._raw_queue.empty() and time.time() - t_wait < 2.0:
                    time.sleep(0.01)
                time.sleep(0.05)

                self.assertGreater(emitted, 5)
                self.assertGreater(rec._pruned_16k_samples, 0, "RAM chunks must be pruned after >30s disk rollover")
                self.assertLess(len(rec._accumulated_16k_samples), 10)
                self.assertEqual(len(rec._ordered_frames), 0, "_ordered_frames must stay empty when callback is None")

                wav_path, wav_bytes, dur, cnt, _ = rec.stop_recording()
                self.assertTrue(wav_path and os.path.exists(wav_path))
                self.assertGreater(len(wav_bytes), 1000)
                self.assertGreater(dur, 30.0)
                self.assertGreater(cnt, 30 * 16000)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_noise_suppressor_soft_gate_no_overflow(self):
        ns = NoiseSuppressor(sample_rate=16000)
        extreme = np.array([1e6, -1e6, 0.0, 1e-9, 0.25, -0.25] * 64, dtype=np.float32)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)
            out = ns.apply_soft_noise_gate(extreme)
        overflow_warnings = [w for w in caught if "overflow" in str(w.message).lower()]
        self.assertEqual(overflow_warnings, [])
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertEqual(out.dtype, np.float32)


class TestDetectHallucinationLoop(unittest.TestCase):
    def test_normal_2min_speech_with_repeated_3grams_not_flagged(self):
        sentences = [
            "In the morning we reviewed the architecture for the audio pipeline.",
            "We need to make sure every recording stays responsive on CPU.",
            "At the end of the sprint we tested long dictations carefully.",
            "In the morning the team also verified memory behavior under load.",
            "We need to keep latency low without sacrificing transcription quality.",
            "At the end of the day natural phrases appear multiple times in speech.",
        ] * 5  # ~320 words, realistic 2-min speech with repeated 3-grams
        transcript = " ".join(sentences)
        self.assertGreater(len(transcript.split()), 280)
        self.assertFalse(detect_hallucination_loop(transcript))

    def test_short_normal_thank_you_and_watching_not_flagged(self):
        self.assertFalse(detect_hallucination_loop("Thank you for sending the file."))
        self.assertFalse(detect_hallucination_loop("I will be watching!"))
        self.assertFalse(detect_hallucination_loop("Go ahead, go ahead."))

    def test_youtube_subtitle_ghosts_caught(self):
        self.assertTrue(detect_hallucination_loop("thank you for watching"))
        self.assertTrue(detect_hallucination_loop("please subscribe to the channel"))
        self.assertTrue(detect_hallucination_loop("subtitles by amara.org"))

    def test_single_token_stalls_caught(self):
        self.assertTrue(detect_hallucination_loop("you you you"))
        self.assertTrue(detect_hallucination_loop(" ".join(["Beep"] * 16)))
        self.assertTrue(detect_hallucination_loop("Okay here we go the the the the"))

    def test_consecutive_ngram_loops_caught(self):
        self.assertTrue(detect_hallucination_loop("i think i think i think"))
        self.assertTrue(detect_hallucination_loop("in the morning in the morning in the morning"))
        self.assertTrue(detect_hallucination_loop("please subscribe to the channel " * 3))
        self.assertTrue(detect_hallucination_loop("we can do this " * 3))

    def test_noisy_low_diversity_30token_window_and_high_density_caught(self):
        noisy_loop = " ".join(["and the a is"] * 8)  # 32 tokens, 4 unique
        self.assertTrue(detect_hallucination_loop(noisy_loop))
        high_density = "we need to x we need to y we need to z we need to w we need to"
        self.assertTrue(detect_hallucination_loop(high_density))

    def test_empty_and_whitespace(self):
        self.assertFalse(detect_hallucination_loop(""))
        self.assertFalse(detect_hallucination_loop("    \t\n  "))


class TestAudioChunker(unittest.TestCase):
    def test_get_audio_info_valid_empty_corrupt(self):
        wav = _make_pcm_wav(np.zeros(16000, dtype=np.float32), sr=16000)
        dur, fr, nc, nf = get_audio_info(wav)
        self.assertAlmostEqual(dur, 1.0, places=3)
        self.assertEqual((fr, nc, nf), (16000, 1, 16000))

        self.assertEqual(get_audio_info(b""), (0.0, 0, 0, 0))
        self.assertEqual(get_audio_info(b"RIFF1234"), (0.0, 0, 0, 0))
        self.assertEqual(get_audio_info(b"NOT_A_WAV" * 20), (0.0, 0, 0, 0))

    def test_divide_into_dynamic_chunks_bounds_and_overlap(self):
        sr = 16000
        t = np.linspace(0, 15.0, sr * 15, endpoint=False)
        audio = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        for sec in (2.3, 4.9, 7.5, 10.1, 12.7):
            audio[int(sec * sr) : int((sec + 0.3) * sr)] = 0.0
        wav = _make_pcm_wav(audio, sr=sr)

        chunks = divide_into_dynamic_chunks(wav, chunk_sec=2.5, overlap_sec=0.4)
        self.assertGreaterEqual(len(chunks), 5)
        for idx, (s, e, c_wav) in enumerate(chunks):
            self.assertLessEqual(e - s, 3.01, f"Chunk {idx} exceeded 3.0s")
            c_dur, _, _, _ = get_audio_info(c_wav)
            self.assertGreater(c_dur, 0.1)
            if idx > 0:
                self.assertLess(s, chunks[idx - 1][1], "Consecutive chunks must overlap")
        self.assertAlmostEqual(chunks[-1][1], 15.0, delta=0.05)

    def test_split_at_silence_boundaries_centered_in_pause_valley(self):
        sr = 16000
        t = np.linspace(0, 32.0, sr * 32, endpoint=False)
        audio = (0.25 * np.sin(2 * np.pi * 350 * t)).astype(np.float32)
        audio[int(14.5 * sr) : int(15.5 * sr)] = 0.0  # 1.0s silence valley centered at 15.0s
        wav = _make_pcm_wav(audio, sr=sr)

        chunks = split_at_silence_boundaries(wav, max_chunk_sec=20.0, min_chunk_sec=12.0, overlap_sec=1.5)
        self.assertGreaterEqual(len(chunks), 2)
        first_end = chunks[0][1]
        self.assertGreaterEqual(first_end, 14.8)
        self.assertLessEqual(first_end, 15.2)

    def test_split_at_silence_boundaries_short_silent_8bit_and_extreme_params(self):
        self.assertEqual(split_at_silence_boundaries(b""), [])
        short_wav = _make_pcm_wav(np.ones(8000, dtype=np.float32) * 0.1, sr=16000)
        single = split_at_silence_boundaries(short_wav, max_chunk_sec=10.0)
        self.assertEqual(len(single), 1)
        self.assertAlmostEqual(single[0][1], 0.5, places=2)

        # Pure silence splits cleanly without crashing
        silent_wav = _make_pcm_wav(np.zeros(16000 * 6, dtype=np.float32), sr=16000)
        sil_chunks = split_at_silence_boundaries(silent_wav, max_chunk_sec=2.0, min_chunk_sec=1.0, overlap_sec=0.2)
        self.assertGreaterEqual(len(sil_chunks), 3)

        # Inverted/extreme min_chunk_sec >= max_chunk_sec and huge overlap_sec must terminate safely
        ext_chunks = split_at_silence_boundaries(silent_wav, max_chunk_sec=2.0, min_chunk_sec=5.0, overlap_sec=10.0)
        self.assertGreaterEqual(len(ext_chunks), 3)

        # 8-bit unsigned WAV support (sampwidth=1)
        t8 = np.linspace(0, 5.0, 16000 * 5, endpoint=False)
        audio8 = (0.3 * np.sin(2 * np.pi * 400 * t8)).astype(np.float32)
        audio8[int(2.2 * 16000) : int(2.6 * 16000)] = 0.0
        wav8 = _make_pcm_wav(audio8, sr=16000, sampwidth=1)
        chunks8 = split_at_silence_boundaries(wav8, max_chunk_sec=3.0, min_chunk_sec=1.5, overlap_sec=0.3)
        self.assertGreaterEqual(len(chunks8), 2)

    def test_merge_overlapping_transcripts_edge_cases(self):
        self.assertEqual(merge_overlapping_transcripts([]), "")
        self.assertEqual(merge_overlapping_transcripts([""]), "")
        self.assertEqual(merge_overlapping_transcripts([None]), "")
        self.assertEqual(merge_overlapping_transcripts(["", "  ", "hello world"]), "Hello world.")
        merged = merge_overlapping_transcripts(["Alpha bravo charlie.", "Delta echo foxtrot."])
        self.assertEqual(merged, "Alpha bravo charlie. Delta echo foxtrot.")


class TestCumulativeContextReconcilerAndContinuity(unittest.TestCase):
    def test_language_none_multilingual_safety(self):
        for lang in (None, "", "hi", "en", "en-US"):
            with self.subTest(language=lang):
                rec = CumulativeContextReconciler()
                rec.add_chunk(0, "First point is accuracy", language=lang)
                rec.add_chunk(1, "Second point is low latency.", language=lang)
                out = rec.finalize(language=lang)
                self.assertIn("accuracy", out.lower())
                self.assertIn("low latency", out.lower())
                if lang in ("en", "en-US"):
                    self.assertIn("•", out)
                else:
                    self.assertNotIn("•", out)

    def test_out_of_order_and_duplicate_chunk_ids(self):
        rec = CumulativeContextReconciler()
        rec.add_chunk(0, "First sentence.")
        rec.add_chunk(2, "Third sentence.")
        rec.add_chunk(1, "Second sentence.")
        # Duplicate identical chunk_id + raw_text is idempotent
        rec.add_chunk(1, "Second sentence.")
        final = rec.finalize()
        self.assertEqual(final, "First sentence. Second sentence. Third sentence.")

    def test_concurrent_add_chunk_thread_safety(self):
        rec = CumulativeContextReconciler()

        def _worker(idx: int):
            rec.add_chunk(idx, f"Segment number {idx} completed.")
            return rec.get_context_prompt_for_model(max_words=10)

        with ThreadPoolExecutor(max_workers=6) as pool:
            prompts = list(pool.map(_worker, range(24)))

        self.assertEqual(len(prompts), 24)
        final = rec.finalize()
        for idx in range(24):
            self.assertIn(f"number {idx}", final)

    def test_word_suffix_not_dropped(self):
        rec = CumulativeContextReconciler()
        rec.add_chunk(1, "She is walking")
        rec.add_chunk(2, "King.")
        self.assertIn("king.", rec.cumulative_text.lower())

        rec2 = CumulativeContextReconciler()
        rec2.add_chunk(1, "She is walking.")
        rec2.add_chunk(2, "King.")
        self.assertEqual(rec2.cumulative_text, "She is walking. King.")

    def test_quick_text_urls_paths_and_acronyms_preserved(self):
        rec = CumulativeContextReconciler()
        rec.add_chunk(1, "Check GitHub: https://github.com/sriniwas")
        rec.add_chunk(2, r"and Next.JS docs at C:\Users\dev and foo::bar.")
        final = rec.finalize()
        self.assertIn("https://github.com/sriniwas", final)
        self.assertIn("Next.JS", final)
        self.assertIn(r"C:\Users\dev", final)
        self.assertIn("foo::bar", final)

    def test_empty_and_whitespace_chunks_ignored(self):
        rec = CumulativeContextReconciler()
        rec.add_chunk(0, "Start here")
        rec.add_chunk(1, "")
        rec.add_chunk(2, "   \t\n ")
        rec.add_chunk(3, "and finish cleanly.")
        self.assertEqual(rec.finalize(), "Start here and finish cleanly.")

    def test_sentence_continuity_tracker_parenthetical_and_open_markers(self):
        self.assertEqual(SentenceContinuityTracker.is_clause_open("We deployed and"), (True, "and"))
        self.assertEqual(SentenceContinuityTracker.is_clause_open("Data from"), (True, "from"))
        self.assertEqual(SentenceContinuityTracker.is_clause_open("Groq vs."), (True, "abbrev"))
        self.assertEqual(SentenceContinuityTracker.is_clause_open("(confirmed.)"), (False, ""))
        self.assertEqual(SentenceContinuityTracker.is_clause_open("(done!)"), (False, ""))
        self.assertEqual(SentenceContinuityTracker.is_clause_open("(really?)"), (False, ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
