#!/usr/bin/env python3
"""
tools/bench_msc.py — Reproducible Multi-Runtime Benchmarks for My Summer Car (UCAT).
developed by deepdev

Compares identical My Summer Car workloads across:
  1. Python UCAT Bytecode VM (ucat_tester.UcatVM)
  2. Native x86-64 Silicon JIT (ucat_silicon.run_x64_jit, Zero VM)
  3. Standalone Compiled PE64 Windows .EXE (ucat_silicon.x64-exe, Zero VM / Zero Python)
"""

from __future__ import annotations

import os
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import ucat_tester as ucat
import ucat_silicon as silicon

# Deterministic 50,000-tick Satsuma Engine RPM + Gearbox + Thermal + x87 Si/Co Road Curve kernel
MSC_PHYSICS_BENCH_SRC = """
#ARY(m) X=V(16) Y=V(1)
_ m[0]=rpm, m[1]=spd, m[2]=gear, m[3]=temp, m[4]=dist, m[5]=roadX, m[6]=carX, m[7]=fuel _
m[0] = V(950)  m[1] = V(0)  m[2] = V(2)  m[3] = V(72)  m[4] = V(0)  m[7] = V(100)
N = V(0)
@step_lp
(N St V(50000)) If(
    _ Throttle, RPM, torque, speed _
    m[0] = (m[0] M V(0.95)) W (m[1] M V(42)) W V(215)
    (m[0] Bt V(7800)) If( m[0] = V(7800) )
    m[1] = m[1] W V(2.0)
    X = m[2] M V(28)
    (m[1] Bt X) If( m[1] = X )
    m[3] = m[3] W V(0.04) W (m[0] R V(26000)) A ((m[1] M V(0.008)) W V(0.06))
    m[4] = m[4] W (m[1] M V(0.08))
    _ Hardware Si/Co S-curve Finnish dirt highway _
    m[5] = (Si(m[4] M V(0.025)) M V(24)) W (Co(m[4] M V(0.011)) M V(10))
    N = N W V(1)
    J(step_lp)
)
Z = m[4] W m[5]
#screen E(Z)
#halt
"""


def main() -> int:
    msc_path = os.path.join(ROOT, "examples", "my_summer_car.ucat")
    with open(msc_path, "r", encoding="utf-8") as f:
        msc_src = f.read()

    # 1. Footprint & Compilation Benchmark
    t0 = time.perf_counter()
    prog_msc = ucat.compile_ucat(msc_src)
    t_compile_uc_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    pe_msc = silicon.compile_to_silicon(msc_src, target="x64-exe")
    t_compile_pe_ms = (time.perf_counter() - t0) * 1000.0

    ez_msc = silicon.translate_to_ez80(prog_msc)
    caot_msc = silicon.translate_to_c_aot(prog_msc)

    print("=== 1. MY SUMMER CAR (UCAT EDITION) BUILD & FOOTPRINT ===")
    print(f"UCAT Source       : {len(msc_src)} bytes ({len(msc_src.splitlines())} lines)")
    print(f"UCAT Bytecode     : {len(prog_msc.code)} / {ucat.UCAT_MAX_CODE_SIZE} bytes ({100.0 * len(prog_msc.code) / ucat.UCAT_MAX_CODE_SIZE:.1f}%)")
    print(f"String / ArrayRAM : {len(prog_msc.string_bytes)}B strings | {prog_msc.array_pool_used} floats ({prog_msc.array_pool_used * 4}B)")
    print(f"Labels            : {len(prog_msc.labels)} / {ucat.UCAT_MAX_LABELS}")
    print(f"Native x86-64 Code: {len(pe_msc.native_bytes)} bytes (Zero VM)")
    print(f"Standalone PE64   : {len(pe_msc.output_bytes)} bytes ({len(pe_msc.output_bytes)/1024:.1f} KB standalone .exe)")
    print(f"eZ80 / C-AOT Code : {len(ez_msc.source_text)} chars ASM | {len(caot_msc.source_text)} chars C99")
    print(f"Compile Time      : {t_compile_uc_ms:.2f} ms (UCAT) | {t_compile_pe_ms:.2f} ms (PE64 .exe)")
    print()

    # 2. Full Interactive Game Render + Physics Benchmark (200 Full Frames of 160x120 RGB Garage + HUD)
    frames_target = 200
    vm = ucat.UcatVM(prog_msc)
    vm.sleep_ms_fn = lambda _ms: None
    t0 = time.perf_counter()
    while vm.frames < frames_target and not vm.halted:
        vm.run(4000)
    vm_game_ms = (time.perf_counter() - t0) * 1000.0
    vm_per_frame_ms = vm_game_ms / vm.frames
    vm_fps = 1000.0 / vm_per_frame_ms

    print("=== 2. FULL GAME 160x120 RGB + PHYSICS BENCHMARK (200 FRAMES) ===")
    print(f"Python Bytecode VM: {vm.frames} frames in {vm_game_ms:.2f} ms -> {vm_fps:.1f} FPS ({vm_per_frame_ms:.3f} ms/frame)")

    if sys.platform == "win32" and struct_64():
        jit_res = silicon.run_x64_jit(prog_msc, max_ticks=frames_target, no_sleep=True)
        jit_ms = jit_res["elapsed_ms"]
        jit_per_frame_ms = jit_ms / jit_res["flushes"]
        jit_fps = 1000.0 / jit_per_frame_ms
        speedup_game = vm_per_frame_ms / max(jit_per_frame_ms, 1e-6)
        print(f"Native x64 Silicon: {jit_res['flushes']} frames in {jit_ms:.2f} ms -> {jit_fps:,.1f} FPS ({jit_per_frame_ms:.4f} ms/frame) [{speedup_game:.1f}x per-frame faster]")
    print()

    # 3. Pure Satsuma 50,000-Tick Physics + Si/Co Trig Kernel (VM vs x64-jit vs Standalone PE64 .exe)
    prog_kern = ucat.compile_ucat(MSC_PHYSICS_BENCH_SRC)
    vm_k = ucat.UcatVM(prog_kern)
    t0 = time.perf_counter()
    vm_k.run(10_000_000)
    vm_k_ms = (time.perf_counter() - t0) * 1000.0

    print("=== 3. SATSUMA 50,000-TICK PHYSICS + x87 Si/Co CURVE BENCHMARK ===")
    print(f"Python Bytecode VM: {vm_k_ms:.2f} ms ({50000/(vm_k_ms/1000.0):,.0f} ticks/s) | out={vm_k.logs}")

    if sys.platform == "win32" and struct_64():
        jit_runs = [silicon.run_x64_jit(prog_kern, no_sleep=True) for _ in range(3)]
        jit_k_ms = statistics.median(r["elapsed_ms"] for r in jit_runs)
        print(
            f"Native x64 JIT    : {jit_k_ms:.3f} ms ({50000/(jit_k_ms/1000.0):,.0f} ticks/s) "
            f"[{vm_k_ms / max(jit_k_ms, 1e-6):.1f}x vs Python VM] | out={jit_runs[0]['logs']}"
        )

        pe_k = silicon.compile_to_silicon(MSC_PHYSICS_BENCH_SRC, target="x64-exe")
        with tempfile.TemporaryDirectory() as td:
            exe_p = os.path.join(td, "msc_bench.exe")
            with open(exe_p, "wb") as f:
                f.write(pe_k.output_bytes)
            exe_times = []
            exe_out = None
            for _ in range(3):
                t0 = time.perf_counter()
                proc = subprocess.run([exe_p], capture_output=True, text=True, timeout=15)
                exe_times.append((time.perf_counter() - t0) * 1000.0)
                assert proc.returncode == 0
                exe_out = proc.stdout.strip().splitlines()
            exe_k_ms = statistics.median(exe_times)
            print(
                f"Standalone PE64   : {exe_k_ms:.2f} ms total wall-clock (incl. OS process spawn!) "
                f"| size={len(pe_k.output_bytes)}B ({len(pe_k.native_bytes)}B x64) | out={exe_out}"
            )
    return 0


def struct_64() -> bool:
    import struct
    return struct.calcsize("P") == 8


if __name__ == "__main__":
    raise SystemExit(main())
