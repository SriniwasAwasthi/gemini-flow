"""
Acoustic Audio Chunker and Suffix-Prefix Transcript Merger.
Provides dynamic audio chunking (configurable 2.5s window, 0.4s overlap) and
overlap deduplication via longest common word-suffix/prefix matching.
"""
import io
import re
import wave
import logging
from collections import Counter
from typing import List, Tuple, Optional
import numpy as np

logger = logging.getLogger("GeminiFlow.Chunker")


def get_audio_info(wav_bytes: bytes) -> Tuple[float, int, int, int]:
    """Returns (duration_seconds, samplerate, channels, nframes)."""
    if not wav_bytes or not isinstance(wav_bytes, (bytes, bytearray, memoryview)) or len(wav_bytes) < 44:
        return 0.0, 0, 0, 0
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            fr = wf.getframerate()
            nc = wf.getnchannels()
            nf = wf.getnframes()
            dur = nf / float(fr) if fr > 0 else 0.0
            return dur, fr, nc, nf
    except (wave.Error, EOFError, TypeError, ValueError):
        return 0.0, 0, 0, 0


def divide_into_dynamic_chunks(
    wav_bytes: bytes,
    chunk_sec: float = 2.5,
    overlap_sec: float = 0.4
) -> List[Tuple[float, float, bytes]]:
    """
    Universally divides audio of ANY duration (10s, 30s, 1m, 2m, 5m, 10m, 20m+)
    into dynamic, silence-aligned chunks (default ~2.5s, hard max 3.0s) with boundary overlap (0.4s).
    Returns list of (start_sec, end_sec, chunk_wav_bytes).
    """
    capped_chunk_sec = min(max(1.2, float(chunk_sec)), 3.0)
    capped_overlap = max(0.0, min(float(overlap_sec), capped_chunk_sec * 0.25))
    min_chunk = max(1.0, capped_chunk_sec * 0.7)
    return split_at_silence_boundaries(
        wav_bytes,
        max_chunk_sec=capped_chunk_sec,
        min_chunk_sec=min_chunk,
        overlap_sec=capped_overlap
    )


def split_at_silence_boundaries(
    wav_bytes: bytes,
    max_chunk_sec: float = 25.0,
    min_chunk_sec: float = 12.0,
    overlap_sec: float = 1.5
) -> List[Tuple[float, float, bytes]]:
    """
    Splits audio into chunks of at most max_chunk_sec with overlap_sec at natural silence pauses.
    Returns list of (start_sec, end_sec, chunk_wav_bytes).
    """
    if not wav_bytes:
        return []
    if len(wav_bytes) < 44:
        return [(0.0, 0.0, wav_bytes)]

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            fr = wf.getframerate()
            nc = wf.getnchannels()
            sw = wf.getsampwidth()
            nf = wf.getnframes()
            pcm = wf.readframes(nf)
    except (wave.Error, EOFError, TypeError, ValueError):
        return [(0.0, 0.0, wav_bytes)]

    max_chunk_sec = max(0.5, float(max_chunk_sec))
    min_chunk_sec = min(max(0.1, float(min_chunk_sec)), max_chunk_sec * 0.9)
    overlap_sec = max(0.0, min(float(overlap_sec), min_chunk_sec * 0.5))

    frame_bytes = max(1, nc * sw)
    actual_frames = len(pcm) // frame_bytes
    total_frames = min(nf, actual_frames)
    total_sec = total_frames / float(fr) if fr > 0 else 0.0
    if total_sec <= max_chunk_sec or total_sec <= 0.0 or fr <= 0:
        return [(0.0, total_sec, wav_bytes)]

    pcm_trimmed = pcm[: total_frames * frame_bytes]
    if sw == 1:
        samples = np.frombuffer(pcm_trimmed, dtype=np.uint8).astype(np.float32) - 128.0
    elif sw == 2:
        samples = np.frombuffer(pcm_trimmed, dtype=np.int16).astype(np.float32)
    elif sw == 4:
        samples = np.frombuffer(pcm_trimmed, dtype=np.int32).astype(np.float32)
    elif sw == 3:
        raw_u8 = np.frombuffer(pcm_trimmed, dtype=np.uint8).reshape(-1, 3)
        vals = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int32) << 16)
        )
        vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
        samples = vals.astype(np.float32)
    else:
        samples = np.frombuffer(pcm_trimmed, dtype=np.int8).astype(np.float32)

    if nc > 1:
        samples = samples.reshape(-1, nc)[:, 0]

    chunks = []
    current_frame = 0
    block_size = max(1, int(0.05 * fr))  # 50ms energy block
    step_min = max(1, int(min_chunk_sec * 0.5 * fr))

    while current_frame < total_frames:
        remaining_frames = total_frames - current_frame
        remaining_sec = remaining_frames / float(fr)

        if remaining_sec <= max_chunk_sec:
            start_sec = current_frame / float(fr)
            end_sec = total_frames / float(fr)
            chunk_pcm = pcm_trimmed[current_frame * frame_bytes :]
            out_io = io.BytesIO()
            with wave.open(out_io, "wb") as out_wf:
                out_wf.setnchannels(nc)
                out_wf.setsampwidth(sw)
                out_wf.setframerate(fr)
                out_wf.writeframes(chunk_pcm)
            chunks.append((start_sec, end_sec, out_io.getvalue()))
            break

        # Search window for silence pause: [min_chunk_sec, max_chunk_sec]
        search_end_f = min(total_frames, current_frame + int(max_chunk_sec * fr))
        search_start_f = min(search_end_f, current_frame + int(min_chunk_sec * fr))
        search_samples = samples[search_start_f:search_end_f]

        split_frame = search_end_f
        if len(search_samples) > block_size * 2:
            num_blocks = len(search_samples) // block_size
            blocks = search_samples[: num_blocks * block_size].reshape(num_blocks, block_size)
            rms = np.sqrt(np.mean(blocks ** 2, axis=1) + 1e-9)
            ptp = float(np.ptp(rms))
            if ptp > 1e-4:
                best_block = int(np.argmin(rms))
                quiet_thresh = float(rms[best_block]) + 0.05 * ptp
                lo = best_block
                while lo > 0 and rms[lo - 1] <= quiet_thresh:
                    lo -= 1
                hi = best_block
                while hi + 1 < num_blocks and rms[hi + 1] <= quiet_thresh:
                    hi += 1
                mid_block = (lo + hi) // 2
                split_frame = search_start_f + mid_block * block_size + (block_size // 2)

        split_frame = min(total_frames, max(current_frame + step_min, split_frame))
        if total_frames - split_frame <= int(0.15 * fr):
            split_frame = total_frames

        start_sec = current_frame / float(fr)
        end_sec = split_frame / float(fr)

        chunk_pcm = pcm_trimmed[current_frame * frame_bytes : split_frame * frame_bytes]
        out_io = io.BytesIO()
        with wave.open(out_io, "wb") as out_wf:
            out_wf.setnchannels(nc)
            out_wf.setsampwidth(sw)
            out_wf.setframerate(fr)
            out_wf.writeframes(chunk_pcm)
        chunks.append((start_sec, end_sec, out_io.getvalue()))

        if split_frame >= total_frames:
            break

        # Advance with overlap: next start = split_frame - overlap_sec
        overlap_frames = int(overlap_sec * fr)
        current_frame = max(current_frame + step_min, split_frame - overlap_frames)

    return chunks


def merge_overlapping_transcripts(transcripts: List[str]) -> str:
    """
    Merges a list of transcripts from overlapping chunks by computing
    the longest common word-suffix/prefix match, removing duplicated overlap words,
    and reconciling boundary punctuation and clause conjunctions via ContextReconciler.
    """
    if not transcripts:
        return ""
    if len(transcripts) == 1:
        return (transcripts[0] or "").strip()

    try:
        from app.transcription.context_reconciler import CumulativeContextReconciler
        reconciler = CumulativeContextReconciler()
        for idx, t in enumerate(transcripts):
            reconciler.add_chunk(chunk_id=idx, raw_text=t or "")
        return reconciler.finalize()
    except Exception as ex:
        logger.debug(f"Context reconciler fallback note: {ex}")

    try:
        from app.transcription.universal_pipeline import OverlapDuplicateResolver
        return OverlapDuplicateResolver.merge_transcripts([t or "" for t in transcripts])
    except Exception:
        merged = (transcripts[0] or "").strip()
        for next_raw in transcripts[1:]:
            next_chunk = (next_raw or "").strip()
            if not next_chunk:
                continue
            merged = f"{merged} {next_chunk}".strip()
        return merged


def detect_hallucination_loop(text: str) -> bool:
    """
    Detects hallucination loops (repeated n-grams, typical YouTube subtitle ghosts, or empty loops)
    without false-positiving on normal multi-minute speech containing natural repeated phrases.
    """
    if not text or not text.strip():
        return False

    lower = re.sub(r"\s+", " ", text.lower().strip())
    tokens = [re.sub(r"[^\w]", "", w) for w in lower.split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return False

    # 1. Unambiguous YouTube/subtitle ghosts in short transcripts
    unambiguous_ghosts = (
        "thank you for watching",
        "thanks for watching",
        "subtitles by",
        "subtitles created by",
        "please subscribe",
        "like and subscribe",
        "amara.org",
        "translated by",
        "english subtitles",
        "closed captions",
        "captioned by",
        "transcribed by",
        "see you in the next video",
    )
    if len(tokens) <= 12 and any(gp in lower for gp in unambiguous_ghosts):
        return True

    # 2. Single-token stall loops
    if len(tokens) >= 3 and len(set(tokens)) <= 2 and max(tokens.count(w) for w in set(tokens)) >= 3 and len(tokens) <= 5:
        return True

    # >= 4 consecutive identical tokens anywhere (e.g. "beep beep beep beep" or "the the the the")
    run_len = 1
    for i in range(1, len(tokens)):
        if tokens[i] == tokens[i - 1]:
            run_len += 1
            if run_len >= 4:
                return True
        else:
            run_len = 1

    if len(tokens) >= 8 and max(Counter(tokens).values()) / len(tokens) >= 0.65:
        return True

    # 3. Consecutive repeating n-gram loops (>= 3 adjacent repeats for n=2..12)
    max_n = min(12, len(tokens) // 3)
    for n in range(2, max_n + 1):
        for i in range(len(tokens) - 3 * n + 1):
            gram = tokens[i : i + n]
            if gram == tokens[i + n : i + 2 * n] == tokens[i + 2 * n : i + 3 * n]:
                return True

    # 4. Sliding 30-token low lexical diversity window (catches noisy alternating loops)
    if len(tokens) >= 30:
        for i in range(len(tokens) - 30 + 1):
            if len(set(tokens[i : i + 30])) <= 5:
                return True

    # 5. High-density non-adjacent phrase loops (>= 40% of transcript in one repeated phrase)
    if len(tokens) >= 15:
        total_tok = len(tokens)
        for n in (3, 4, 5):
            if total_tok >= n * 4:
                counts = Counter(tuple(tokens[i : i + n]) for i in range(total_tok - n + 1))
                top_freq = max(counts.values())
                if top_freq >= 4 and (top_freq * n) / total_tok >= 0.40:
                    return True

    # 6. Whisper prompt-echo leaks (initial_prompt / system-prompt regurgitation on silent audio)
    prompt_echoes = (
        "properly punctuated grammatically correct english dictation",
        "with commas periods and question marks",
        "transcribe speech accurately without adding",
        "all 12 grammatical tenses",
    )
    if len(tokens) <= 20 and any(pe in " ".join(tokens) for pe in prompt_echoes):
        return True

    # 7. Unrelated URL / random data-subdomain hallucinations
    # Catches isolated Whisper web/subdomain hallucinations (e.g. 'sub.domain.example.com',
    # 'node1.us-east-1.amazonaws.com') while preserving legitimate prose that references a URL/domain.
    url_or_subdomain_re = re.compile(
        r'(?:https?://\S+|www\.[a-z0-9-]+(?:\.[a-z0-9-]+)+|'
        r'\b(?:[a-z0-9-]+\.){2,}(?:com|org|net|io|dev|edu|gov|co|info|biz|xyz|ai|app|cloud|site|online|tech|uk|de|fr|in)\b(?:/\S*)?)',
        re.IGNORECASE,
    )
    matched_urls = url_or_subdomain_re.findall(lower)
    if matched_urls:
        ghost_domains = (
            "amara.org",
            "youtu.be",
            "youtube.com",
            "amazonaws.com",
            "googleapis.com",
            "subtitles.",
            "blogspot.",
        )
        if len(tokens) <= 12 and any(gd in lower for gd in ghost_domains):
            return True
        stripped_prose = url_or_subdomain_re.sub(" ", lower)
        prose_words = [
            re.sub(r"[^\w]", "", w)
            for w in stripped_prose.split()
        ]
        prose_words = [w for w in prose_words if len(w) >= 2]
        intent_verbs = {
            "open", "visit", "check", "go", "see", "browse", "url", "link",
            "domain", "server", "host", "endpoint", "deploy", "curl", "fetch",
            "ping", "upload", "download", "connect", "api", "use", "using",
        }
        # Reject if the utterance is essentially just an unprompted domain/subdomain ghost
        if len(prose_words) <= 1:
            return True
        if len(matched_urls) >= 2 and len(prose_words) <= 3 and not (set(prose_words) & intent_verbs):
            return True

    return False
