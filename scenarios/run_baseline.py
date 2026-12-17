#!/usr/bin/env python3
"""Run the dual-TSCH baseline in headless Cooja for several random seeds.

For every seed N the filtered event log is stored as logs/baseline_seed<N>.log
and the Cooja/Gradle console output as logs/baseline_seed<N>_cooja.log.

Usage: ./.venv/bin/python scenarios/run_baseline.py [--seeds 1 2 3] [--csc PATH]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTIKI = ROOT / "third_party" / "contiki-ng"
COOJA = CONTIKI / "tools" / "cooja"
LOGS = ROOT / "logs"
DEFAULT_CSC = ROOT / "scenarios" / "topo_dual_tsch_baseline.csc"
TIMEOUT_S = 600


def run_seed(csc: Path, seed: int, prefix: str) -> bool:
    out_dir = LOGS / f"{prefix}_seed{seed}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    console = LOGS / f"{prefix}_seed{seed}_cooja.log"
    args = (f"--no-gui --contiki={CONTIKI} --logdir={out_dir} "
            f"--random-seed={seed} {csc}")
    cmd = [str(COOJA / "gradlew"), "--no-daemon", "--no-watch-fs", "-p", str(COOJA), "run",
           "-Dslf4j.provider=ch.qos.logback.classic.spi.LogbackServiceProvider",
           f"--args={args}"]
    t0 = time.time()
    with console.open("w") as fh:
        try:
            rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=COOJA,
                                timeout=TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            rc = -1
            fh.write(f"\nrun_baseline: timeout after {TIMEOUT_S} s\n")
    testlog = out_dir / "COOJA.testlog"
    ok = rc == 0 and testlog.exists()
    if ok:
        shutil.copy(testlog, LOGS / f"{prefix}_seed{seed}.log")
    print(f"seed={seed} rc={rc} ok={ok} wall_s={time.time() - t0:.1f}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--csc", type=Path, default=DEFAULT_CSC)
    ap.add_argument("--prefix", default="baseline")
    a = ap.parse_args()
    LOGS.mkdir(exist_ok=True)
    results = [run_seed(a.csc.resolve(), s, a.prefix) for s in a.seeds]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
