"""
M1 Non-Invasive Benchmark, Isolation, Telemetry & Fixture Suite for Gemini Flow (Wisper).
"""
from pathlib import Path

DEFAULT_ARTIFACTS_DIR = Path(
    r"C:\Users\sriaw\.gemini\antigravity\brain\3fb0dd2b-f5ed-43b1-9ab4-8b11aab8ee00\scratch\m1_artifacts"
)
DEFAULT_FIXTURES_DIR = DEFAULT_ARTIFACTS_DIR / "fixtures"
DEFAULT_MANIFEST_PATH = DEFAULT_FIXTURES_DIR / "manifest.json"
DEFAULT_BASELINE_PATH = DEFAULT_ARTIFACTS_DIR / "baseline_before.json"
