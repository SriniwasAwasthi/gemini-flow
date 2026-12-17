"""
Builds a single self-contained Windows executable: dist/Gemini_Flow_Standalone.exe
Embeds dist/Gemini_Flow_Setup_Full.zip after the 64-bit native WinForms host stub
so a user can share ONE standalone .exe file to any clean Windows 10/11 laptop or PC.
"""
import hashlib
import shutil
import struct
import subprocess
import sys
from pathlib import Path


def build_single_file_exe() -> Path:
    project_root = Path(__file__).resolve().parent.parent
    dist_dir = project_root / "dist"
    zip_path = dist_dir / "Gemini_Flow_Setup_Full.zip"
    host_cs = project_root / "scripts" / "SingleFileHost.cs"
    icon_path = project_root / "app_icon.ico"
    stub_exe = dist_dir / "_SingleFileStub.exe"
    out_exe = dist_dir / "Gemini_Flow_Standalone.exe"

    if not zip_path.exists():
        raise FileNotFoundError(f"Distribution ZIP missing: {zip_path}. Run scripts/build.ps1 first.")

    csc_candidates = [
        r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
    ]
    csc = next((p for p in csc_candidates if Path(p).exists()), None)
    if not csc:
        raise FileNotFoundError("Microsoft .NET csc.exe not found.")

    net_lib = Path(csc).parent
    cmd = [
        csc,
        "/nologo",
        "/platform:x64",
        "/target:winexe",
        f"/win32icon:{icon_path}",
        f"/r:{net_lib / 'System.IO.Compression.dll'}",
        f"/r:{net_lib / 'System.IO.Compression.FileSystem.dll'}",
        f"/out:{stub_exe}",
        str(host_cs),
    ]
    print("Compiling 64-bit standalone SFX host stub...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"csc.exe failed:\n{res.stdout}\n{res.stderr}")

    # Compute deterministic 8-char version tag from ZIP SHA-256
    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    tag_str = h.hexdigest()[:8]
    tag_bytes = tag_str.encode("ascii")

    zip_offset = stub_exe.stat().st_size
    zip_length = zip_path.stat().st_size
    trailer = tag_bytes + struct.pack("<qq", zip_offset, zip_length) + b"GFLOWSFX"
    assert len(trailer) == 32

    if out_exe.exists():
        out_exe.unlink()

    print(f"Assembling standalone .exe ({out_exe.name}, tag={tag_str})...")
    with open(out_exe, "wb") as dst:
        with open(stub_exe, "rb") as src_stub:
            shutil.copyfileobj(src_stub, dst, length=4 * 1024 * 1024)
        with open(zip_path, "rb") as src_zip:
            shutil.copyfileobj(src_zip, dst, length=8 * 1024 * 1024)
        dst.write(trailer)

    try:
        stub_exe.unlink()
    except Exception:
        pass

    size_mb = out_exe.stat().st_size / (1024 * 1024)
    print(f"Created single-file standalone executable: {out_exe} ({size_mb:.2f} MB)")
    return out_exe


if __name__ == "__main__":
    build_single_file_exe()
