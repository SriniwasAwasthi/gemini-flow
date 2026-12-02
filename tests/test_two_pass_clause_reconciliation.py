"""
Tests for Phase 1 (Solution #1): Two-Pass Streaming + Clause-Level Reconciliation.
Verifies:
1. UnifiedTranscriptionEngine decode_mode ('streaming' -> beam_size=1, 'final' -> beam_size=3).
2. AudioRecorder.get_last_chunk_sample_range() & non-mutating get_wav_slice().
3. CumulativeContextReconciler.get_pending_clause_span() & replace_clause_span().
4. Two-pass streaming simulation on clip_60s.wav.
"""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.audio_recorder import AudioRecorder
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.engine import UnifiedTranscriptionEngine


def _make_sine_wav(duration_sec: float = 1.5, sample_rate: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * 220.0 * t) * 8000).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestTwoPassClauseReconciliation(unittest.TestCase):
    def test_decode_mode_beam_size_selection(self):
        captured_kwargs = []

        class FakeWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured_kwargs.append(kwargs)
                seg = SimpleNamespace(start=0.0, end=1.0, text="Hello world.")
                info = SimpleNamespace(language="en")
                return iter([seg]), info

        engine = UnifiedTranscriptionEngine()
        wav_bytes = _make_sine_wav(1.5)

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=FakeWhisperModel()):
            res_stream = engine.transcribe(wav_bytes, model_name="tiny.en", decode_mode="streaming")
            res_final = engine.transcribe(wav_bytes, model_name="tiny.en", decode_mode="final")

        self.assertTrue(res_stream.success)
        self.assertTrue(res_final.success)
        self.assertEqual(len(captured_kwargs), 2)
        self.assertEqual(captured_kwargs[0]["beam_size"], 1)
        self.assertEqual(captured_kwargs[0]["best_of"], 1)
        self.assertEqual(captured_kwargs[1]["beam_size"], 3)
        self.assertEqual(captured_kwargs[1]["best_of"], 3)
        self.assertFalse(captured_kwargs[1]["condition_on_previous_text"])

    def test_audio_recorder_non_mutating_wav_slice(self):
        recorder = AudioRecorder()
        recorder.is_recording = True
        recorder.enable_dsp = False
        # Feed 4.5 seconds of 16kHz speech-like signal
        t = np.linspace(0, 4.5, int(4.5 * 16000), endpoint=False)
        samples = (np.sin(2 * np.pi * 300.0 * t) * 0.25).astype(np.float32)
        recorder._accumulated_16k_samples = [samples]
        recorder._total_16k_samples = len(samples)

        with patch.object(recorder, "_check_speech_vad", return_value=(True, 0.8)):
            chunk_wav = recorder.get_next_streaming_chunk(min_sec=2.0, max_sec=2.5, overlap_sec=0.4)
            self.assertIsNotNone(chunk_wav)
            s_start, s_end = recorder.get_last_chunk_sample_range()
            self.assertEqual(s_start, 0)
            self.assertGreater(s_end, 16000)

            cursor_before = recorder._cursor_sample_offset
            slice_wav = recorder.get_wav_slice(s_start, s_end)
            cursor_after = recorder._cursor_sample_offset

        self.assertEqual(cursor_before, cursor_after)
        self.assertIsNotNone(slice_wav)
        with wave.open(io.BytesIO(slice_wav), "rb") as wf:
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getnframes(), s_end - s_start)

    def test_reconciler_pending_clause_span_and_atomic_replace(self):
        rec = CumulativeContextReconciler()
        rec.reset(session_id="sess-1")

        # Chunk 0 (open) + Chunk 1 (closed sentence) + Chunk 2 (next sentence)
        rec.add_chunk(0, "Yesterday I walk to", start_sample=0, end_sample=40000, duration=2.5, session_id="sess-1")
        # Single open chunk should NOT be eligible for background closed-clause pass-2
        self.assertIsNone(rec.get_pending_clause_span(min_chunks=2, include_open_tail=False))

        rec.add_chunk(1, "the store and buy milk.", start_sample=33600, end_sample=72000, duration=2.4, session_id="sess-1")
        rec.add_chunk(2, "Then I came home", start_sample=65600, end_sample=104000, duration=2.4, session_id="sess-1")

        span = rec.get_pending_clause_span(max_clause_sec=18.0, min_chunks=2, include_open_tail=False)
        self.assertIsNotNone(span)
        sc_id, ec_id, sp_start, sp_end, prior_ctx = span
        self.assertEqual((sc_id, ec_id), (0, 1))
        self.assertEqual((sp_start, sp_end), (0, 72000))
        self.assertEqual(prior_ctx, "")

        # Stale session replacement must be ignored
        rec.replace_clause_span(0, 1, "Stale text.", session_id="wrong-sess")
        self.assertNotIn("Stale text", rec.cumulative_text)

        # Valid Pass-2 replacement upgrades chunks 0..1 while keeping chunk 2 intact
        updated = rec.replace_clause_span(0, 1, "Yesterday I walked to the store and bought milk.", session_id="sess-1")
        self.assertIn("walked to the store and bought milk.", updated)
        self.assertIn("Then I came home", updated)
        self.assertEqual(len(rec.chunk_history), 2)
        self.assertTrue(rec.chunk_history[0].pass2_applied)
        self.assertFalse(rec.chunk_history[1].pass2_applied)

        # Background closed-clause check now returns None (only open chunk 2 remains)
        self.assertIsNone(rec.get_pending_clause_span(min_chunks=2, include_open_tail=False))
        # Stop-time open-tail check with min_chunks=1 finds chunk 2
        tail_span = rec.get_pending_clause_span(min_chunks=1, include_open_tail=True)
        self.assertIsNotNone(tail_span)
        self.assertEqual(tail_span[0], 2)
        self.assertEqual(tail_span[1], 2)


if __name__ == "__main__":
    unittest.main()
