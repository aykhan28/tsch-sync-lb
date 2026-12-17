#!/usr/bin/env python3
"""Run any set of scenarios from scenarios/topology.py for several seeds.

Logs: logs/<scenario>_seed<N>.log (filtered event log) and
      logs/<scenario>_seed<N>_cooja.log (Cooja/Gradle console).

Usage:
  ./.venv/bin/python scenarios/run_experiments.py                       # all scenarios, seeds 1 2 3
  ./.venv/bin/python scenarios/run_experiments.py --scenarios sync_part --seeds 1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import topology  # noqa: E402
from run_baseline import run_seed  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", nargs="+", default=list(topology.SCENARIOS))
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    a = ap.parse_args()
    ok = True
    for name in a.scenarios:
        csc = topology.csc_path(name)
        csc.write_text(topology.render_csc(name))
        for seed in a.seeds:
            ok &= run_seed(csc, seed, name)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
