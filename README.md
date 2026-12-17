# tsch-sync-lb

**Resource Pre-Reserved, Synchronized 6TiSCH Load Balancing (Make-Before-Break Handoff) with an SDN Controller in Contiki-NG/Cooja.**

## Objective
Load balancing in 6TiSCH networks normally relies on break-before-make parent switching, which causes packet loss and latency spikes while TSCH cells are renegotiated. This project evaluates a make-before-break handoff in which an SDN controller keeps a synchronized network view and pre-reserves TSCH cells at the target parent before a node switches, so the new path is ready before the old one is released.

## Scope (Assignment 2)
| Phase | Content |
|-------|---------|
| A1–A4 | Analytical part: models and closed-form/numerical evaluation of synchronization, cell pre-reservation and handoff behavior. |
| B     | Simulation part: Contiki-NG firmware and Cooja experiments comparing the proposed scheme against baseline load balancing. |

## Repository Layout
```
src/          Contiki-NG node, root and 6TiSCH sync/handoff firmware
controller/   SDN synchronization and cell pre-reservation controller
scenarios/    Cooja .csc simulation files
analysis/     Analytical A1–A4 scripts, log parsers, plotting scripts
docs/         Architecture specs, analytical notes, experiment protocol
third_party/  (ignored) external dependencies, e.g. a fresh Contiki-NG clone
logs/         (ignored) build, runtime and simulation logs
```

## Isolation and Reproducibility
- The project is fully self-contained: every external dependency is installed from scratch inside the project root (`third_party/` for Contiki-NG, `.venv/` for Python). No system-wide or pre-existing Contiki-NG installation is used.
- Dependency versions (e.g. the Contiki-NG commit hash) will be pinned and documented in `docs/`.
- Experiments use the Cooja UDGM (Distance Loss) radio model; every metric is reported as mean ± standard deviation over at least 3 random seeds.

## Quick Start
```bash
# Environment (see docs/environment.md for pinned commits and tool versions)
git clone https://github.com/contiki-ng/contiki-ng.git third_party/contiki-ng
git -C third_party/contiki-ng checkout b6492b297e14e47917571023c278bf1c2e39e133
git -C third_party/contiki-ng submodule update --init tools/cooja
python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt

# Analytical part A1-A4 -> docs/figures/*.png, docs/analytical_results.json
.venv/bin/python analysis/analytical_a1_a4.py
```
Results and derivations: [`docs/analytical_a1_a4.md`](docs/analytical_a1_a4.md).

### Baseline simulation (B1/B2)
```bash
.venv/bin/python scenarios/topology.py        # regenerate scenarios/topo_dual_tsch_baseline.csc
.venv/bin/python scenarios/run_baseline.py    # headless Cooja, seeds 1 2 3 -> logs/
.venv/bin/python analysis/parse_baseline.py   # mean ± std -> docs/baseline_results.json, figures
```
Design and results: [`docs/baseline_results.md`](docs/baseline_results.md).
