#!/usr/bin/env python3
"""
Download genuine open-source BSD-3-Clause Doom-compatible assets from
Freedoom (https://github.com/freedoom/freedoom) into assets/freedoom/.
"""

import os
import urllib.request

BASE_URL = "https://raw.githubusercontent.com/freedoom/freedoom/master/"

FILES = [
    # License & Palette
    "COPYING.adoc",
    "lumps/playpal/playpal-base.lmp",
    # Sky & Wall Patches & Flats
    "patches/rsky1.png",
    "patches/brown1.png",
    "patches/comp01_1.png",
    "patches/shawn01.png",
    "patches/brbrick.png",
    "patches/door2_1.png",
    "patches/door12_1.png",
    "patches/exit1.png",
    "patches/aqlite01.png",
    "flats/floor0_1.png",
    "flats/ceil1_1.png",
    "flats/nukage1.png",
    # Weapons (Fist, Pistol, Shotgun, Chaingun)
    "sprites/punga0.png",
    "sprites/pungc0.png",
    "sprites/pisga0.png",
    "sprites/pisfa0.png",
    "sprites/shtga0.png",
    "sprites/shtgb0.png",
    "sprites/shtgc0.png",
    "sprites/shtfa0.png",
    "sprites/chgga0.png",
    "sprites/chgfb0.png",
    # Enemies (Trooper, Imp, Demon, Fireball)
    "sprites/possa1.png",
    "sprites/possb1.png",
    "sprites/posse1.png",
    "sprites/possh0.png",
    "sprites/possj0.png",
    "sprites/trooa1.png",
    "sprites/troob1.png",
    "sprites/trooe1.png",
    "sprites/trooi0.png",
    "sprites/troom0.png",
    "sprites/bal1a0.png",
    "sprites/sarga1.png",
    "sprites/sargb1.png",
    "sprites/sarge1.png",
    "sprites/sargi0.png",
    "sprites/sargk0.png",
    # Props & Pickups
    "sprites/bar1a0.png",
    "sprites/bexpa0.png",
    "sprites/bexpb0.png",
    "sprites/bexpc0.png",
    "sprites/stima0.png",
    "sprites/media0.png",
    "sprites/arm1a0.png",
    "sprites/ammoa0.png",
    "sprites/sboxa0.png",
    "sprites/shota0.png",
    "sprites/bkeya0.png",
    # HUD Status Bar, Faces, Digits, Key Icon & Logo
    "graphics/stbar.png",
    "graphics/stfst00.png",
    "graphics/stfst20.png",
    "graphics/stfst40.png",
    "graphics/stfkill0.png",
    "graphics/stfouch0.png",
    "graphics/stfdead0.png",
    "graphics/stkeys0.png",
    "graphics/sttprcnt.png",
    "graphics/m_doom.png",
    "graphics/titlepic/titlepic.png",
    "graphics/sttnum0.png",
    "graphics/sttnum1.png",
    "graphics/sttnum2.png",
    "graphics/sttnum3.png",
    "graphics/sttnum4.png",
    "graphics/sttnum5.png",
    "graphics/sttnum6.png",
    "graphics/sttnum7.png",
    "graphics/sttnum8.png",
    "graphics/sttnum9.png",
    # BSD-3-Clause General MIDI Soundtrack (E1M1, E1M4, E1M8, E2M1, MAP01, MAP09, Intermission, Finale)
    "musics/d_e1m1.mid",
    "musics/d_e1m4.mid",
    "musics/d_e1m8.mid",
    "musics/d_e2m1.mid",
    "musics/d_map01.mid",
    "musics/d_map09.mid",
    "musics/d_inter.mid",
    "musics/d_victor.mid",
]


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dest_dir = os.path.join(root, "assets", "freedoom")
    os.makedirs(dest_dir, exist_ok=True)

    ok = 0
    for rel in FILES:
        out_path = os.path.join(dest_dir, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            ok += 1
            continue
        url = BASE_URL + rel
        req = urllib.request.Request(url, headers={"User-Agent": "UCAT-Doom-AssetFetcher"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        with open(out_path, "wb") as f:
            f.write(data)
        ok += 1
        print(f"Fetched [{ok}/{len(FILES)}] {rel} ({len(data)} bytes)")

    print(f"All {ok}/{len(FILES)} Freedoom BSD-3-Clause assets ready in {dest_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
