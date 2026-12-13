#!/usr/bin/env python3
"""
Build standalone UCATStudio.exe, UCATGameStudio.exe, and SpookyMansionUCAT.exe via PyInstaller.
Developed by deepdev.
"""

import argparse
import os
import subprocess
import sys
from typing import List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_app(name: str, entry_script: str, extra_datas: List[str], hidden_imports: List[str]) -> str:
    sep = ";" if sys.platform == "win32" else ":"
    ico = os.path.join(ROOT, "assets", "ucat_logo.ico")
    entry = os.path.join(ROOT, entry_script)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", name,
        "--icon", ico,
        "--paths", ROOT,
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo.ico')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo.png')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'ucat_logo_64.png')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'assets', 'doom_pack.py')}{sep}assets",
        "--add-data", f"{os.path.join(ROOT, 'examples')}{sep}examples",
        "--hidden-import", "PIL._tkinter_finder",
    ]
    for src_rel, dst_dir in extra_datas:
        cmd.extend(["--add-data", f"{os.path.join(ROOT, src_rel)}{sep}{dst_dir}"])
    for hi in hidden_imports:
        cmd.extend(["--hidden-import", hi])
    cmd.append(entry)

    print(f"Building {name} ...", flush=True)
    subprocess.check_call(cmd, cwd=ROOT)
    out_exe = os.path.join(ROOT, "dist", f"{name}.exe" if sys.platform == "win32" else name)
    print(f"Built standalone executable: {out_exe} ({os.path.getsize(out_exe)} bytes)", flush=True)
    return out_exe


def main() -> int:
    parser = argparse.ArgumentParser(description="Build UCAT Studio, Game Studio, Spooky & Minecraft executables")
    parser.add_argument("--only", choices=("studio", "game", "spooky", "minecraft"), help="Build only one executable")
    args = parser.parse_args()

    if args.only in (None, "studio"):
        build_app("UCATStudio", "ucat_studio.py", [], ["ucat_tester", "ucat_silicon"])
    if args.only in (None, "game"):
        build_app(
            "UCATGameStudio", "ucat_game_studio.py",
            [("assets/doom_hd.npz", "assets")],
            ["ucat_tester", "ucat_studio", "ucat_silicon"],
        )
    if args.only in (None, "spooky"):
        build_app("SpookyMansionUCAT", "spooky_pc.py", [], ["ucat_tester", "ucat_silicon"])
    if args.only in (None, "minecraft"):
        build_app("MinecraftUCAT", "minecraft_pc.py", [], ["ucat_tester", "ucat_silicon"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
