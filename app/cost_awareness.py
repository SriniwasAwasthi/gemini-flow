"""
Cost-Awareness, Dynamic Pricing & Productivity Analytics Engine for Gemini Flow.
Tracks daily, weekly, and all-time API consumption, calculates estimated USD costs,
computes total spoken words against gamified publication milestones (Book, Chapter, Magazine, Essay),
and analyzes net time saved versus manual typing.
"""
from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("GeminiFlow.CostAwareness")

# Google Gemini Official API Pricing Matrix (USD)
# Units: Tokens per 1,000,000, Audio input in seconds (1 min = ~150-200 words = ~9,000 audio tokens)
MODEL_PRICING: Dict[str, Dict[str, Any]] = {
    "gemini-2.5-flash-lite": {
        "display_name": "Gemini 2.5 Flash-Lite",
        "input_per_m": 0.075,
        "output_per_m": 0.30,
        "audio_per_sec": 0.000020,
        "tier": "Ultra Budget (Lowest Cost)",
        "cost_rank": 1,
        "speed_rating": 5
    },
    "gemini-flash-lite-latest": {
        "display_name": "Gemini Flash-Lite Latest",
        "input_per_m": 0.075,
        "output_per_m": 0.30,
        "audio_per_sec": 0.000020,
        "tier": "Ultra Budget (Lowest Cost)",
        "cost_rank": 1,
        "speed_rating": 5
    },
    "groq-whisper-turbo": {
        "display_name": "Groq Whisper Large V3 Turbo",
        "input_per_m": 0.0,
        "output_per_m": 0.0,
        "audio_per_sec": 0.00001111,  # $0.04 / hour Groq LPU audio
        "tier": "Ultra-Fast LPU Cloud",
        "cost_rank": 1,
        "speed_rating": 5
    },
    "deepgram-nova-3": {
        "display_name": "Deepgram Nova-3",
        "input_per_m": 0.0,
        "output_per_m": 0.0,
        "audio_per_sec": 0.00007167,  # $0.0043 / minute Nova-3
        "tier": "Cloud Streaming ASR",
        "cost_rank": 2,
        "speed_rating": 5
    },
    "gemini-3.5-flash-lite": {
        "display_name": "Gemini 3.5 Flash-Lite",
        "input_per_m": 0.075,      # $0.075 per 1M input tokens
        "output_per_m": 0.30,      # $0.30 per 1M output tokens
        "audio_per_sec": 0.000020, # ~$0.0012 per minute audio
        "tier": "Ultra Budget (Lowest Cost)",
        "cost_rank": 1,
        "speed_rating": 5
    },
    "gemini-3.5-flash": {
        "display_name": "Gemini 3.5 Flash",
        "input_per_m": 0.15,       # $0.15 per 1M input tokens
        "output_per_m": 0.60,      # $0.60 per 1M output tokens
        "audio_per_sec": 0.000040, # ~$0.0024 per minute audio
        "tier": "Balanced Budget",
        "cost_rank": 2,
        "speed_rating": 4
    },
    "gemini-3.6-flash": {
        "display_name": "Gemini 3.6 Flash",
        "input_per_m": 0.15,
        "output_per_m": 0.60,
        "audio_per_sec": 0.000040,
        "tier": "Advanced Polish & Synthesis",
        "cost_rank": 2,
        "speed_rating": 4
    },
    "gemini-flash-latest": {
        "display_name": "Gemini Flash Latest",
        "input_per_m": 0.15,
        "output_per_m": 0.60,
        "audio_per_sec": 0.000040,
        "tier": "Balanced Production",
        "cost_rank": 2,
        "speed_rating": 4
    },
    "gemini-3.7-flash": {
        "display_name": "Gemini 3.7 Flash",
        "input_per_m": 0.25,
        "output_per_m": 1.00,
        "audio_per_sec": 0.000050, # ~$0.0030 per minute audio
        "tier": "Advanced Reasoning / Code",
        "cost_rank": 3,
        "speed_rating": 3
    },
    "gemini-2.5-flash": {
        "display_name": "Gemini 2.5 Flash",
        "input_per_m": 0.15,
        "output_per_m": 0.60,
        "audio_per_sec": 0.000040,
        "tier": "Standard Flash",
        "cost_rank": 2,
        "speed_rating": 3
    },
    "gemini-2.5-pro": {
        "display_name": "Gemini 2.5 Pro",
        "input_per_m": 1.25,       # $1.25 per 1M input tokens
        "output_per_m": 5.00,       # $5.00 per 1M output tokens
        "audio_per_sec": 0.000200, # ~$0.0120 per minute audio
        "tier": "Deep Thought / Pro",
        "cost_rank": 4,
        "speed_rating": 2
    }
}

# Standard average typing speed baseline for time savings calculations
TYPING_WORDS_PER_MINUTE = 40.0


@dataclass
class MilestoneInfo:
    rank_title: str
    icon: str
    description: str
    current_words: int
    current_milestone_words: int
    next_milestone_title: str
    next_milestone_words: int
    progress_pct: float
    words_remaining: int


MILESTONES_TABLE: List[Tuple[int, str, str, str]] = [
    (10000000, "🌌 Cosmic Polymath", "200 Complete Books / 1,000 Full Magazines", "Legendary feat! You have dictated over 10,000,000 words — an entire library of 200 published books and 1,000 magazine issues!"),
    (7500000, "🏛️ Grand Archive Chronicler", "150 Complete Books / 750 Magazines", "Unprecedented achievement! You have dictated over 7,500,000 words — equivalent to 150 published volumes!"),
    (5000000, "🏛️ Library Founder", "100 Complete Books / 500 Magazines", "A monumental library! You have spoken over 5,000,000 words — equivalent to 100 complete full-length books!"),
    (4000000, "📜 Literary Dynast", "80 Complete Books / 400 Magazines", "You have dictated over 4,000,000 words — equivalent to writing 80 full-length books!"),
    (3000000, "👑 Triple-Million Wordsmith", "60 Complete Books / 300 Magazines", "You have spoken over 3,000,000 words — a vast collection of 60 published novels!"),
    (2500000, "📖 Library Curator Legend", "50 Complete Books / 250 Magazines", "You have completed over 2,500,000 words — an entire shelf of 50 complete books!"),
    (2000000, "💎 Double-Millionaire Author", "40 Complete Books / 200 Magazines", "You have dictated over 2,000,000 words — equivalent to 40 published books!"),
    (1500000, "🌟 Multi-Million Masterpiece", "30 Complete Books / 150 Magazines", "You have spoken over 1,500,000 words — the scope of 30 full novels!"),
    (1000000, "🏆 The Million-Word Visionary", "20 Complete Books / 100 Magazines", "Celebration! You have dictated over 1,000,000 words — equivalent to writing 20 complete full-length books and 100 magazines!"),
    (750000, "⚡ Literary Titan", "15 Complete Books / 75 Magazines", "You have spoken over 750,000 words — equivalent to writing 15 complete books!"),
    (500000, "🎖️ Master of 10 Books", "10 Complete Books / 50 Magazines", "You have dictated over 500,000 words — equivalent to 10 full-length novels!"),
    (400000, "🏅 Grand Anthology Creator", "8 Complete Books / 40 Magazines", "You have spoken over 400,000 words — equivalent to 8 complete published books!"),
    (300000, "⭐ Prolific Series Author", "6 Complete Books / 30 Magazines", "You have dictated over 300,000 words — equivalent to 6 complete books!"),
    (250000, "✨ Quintet Virtuoso", "5 Complete Books / 25 Magazines", "You have spoken over 250,000 words — equivalent to writing 5 full-length novels!"),
    (200000, "📘 Tetralogy Master", "4 Complete Books / 20 Magazines", "You have dictated over 200,000 words — equivalent to 4 complete full-length books!"),
    (150000, "📗 Trilogy Master", "3 Complete Books / 15 Magazines", "You have spoken over 150,000 words — equivalent to a complete trilogy of 3 full-length books!"),
    (100000, "📚 Dual Novelist", "2 Complete Books / 10 Magazines", "You have dictated over 100,000 words — equivalent to writing 2 complete full-length books!"),
    (75000, "📕 Master Essayist & Novelist", "1.5 Books / 1 Book + 2.5 Magazines", "You have spoken over 75,000 words — equivalent to 1 full novel and 2.5 complete magazine issues!"),
    (60000, "📰 Published Author & Editor", "1 Book + 1 Full Magazine Issue", "You have dictated over 60,000 words — equivalent to 1 complete novel plus a full magazine issue!"),
    (50000, "📖 Grand Novelist", "Full-Length Book / Novel", "You have dictated over 50,000 words — equivalent to writing a complete full-length novel!"),
    (35000, "📑 Literary Contributor", "Major Anthology / 3.5 Magazines", "You have spoken over 35,000 words — the scope of a major published anthology!"),
    (20000, "📚 Prolific Author", "Book Chapter / Novella", "You have spoken over 20,000 words — the length of a major book chapter or novella!"),
    (10000, "📰 Feature Journalist", "Full Magazine / Journal Issue", "You have dictated over 10,000 words — equivalent to writing an entire magazine issue!"),
    (5000, "📝 Academic Scholar", "Academic Essay / Research Paper", "You have completed over 5,000 words — the scope of a full published academic research paper!"),
    (2500, "📑 Technical Specialist", "Technical Whitepaper / Specification", "You have spoken over 2,500 words — equivalent to a comprehensive technical whitepaper!"),
    (1000, "📄 Prolific Writer", "Full Blog Post / Long-form Article", "You have dictated over 1,000 words — equivalent to a complete in-depth blog post!"),
    (500, "📜 Executive Contributor", "Executive Memo / Project Brief", "You have spoken over 500 words — equivalent to an executive project brief!"),
    (100, "💬 Voice Initiate", "Short Dictations & Notes", "You have dictated over 100 words — your voice productivity journey is underway!"),
    (0, "🎙️ Voice Novice", "Getting Started", "Start dictating to unlock voice writing milestones!")
]


def format_duration(seconds: float) -> str:
    """Formats raw seconds into human-friendly duration strings (e.g., '1h 24m', '42 mins', '15s')."""
    total_sec = max(0, int(round(seconds)))
    if total_sec < 60:
        return f"{total_sec}s"
    minutes = total_sec // 60
    secs = total_sec % 60
    if minutes < 60:
        if secs > 0:
            return f"{minutes}m {secs}s"
        return f"{minutes} mins"
    hours = minutes // 60
    rem_mins = minutes % 60
    if rem_mins > 0:
        return f"{hours}h {rem_mins}m"
    return f"{hours} hours"


def _is_local_zero_cost_model(model_name: str) -> bool:
    """Returns True for 100% on-device / local models with zero cloud API cost."""
    low = (model_name or "").strip().lower()
    if not low:
        return False
    if "groq" in low:
        return False
    return any(
        tok in low
        for tok in ("offline", "whisper", "moonshine", "ollama", "qwen", "gemma", "sherpa", "on-device", "local")
    )


def _is_gemini_cloud_model(model_name: str) -> bool:
    """Returns True for Gemini cloud API models billed against Gemini's daily free-tier token quota."""
    low = (model_name or "").strip().lower()
    return bool(low and "gemini" in low and not _is_local_zero_cost_model(low))


def calculate_entry_cost(
    model_name: str,
    duration_sec: float = 0.0,
    input_chars: int = 0,
    output_chars: int = 0
) -> float:
    """Calculates estimated API cost in USD for a single speech/text invocation ($0.00 for local models)."""
    if _is_local_zero_cost_model(model_name):
        return 0.0

    clean_model = model_name.strip().lower() if model_name else "gemini-2.5-flash"
    if clean_model in MODEL_PRICING:
        pricing = MODEL_PRICING[clean_model]
    elif "groq" in clean_model:
        pricing = MODEL_PRICING["groq-whisper-turbo"]
    elif "deepgram" in clean_model or "nova" in clean_model:
        pricing = MODEL_PRICING["deepgram-nova-3"]
    elif "flash-lite" in clean_model:
        pricing = MODEL_PRICING["gemini-3.5-flash-lite"]
    elif "2.5-pro" in clean_model:
        pricing = MODEL_PRICING["gemini-2.5-pro"]
    elif "3.7-flash" in clean_model:
        pricing = MODEL_PRICING["gemini-3.7-flash"]
    elif "3.5-flash" in clean_model:
        pricing = MODEL_PRICING["gemini-3.5-flash"]
    else:
        pricing = MODEL_PRICING["gemini-2.5-flash"]

    input_tokens = max(1, input_chars // 4) if input_chars > 0 else 0
    output_tokens = max(1, output_chars // 4) if output_chars > 0 else 0

    token_cost = (input_tokens * (pricing["input_per_m"] / 1_000_000.0)) + \
                 (output_tokens * (pricing["output_per_m"] / 1_000_000.0))

    audio_cost = max(0.0, float(duration_sec or 0.0)) * pricing["audio_per_sec"]
    return token_cost + audio_cost


def get_milestone_info(total_words: int) -> MilestoneInfo:
    """
    Calculates user's current publication milestone and progress to next level.
    Supports infinite dynamic progression from 0 to 10,000,000+ words, celebrating
    completed books (50,000 words each), grand novels, and magazines (10,000 words each).
    Never halts progression at 50,000 words.
    """
    words = max(0, total_words)
    highest_threshold = MILESTONES_TABLE[0][0]  # 10,000,000 words

    # Dynamic infinite extension beyond 10,000,000 words
    if words >= highest_threshold:
        books = words // 50000
        extra_words = words % 50000
        magazines = extra_words // 10000
        curr_words_threshold = (words // 50000) * 50000
        next_words_threshold = curr_words_threshold + 50000
        span = next_words_threshold - curr_words_threshold
        progress = (words - curr_words_threshold) / span
        progress_pct = max(0.0, min(100.0, progress * 100.0))
        words_remaining = max(0, next_words_threshold - words)

        mag_part = f" and {magazines} magazine issue{'s' if magazines != 1 else ''}" if magazines > 0 else ""
        desc = (
            f"🎉 Grand Celebration! You have dictated {words:,} total words — equivalent to writing "
            f"{books} complete full-length published books/novels{mag_part}!"
        )
        return MilestoneInfo(
            rank_title=f"🌌 Cosmic Polymath ({books} Complete Books)",
            icon="🌌",
            description=desc,
            current_words=words,
            current_milestone_words=curr_words_threshold,
            next_milestone_title=f"🌌 Cosmic Polymath ({books + 1} Complete Books)",
            next_milestone_words=next_words_threshold,
            progress_pct=round(progress_pct, 1),
            words_remaining=words_remaining
        )

    current_tier = MILESTONES_TABLE[-1]
    next_tier = MILESTONES_TABLE[0]

    for idx, tier in enumerate(MILESTONES_TABLE):
        if words >= tier[0]:
            current_tier = tier
            next_tier = MILESTONES_TABLE[idx - 1] if idx > 0 else tier
            break

    curr_words_threshold = current_tier[0]
    next_words_threshold = next_tier[0]

    if next_words_threshold > curr_words_threshold:
        span = next_words_threshold - curr_words_threshold
        progress = (words - curr_words_threshold) / span
        progress_pct = max(0.0, min(100.0, progress * 100.0))
        words_remaining = max(0, next_words_threshold - words)
    else:
        progress_pct = 100.0
        words_remaining = 0

    # Dynamic celebration enhancement for all tiers at and above 50,000 words
    desc = current_tier[3]
    if words >= 50000:
        books = words // 50000
        extra_words = words % 50000
        magazines = extra_words // 10000
        mag_part = f" and {magazines} magazine issue{'s' if magazines != 1 else ''}" if magazines > 0 else ""
        desc = (
            f"🎉 Celebration! You have dictated {words:,} total words — equivalent to writing "
            f"{books} complete full-length novel{'s' if books != 1 else ''}{mag_part}!"
        )

    return MilestoneInfo(
        rank_title=f"{current_tier[1]} ({current_tier[2]})",
        icon=current_tier[1].split()[0],
        description=desc,
        current_words=words,
        current_milestone_words=curr_words_threshold,
        next_milestone_title=f"{next_tier[1]} ({next_tier[2]})",
        next_milestone_words=next_words_threshold,
        progress_pct=round(progress_pct, 1),
        words_remaining=words_remaining
    )


class CostAwarenessTracker:
    """Aggregates real-time and historical analytics across Today, This Week, and All-Time."""

    @classmethod
    def get_aggregated_stats(cls, history_list: List[Dict[str, Any]], current_api_key: Optional[str] = None) -> Dict[str, Any]:
        """Processes historical JSON entries and produces comprehensive temporal analytics with per-API-key quota tracking."""
        today_date = datetime.date.today()
        # ISO week start (Monday)
        week_start_date = today_date - datetime.timedelta(days=today_date.weekday())

        curr_tag = (current_api_key or "")[-8:] if (current_api_key and len(current_api_key) >= 8) else None

        today_entries: List[Dict[str, Any]] = []
        week_entries: List[Dict[str, Any]] = []
        all_entries: List[Dict[str, Any]] = []

        for entry in (history_list or []):
            ts_str = entry.get("timestamp", "")
            if not ts_str:
                continue

            all_entries.append(entry)
            try:
                norm_ts = str(ts_str).strip()
                if norm_ts.endswith("Z"):
                    norm_ts = norm_ts[:-1] + "+00:00"
                parsed_dt = datetime.datetime.fromisoformat(norm_ts)
                if parsed_dt.tzinfo is not None:
                    parsed_dt = parsed_dt.astimezone()
                entry_date = parsed_dt.date()
                if entry_date == today_date:
                    today_entries.append(entry)
                if entry_date >= week_start_date:
                    week_entries.append(entry)
            except Exception:
                pass

        def _compute_bucket_metrics(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
            dictations = 0
            transformations = 0
            total_words = 0
            total_speaking_sec = 0.0
            total_cost_usd = 0.0
            gemini_speaking_sec = 0.0
            gemini_words = 0
            model_usage: Dict[str, int] = {}
            model_costs: Dict[str, float] = {}

            for e in entries:
                mode = (e.get("mode", "") or "clean_dictation").strip()
                is_transform = (
                    "transform" in mode.lower() or
                    mode.upper() in (
                        "IMPROVE", "FIX_GRAMMAR", "PROFESSIONAL", "CASUAL", "CONCISE",
                        "EXPAND", "SUMMARIZE", "EXPLAIN", "TECHNICAL", "CONVERT_PROMPT",
                        "PROMPT_ENHANCER", "SMART_POLISH", "CODE_ASSISTANT", "CODE"
                    ) or
                    mode.lower() in (
                        "prompt_generation", "prompt_enhancer", "smart_polish",
                        "code_assistant", "code"
                    )
                )
                if is_transform:
                    transformations += 1
                else:
                    dictations += 1

                text = e.get("text", "")
                raw_text = e.get("raw_text", "")
                primary_text = text or raw_text
                w_count = len(primary_text.split()) if primary_text else 0
                total_words += w_count

                raw_dur = e.get("duration") if e.get("duration") is not None else e.get("duration_sec", 0.0)
                dur = max(0.0, float(raw_dur or 0.0))
                total_speaking_sec += dur

                model = e.get("model", "gemini-2.5-flash")
                model_usage[model] = model_usage.get(model, 0) + 1
                if _is_gemini_cloud_model(model):
                    gemini_speaking_sec += dur
                    gemini_words += w_count

                cost = calculate_entry_cost(
                    model_name=model,
                    duration_sec=dur,
                    input_chars=len(raw_text or text),
                    output_chars=len(text)
                )
                total_cost_usd += cost
                model_costs[model] = model_costs.get(model, 0.0) + cost

            # Gemini Token calculations (Audio: ~25 tokens/sec, Text: ~1.35 tokens/word)
            # Only Gemini cloud calls consume Gemini API free-tier token quota (offline/local models = 0).
            audio_tokens = int(gemini_speaking_sec * 25)
            text_tokens = int(gemini_words * 1.35)
            total_tokens_used = audio_tokens + text_tokens

            # Daily Free Tier Quota (1,000,000 tokens / day per API key)
            daily_quota = 1_000_000
            tokens_remaining = max(0, daily_quota - total_tokens_used)
            tokens_remaining_pct = (tokens_remaining / daily_quota) * 100.0

            # Time Saved vs Manual Typing (at 40 WPM)
            typing_seconds = (total_words / TYPING_WORDS_PER_MINUTE) * 60.0
            net_time_saved_sec = max(0.0, typing_seconds - total_speaking_sec)
            if total_speaking_sec > 0 and total_words > 0:
                speedup = typing_seconds / total_speaking_sec
                speedup_str = f"{speedup:.1f}x"
            elif total_words > 0:
                speedup_str = "4.0x"
            else:
                speedup_str = "0.0x"

            milestone_bucket = get_milestone_info(total_words)

            return {
                "dictations": dictations,
                "transformations": transformations,
                "total_requests": len(entries),
                "total_words": total_words,
                "total_speaking_sec": total_speaking_sec,
                "speaking_time_str": format_duration(total_speaking_sec),
                "typing_time_str": format_duration(typing_seconds),
                "time_saved_sec": net_time_saved_sec,
                "time_saved_str": format_duration(net_time_saved_sec),
                "speedup_multiplier": speedup_str,
                "estimated_cost_usd": total_cost_usd,
                "cost_formatted": f"${total_cost_usd:.4f}" if total_cost_usd >= 0.0001 else "< $0.0001 (Free Tier)",
                "tokens_used": total_tokens_used,
                "tokens_used_str": f"{total_tokens_used:,} tokens",
                "tokens_left": tokens_remaining,
                "tokens_left_str": f"{tokens_remaining:,} ({tokens_remaining_pct:.1f}% Left)",
                "milestone": milestone_bucket,
                "milestone_title": milestone_bucket.rank_title,
                "milestone_desc": milestone_bucket.description,
                "model_usage": model_usage,
                "model_costs": model_costs
            }

        # Filter today's token usage specifically for the current active API key
        today_active_key_entries = [
            e for e in today_entries
            if not curr_tag or not e.get("api_key_tag") or e.get("api_key_tag") == "default" or e.get("api_key_tag") == curr_tag
        ]

        today_metrics = _compute_bucket_metrics(today_entries)
        week_metrics = _compute_bucket_metrics(week_entries)
        all_metrics = _compute_bucket_metrics(all_entries)

        # Overwrite today's Gemini token quota with active key's Gemini cloud usage only
        if curr_tag:
            gemini_today_active = [
                e for e in today_active_key_entries
                if _is_gemini_cloud_model(e.get("model", "gemini-2.5-flash"))
            ]
            active_audio_sec = sum(
                max(0.0, float((e.get("duration") if e.get("duration") is not None else e.get("duration_sec", 0.0)) or 0.0))
                for e in gemini_today_active
            )
            active_words = sum(len((e.get("text") or e.get("raw_text") or "").split()) for e in gemini_today_active)
            active_tokens_used = int(active_audio_sec * 25) + int(active_words * 1.35)
            active_tokens_left = max(0, 1_000_000 - active_tokens_used)
            active_tokens_pct = (active_tokens_left / 1_000_000) * 100.0
            today_metrics["tokens_used"] = active_tokens_used
            today_metrics["tokens_used_str"] = f"{active_tokens_used:,} tokens"
            today_metrics["tokens_left"] = active_tokens_left
            today_metrics["tokens_left_str"] = f"{active_tokens_left:,} ({active_tokens_pct:.1f}% Left)"

        # Context-aware display for weekly and all-time quota
        week_metrics["tokens_left_str"] = "Resets Daily at 00:00 UTC"
        all_metrics["tokens_left_str"] = "Free Tier (1M/day Quota)"

        milestone = get_milestone_info(all_metrics["total_words"])

        return {
            "today": today_metrics,
            "this_week": week_metrics,
            "all_time": all_metrics,
            "milestone": milestone
        }

