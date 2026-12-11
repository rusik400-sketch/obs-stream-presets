"""Build the per-user Windows installer. Run with 64-bit Python and PyInstaller."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
SOURCES = ("picker.py", "obs_setup.py", "setup_window.py", "stream_window.py",
           "stream_api.py", "stream_auth.py", "stream_browser.py")
RESOURCES = ("picker.lua", "game_window.lua", "firefox_editor.ps1", "games.example.json", "presets.ico")


def main():
    if os.name != "nt" or struct.calcsize("P") != 8:
        raise SystemExit("Use 64-bit Python on Windows.")
    compilers = [Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe",
                 Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe"]
    compiler = shutil.which("ISCC.exe") or next((p for p in compilers if p.is_file()), None)
    if not compiler:
        raise SystemExit("Install Inno Setup 6 with Russian language support.")
    output = ROOT / "release"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stream-presets-build-") as tmp:
        stage = Path(tmp)
        for file in (*SOURCES, *RESOURCES):
            shutil.copyfile(ROOT / file, stage / file)
        (stage / "installer.iss").write_text((ROOT / "installer.iss").read_text(encoding="utf-8-sig"),
                                              encoding="utf-8-sig")
        args = [sys.executable, "-I", "-m", "PyInstaller", "--noupx", "--windowed", "--onedir",
                "--name", "StreamPresets", "--icon", "presets.ico", "--log-level", "WARN"]
        for file in RESOURCES:
            args.extend(["--add-data", f"{file};."])
        subprocess.run([*args, "picker.py"], cwd=stage, check=True)
        app = stage / "dist/StreamPresets"
        python = Path(sys.base_prefix)
        shutil.copyfile(python / "LICENSE.txt", app / "Python-LICENSE.txt")
        for license_file in (python / "tcl").glob("*/license.terms"):
            shutil.copyfile(license_file, app / (license_file.parent.name + "-LICENSE.txt"))
        for file in app.rglob("*"):
            if file.suffix.lower() in {".dpapi", ".ini", ".env", ".pem", ".key", ".lock"} or (
                    file.suffix.lower() == ".json" and file.name != "games.example.json"):
                raise RuntimeError(f"Unexpected data in package: {file.name}")
        subprocess.run([str(compiler), "/Qp", f"/O{output}", "installer.iss"], cwd=stage, check=True)
    exe = output / "OBS-Stream-Presets-Setup.exe"
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    (output / "SHA256SUMS.txt").write_text(f"{digest}  {exe.name}\n", encoding="ascii")
    print(exe.name, digest)


if __name__ == "__main__":
    main()
