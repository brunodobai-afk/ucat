#!/usr/bin/env python3
"""
Generate the official UCAT Logo (Big U with a Pixel Cat inside) in PNG, ICO, and SVG.
Developed by deepdev.
"""

import os
from typing import List, Optional, Tuple
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")

# 32x32 crisp pixel art grid
# Legend:
# '.' transparent outside rounded badge
# 'b' dark navy badge (#0d1117)
# 'r' badge border (#30363d)
# 'B' deep U shadow (#1f6feb)
# 'U' core cyan-blue U (#38bdf8)
# 'H' bright U highlight (#79c0ff)
# 'o' cat outline (#161b22)
# 'W' cat white/cream fur (#f0f6fc)
# 'S' cat soft silver shading (#c9d1d9)
# 'T' cat tabby/stripe accent (#8b949e)
# 'P' pink inner ear & nose (#ff7b72)
# 'E' bright emerald cat eyes (#3fb950)
# 'G' white eye glint (#ffffff)
# 'M' warm blush/paw pad (#ffa657)

PALETTE = {
    ".": (0, 0, 0, 0),
    "b": (13, 17, 23, 255),
    "r": (48, 54, 61, 255),
    "B": (31, 111, 235, 255),
    "U": (56, 189, 248, 255),
    "H": (165, 224, 255, 255),
    "o": (22, 27, 34, 255),
    "W": (246, 248, 250, 255),
    "S": (185, 196, 208, 255),
    "T": (110, 118, 129, 255),
    "P": (255, 123, 114, 255),
    "E": (63, 185, 80, 255),
    "G": (255, 255, 255, 255),
    "M": (255, 166, 87, 255),
}

GRID: List[str] = [
    "....rrrrrrrrrrrrrrrrrrrrrrrr....",
    "..rrbbbbbbbbbbbbbbbbbbbbbbbbrr..",
    ".rbbbbbbbbbbbbbbbbbbbbbbbbbbbbr.",
    ".rbbHHUUUbbbbbbbbbbbbbbUUUHHbbr.",
    "rbbbHUUUUBbbbbbbbbbbbbBUUUUHbbbr",
    "rbbbbHUUUBbbboobbbboobBUUUBbbbbr",
    "rbbbbHUUUBbboWobbbboWoBUUUBbbbbr",
    "rbbbbHUUUBboWPWooooWPWoUUUBbbbbr",
    "rbbbbHUUUBboWPWWTTWWPWoUUUBbbbbr",
    "rbbbbHUUUBboWWWTTTTWWWoUUUBbbbbr",
    "rbbbbHUUUBboWWWWWWWWWWoUUUBbbbbr",
    "rbbbbHUUUBboWGEWWWWGEWoUUUBbbbbr",
    "rbbbbHUUUBboWEEWWWWEEWoUUUBbbbbr",
    "rbbbbHUUUBboMWWWPPWWWMoUUUBbbbbr",
    "rbbbbHUUUBboSWWSSWWSSWoUUUBbbbbr",
    "rbbbbHUUUBbboWWWWWWWWobUUUBbbbbr",
    "rbbbbHUUUBbboSWWWWWWSobUUUBbbbbr",
    "rbbbbHUUUBbboWWWWWWWWobUUUBbbbbr",
    "rbbbbHUUUBboWWWWWWWWWWoUUUBbbbbr",
    "rbbbbHUUUBboWWWSbbSWWWoUUUBbbbbr",
    "rbbbbHUUUBoWWMWobboWMWWoUUBbbbbr",
    "rbbbbbHUUBoWMMWooooWMMWoUBbbbbbr",
    "rbbbbbHUUUbooooooooooooUUUBbbbbr",
    "rbbbbbbHUUUUUUUUUUUUUUUUUBbbbbbr",
    "rbbbbbbbBUUUUUUUUUUUUUUUBbbbbbbr",
    "rbbbbbbbbBBUUUUUUUUUUUBBbbbbbbbr",
    ".rbbbbbbbbbBBBBBBBBBBbbbbbbbbbr.",
    ".rbbbbbbbbbbbbbbbbbbbbbbbbbbbbr.",
    "..rrbbbbbbbbbbbbbbbbbbbbbbbbrr..",
    "....rrrrrrrrrrrrrrrrrrrrrrrr....",
    "................................",
    "................................",
]


def normalize_grid(rows: List[str]) -> List[str]:
    out = []
    for y in range(32):
        r = rows[y] if y < len(rows) else "." * 32
        r = (r + "." * 32)[:32]
        out.append(r)
    return out


def build_assets() -> None:
    os.makedirs(ASSETS, exist_ok=True)
    rows = normalize_grid(GRID)

    # Center vertically inside 32x32 (shift down 1 px so top & bottom margins balance)
    centered = ["." * 32] + rows[:31]

    base = Image.new("RGBA", (32, 32))
    px = base.load()
    for y, line in enumerate(centered):
        for x, ch in enumerate(line):
            px[x, y] = PALETTE.get(ch, (0, 0, 0, 0))

    png_256 = base.resize((256, 256), Image.Resampling.NEAREST)
    png_64 = base.resize((64, 64), Image.Resampling.NEAREST)

    png_path = os.path.join(ASSETS, "ucat_logo.png")
    png_64_path = os.path.join(ASSETS, "ucat_logo_64.png")
    ico_path = os.path.join(ASSETS, "ucat_logo.ico")
    svg_path = os.path.join(ASSETS, "ucat_logo.svg")

    png_256.save(png_path)
    png_64.save(png_64_path)
    png_256.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    # Emit crisp SVG pixel rectangles (256x256 viewBox) for GitHub README
    svg_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="256" height="256" shape-rendering="crispEdges">',
        '  <title>UCAT Logo — Big U with Pixel Cat inside (developed by deepdev)</title>',
    ]
    for y, line in enumerate(centered):
        x = 0
        while x < 32:
            ch = line[x]
            x2 = x + 1
            while x2 < 32 and line[x2] == ch:
                x2 += 1
            if ch != ".":
                r, g, b, _a = PALETTE[ch]
                svg_lines.append(f'  <rect x="{x}" y="{y}" width="{x2 - x}" height="1" fill="#{r:02x}{g:02x}{b:02x}"/>')
            x = x2
    svg_lines.append("</svg>")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write("\n".join(svg_lines) + "\n")

    print(f"Generated logo assets: {png_path}, {png_64_path}, {ico_path}, {svg_path}")


if __name__ == "__main__":
    build_assets()
