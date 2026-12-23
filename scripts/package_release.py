"""
Gemini Flow - Production Release Packaging Utility
Streams application components directly into dist/Gemini_Flow_Setup_Full.zip
without temporary folder duplication or file lock issues.
"""
import os
import sys
import time
import zipfile
from pathlib import Path

def create_release_archive():
    project_root = Path(__file__).resolve().parent.parent
    dist_dir = project_root / "dist"
    zip_path = dist_dir / "Gemini_Flow_Setup_Full.zip"

    print(f"Streaming clean-PC distribution archive to {zip_path}...")
    t0 = time.time()

    if zip_path.exists():
        try:
            zip_path.unlink()
        except Exception as e:
            print(f"Notice: removing existing zip: {e}")

    # Files to include at root of zip:
    root_files = [
        dist_dir / "Gemini_Flow_Setup_Full.exe",
        dist_dir / "Gemini_Flow.exe",
        project_root / "Gemini Flow.exe",
        project_root / "app_icon.ico",
        project_root / "app_icon.png",
        project_root / "requirements.txt",
        project_root / "Launcher.cs",
        project_root / "main.py",
        project_root / "main_standalone.py",
        project_root / "run.bat",
    ]

    # Directories to include recursively:
    dirs_to_bundle = [
        (project_root / "app", "app"),
        (project_root / "assets", "assets"),
        (project_root / "models", "models"),
        (project_root / "runtime", "runtime"),
    ]

    dist_dir.mkdir(parents=True, exist_ok=True)

    # Sensitive personal files that must NEVER be packaged into a public release
    SENSITIVE_FILENAMES = {
        ".credentials.bin",
        "config.json",
        "config.json.bak",
        "config.tmp",
        "settings.json",
        "secrets.json",
        "history.json",
        "vocabulary.json",
        "metrics.json",
        "performance_metrics.json",
        "profiles.json",
        "last_transcription.txt",
        "gemini_flow.log",
        "gemini_flow_startup.log",
        "gemini_flow.pid",
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
    }

    def is_excluded(rel_p: Path, full_p: Path, root_name: str = "") -> bool:
        parts = rel_p.parts
        for part in parts:
            if part in ("__pycache__", ".git", ".pytest_cache", "recordings"):
                return True
            if part.startswith(".probe_"):
                return True
        name = full_p.name
        if root_name == "app" and rel_p.as_posix() == "benchmark/wer_suite.py":
            return True
        if name in SENSITIVE_FILENAMES:
            # Whisper models contain a model config.json which is required for offline inference
            if root_name == "models" and name == "config.json":
                return False
            return True
        # In runtime/ root, allow only Python interpreter / CRT binaries and LICENSE.txt
        if root_name == "runtime" and len(parts) == 1:
            low_n = name.lower()
            if not (
                low_n.startswith("python")
                or low_n.startswith("vcruntime")
                or low_n == "license.txt"
            ):
                return True
        ext = full_p.suffix.lower()
        if ext in (".pyc", ".pyo", ".log", ".tmp", ".bak", ".wav", ".mp3", ".pid", ".key", ".pem", ".pfx", ".p12"):
            return True
        return False

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rf in root_files:
            if rf.exists():
                arcname = rf.name
                zf.write(rf, arcname)
                print(f"  + Root: {arcname}")
            else:
                print(f"  ! Warning: {rf} not found")

        for src_dir, arc_prefix in dirs_to_bundle:
            if not src_dir.exists():
                print(f"  ! Warning: Directory {src_dir} not found!")
                continue
            print(f"  + Bundling {src_dir.name}/ into {arc_prefix}/ (sanitized)...")
            file_count = 0
            excluded_count = 0
            for root, _, files in os.walk(src_dir):
                for file in files:
                    full_path = Path(root) / file
                    rel_path = full_path.relative_to(src_dir)
                    if is_excluded(rel_path, full_path, root_name=src_dir.name):
                        excluded_count += 1
                        continue
                    arcname = str(Path(arc_prefix) / rel_path)
                    zf.write(full_path, arcname)
                    file_count += 1
            print(f"    Archived {file_count} files from {src_dir.name} (excluded {excluded_count} private/cache files).")

    verify_clean_archive(zip_path)
    elapsed = time.time() - t0
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Successfully created {zip_path} ({size_mb:.2f} MB) in {elapsed:.2f}s!")
    return zip_path


def verify_clean_archive(zip_path: Path) -> None:
    """Strict post-build privacy audit gate: aborts if any user data, API keys, or personal names exist in ZIP."""
    import re
    forbidden_names = {
        ".credentials.bin", "history.json", "vocabulary.json", "metrics.json",
        "performance_metrics.json", "profiles.json", "last_transcription.txt",
        ".env", ".env.local", ".env.production", "gemini_flow.log", "gemini_flow_startup.log",
    }
    key_pat = re.compile(rb"(AIza[0-9A-Za-z\-_]{20,}|gsk_[0-9A-Za-z]{20,})")
    pii_pat = re.compile(rb"(srinivas|sriniwas|awasthi|sriawasthi164)", re.IGNORECASE)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            fn = info.filename.replace("\\", "/")
            base = fn.rsplit("/", 1)[-1].lower()
            if base in forbidden_names or (base == "config.json" and not fn.startswith("models/")):
                raise RuntimeError(f"Privacy Audit FAILED: forbidden user data file in archive: {fn}")
            if fn.startswith("runtime/Lib/") or fn.startswith("runtime/DLLs/") or fn.startswith("models/"):
                continue
            if base.endswith((".py", ".txt", ".md", ".bat", ".cs", ".json", ".example")):
                raw = zf.read(info.filename)
                if key_pat.search(raw):
                    raise RuntimeError(f"Privacy Audit FAILED: API key literal detected in {fn}")
                if pii_pat.search(raw):
                    raise RuntimeError(f"Privacy Audit FAILED: personal identifier detected in {fn}")
    print("  [PRIVACY GATE PASSED] Zero user data files, API keys, or personal identifiers in release archive.")

if __name__ == "__main__":
    create_release_archive()
