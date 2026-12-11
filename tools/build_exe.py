#!/usr/bin/env python3
"""
Build standalone UCATStudio.exe (with Big-U + Pixel Cat app icon) via PyInstaller.
Developed by deepdev.
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    sep = ";" if sys.platform == "win32" else ":"
    ico = os.path.join(ROOT, "assets", "ucat_logo.ico")
    entry = os.path.join(ROOT, "ucat_studio.py")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "UCATStudio",
        "--icon", ico,
        "--paths", ROOT,
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo.ico')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo.png')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo_64.png')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'doom_pack.py')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'doom_hd.npz')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'freedoom', 'musics')}{sep}assets/freedoom/musics",
        "--add-data", f"{os.path.join(ROOT, 'examples')}{sep}examples",
        "--hidden-import", "doom_pc",
        "--hidden-import", "ucat_tester",
        "--hidden-import", "PIL._tkinter_finder",
        entry,
    ]
    print("Building UCATStudio.exe ...", flush=True)
    subprocess.check_call(cmd, cwd=ROOT)
    out_exe = os.path.join(ROOT, "dist", "UCATStudio.exe" if sys.platform == "win32" else "UCATStudio")
    print(f"Built standalone executable: {out_exe} ({os.path.getsize(out_exe)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
