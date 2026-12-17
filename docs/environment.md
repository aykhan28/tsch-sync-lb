# Environment and Reproducibility

All external dependencies live inside the project root. No system-wide or pre-existing Contiki-NG/Cooja installation is used.

## Pinned Sources

| Component | Location | Version / Commit |
|-----------|----------|------------------|
| Contiki-NG | `third_party/contiki-ng` | `b6492b297e14e47917571023c278bf1c2e39e133` (2026-12-09, `develop` HEAD at clone time) |
| Cooja (submodule) | `third_party/contiki-ng/tools/cooja` | `fabff3ee41eeeb6f3de7bd11f7c9cdf0a7d7dfc4` (2026-07-10) |

Re-create:
```bash
git clone https://github.com/contiki-ng/contiki-ng.git third_party/contiki-ng
git -C third_party/contiki-ng checkout b6492b297e14e47917571023c278bf1c2e39e133
git -C third_party/contiki-ng submodule update --init tools/cooja
```

## Host Toolchain

| Tool | Version |
|------|---------|
| OS | Ubuntu 24.04 on WSL2 (Linux 6.6.87.2) |
| Java | OpenJDK 21.0.13.1 |
| Gradle (Cooja wrapper) | 9.6.1 (Kotlin 2.3.21) |
| GCC (native, Cooja motes) | 13.3.0 |
| arm-none-eabi-gcc | 13.2.1 (20231009) |
| GNU Make | 4.3 |
| CMake | 3.28.3 |
| Apache Ant | 1.10.14 |
| Python | 3.12.3 |
| msp430-gcc | not installed (Sky/Z1 motes unavailable; Cooja native motes are used) |

## Python Virtual Environment (`.venv/`)

The host lacks `python3-venv`/`ensurepip`, so the environment is bootstrapped without root privileges using the system pip as an installer:
```bash
python3 -m venv --without-pip .venv
python3 -m pip --python .venv/bin/python install pip
.venv/bin/python -m pip install -r requirements.txt
```
Key packages (full pin list in `requirements.txt`): numpy 2.5.5, scipy 1.18.1, matplotlib 3.11.2, pandas 3.1.2.

## Cooja Verification

1. Build: `./gradlew --no-daemon jar` in `tools/cooja` → `BUILD SUCCESSFUL`, produces `build/libs/cooja.jar`.
2. Headless smoke simulation (RPL + TSCH, Cooja native motes, seed 1):
   ```bash
   cd third_party/contiki-ng
   tools/cooja/gradlew --no-watch-fs -p tools/cooja run \
     -Dslf4j.provider=ch.qos.logback.classic.spi.LogbackServiceProvider \
     --args="--no-gui --contiki=$PWD --logdir=<project>/logs/cooja_smoke --random-seed=1 \
             $PWD/tests/07-simulation-base/19-cooja-rpl-tsch.csc"
   ```
   Result: firmware built with 0 errors / 0 warnings, routing links 0 → 6 → 9, `TEST OK` at simulated time 120.549 s (≈ 5.3 s wall-clock).
