#!/usr/bin/env python3
"""
Compile examples/doom_ti83ce.ucat into a compact binary C snapshot header
(ti83ce_doom/src/doom_precompiled.h) so TI-83 CE runs with UCAT_NO_COMPILER=1.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import ucat_tester as ucat


def main() -> int:
    src_path = os.path.join(ROOT, "examples", "doom_ti83ce.ucat")
    out_path = os.path.join(ROOT, "ti83ce_doom", "src", "doom_precompiled.h")
    with open(src_path, "r", encoding="utf-8") as f:
        src = f.read()

    prog = ucat.compile_ucat(src)
    code = bytes(prog.code)
    strs = bytes(prog.string_bytes)

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("/* Auto-generated precompiled UCAT DOOM binary snapshot */\n")
        f.write("#ifndef DOOM_PRECOMPILED_H\n#define DOOM_PRECOMPILED_H\n\n")
        f.write('#include <string.h>\n#include "ucat.h"\n\n')

        f.write(f"static const uint8_t k_doom_bc[{len(code)}] = {{\n")
        for i in range(0, len(code), 16):
            f.write("    " + ", ".join(str(b) for b in code[i:i + 16]) + ",\n")
        f.write("};\n\n")

        f.write(f"static const char k_doom_strs[{len(strs)}] = {{\n")
        for i in range(0, len(strs), 16):
            f.write("    " + ", ".join(str(b) for b in strs[i:i + 16]) + ",\n")
        f.write("};\n\n")

        f.write("typedef struct doom_ary_snap {\n")
        f.write("    uint16_t base;\n    uint16_t size;\n    uint16_t dim_x;\n    uint16_t dim_y;\n")
        f.write("} doom_ary_snap_t;\n\n")

        f.write(f"static const doom_ary_snap_t k_doom_arys[{len(prog.arrays)}] = {{\n")
        for a in prog.arrays:
            f.write(f"    {{ {a.base}U, {a.size}U, {a.dim_x}U, {a.dim_y}U }},\n")
        f.write("};\n\n")

        f.write("static void doom_load_precompiled(ucat_program_t *prog) {\n")
        f.write("    memset(prog, 0, sizeof(*prog));\n")
        f.write("    memcpy(prog->code, k_doom_bc, sizeof(k_doom_bc));\n")
        f.write("    prog->code_len = (uint16_t)sizeof(k_doom_bc);\n")
        f.write("    memcpy(prog->strings, k_doom_strs, sizeof(k_doom_strs));\n")
        f.write("    prog->strings_len = (uint16_t)sizeof(k_doom_strs);\n")
        f.write(f"    prog->array_count = {len(prog.arrays)}U;\n")
        f.write(f"    prog->array_pool_used = {prog.array_pool_used}U;\n")
        f.write("    uint8_t i;\n")
        f.write(f"    for (i = 0U; i < {len(prog.arrays)}U; i++) {{\n")
        f.write("        prog->arrays[i].base  = k_doom_arys[i].base;\n")
        f.write("        prog->arrays[i].size  = k_doom_arys[i].size;\n")
        f.write("        prog->arrays[i].dim_x = k_doom_arys[i].dim_x;\n")
        f.write("        prog->arrays[i].dim_y = k_doom_arys[i].dim_y;\n")
        f.write("    }\n")
        f.write(f"    prog->isr_pc[0] = 0x{prog.isr_pc[0]:04X}U;\n")
        f.write(f"    prog->isr_pc[1] = 0x{prog.isr_pc[1]:04X}U;\n")
        f.write("    prog->valid = 1U;\n")
        f.write("}\n\n#endif /* DOOM_PRECOMPILED_H */\n")

    print(
        f"Exported precompiled snapshot: code={len(code)}B, strings={len(strs)}B, "
        f"arrays={len(prog.arrays)} ({prog.array_pool_used} floats), isr0=0x{prog.isr_pc[0]:04X}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
