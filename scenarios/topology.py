#!/usr/bin/env python3
"""Single source of truth for the dual-TSCH topology and all Cooja scenarios.

Running this module regenerates every scenarios/topo_dual_tsch_<name>.csc.
The analysis scripts import the same coordinates to draw the topology.

Scenarios (identical topology, radio model and traffic):
  baseline         unsynchronized roots, node-triggered break-before-make
  sync_unpart      synchronized roots, SDN make-before-break, no partitioning
  sync_part        synchronized roots, SDN make-before-break, partitioned offsets
  dynamic_reverse  sync_part + application rates swapped at t = 800 s (1500 s)

Usage: ./.venv/bin/python scenarios/topology.py
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
ROOT_DIR = HERE.parent
CONTROLLER_JS = ROOT_DIR / "controller" / "sdn_controller.js"

# UDGM: Distance Loss parameters (fixed for every experiment)
TX_RANGE_M = 50.0
INT_RANGE_M = 100.0
SUCCESS_RATIO_TX = 1.0
SUCCESS_RATIO_RX = 1.0

SIM_DURATION_S = 1200
MOTE_STARTUP_DELAY_US = 1_000_000
HANDOFF_TIME_S = 450

ROOT_R1 = 13
ROOT_R2 = 14

# mote id -> (x, y) in metres. Odd sensors belong to R1, even sensors to R2.
POSITIONS: dict[int, tuple[float, float]] = {
    ROOT_R1: (0.0, 0.0),
    5: (40.0, 0.0),     # R1 hop 1
    9: (0.0, 40.0),     # R1 hop 1
    11: (0.0, -40.0),   # R1 hop 1
    7: (40.0, 40.0),    # R1 hop 2
    1: (80.0, 0.0),     # R1 hop 2, border parent (in range of node 4)
    3: (80.0, -40.0),   # R1 hop 3, reachable only through node 1
    ROOT_R2: (200.0, 0.0),
    6: (160.0, 0.0),    # R2 hop 1
    10: (200.0, 40.0),  # R2 hop 1
    12: (200.0, -40.0), # R2 hop 1
    8: (160.0, -40.0),  # R2 hop 2
    4: (120.0, 0.0),    # R2 hop 2, border node to be handed off
    2: (120.0, 40.0),   # R2 hop 3, reachable only through node 4
}

ROOTS = [ROOT_R1, ROOT_R2]
SENSORS = sorted(i for i in POSITIONS if i not in ROOTS)

MOTE_INTERFACES = [
    "org.contikios.cooja.interfaces.Position",
    "org.contikios.cooja.interfaces.Battery",
    "org.contikios.cooja.contikimote.interfaces.ContikiVib",
    "org.contikios.cooja.contikimote.interfaces.ContikiMoteID",
    "org.contikios.cooja.contikimote.interfaces.ContikiRS232",
    "org.contikios.cooja.contikimote.interfaces.ContikiBeeper",
    "org.contikios.cooja.interfaces.RimeAddress",
    "org.contikios.cooja.interfaces.IPAddress",
    "org.contikios.cooja.contikimote.interfaces.ContikiRadio",
    "org.contikios.cooja.contikimote.interfaces.ContikiButton",
    "org.contikios.cooja.contikimote.interfaces.ContikiPIR",
    "org.contikios.cooja.contikimote.interfaces.ContikiClock",
    "org.contikios.cooja.contikimote.interfaces.ContikiLED",
    "org.contikios.cooja.contikimote.interfaces.ContikiCFS",
    "org.contikios.cooja.interfaces.Mote2MoteRelations",
    "org.contikios.cooja.interfaces.MoteAttributes",
]

LOG_TAGS = ["BOOT", "DATA_TX", "DATA_RX", "TELEM", "TELEM_RX", "TSCH_JOINED", "TSCH_LEFT",
            "HANDOFF_START", "HANDOFF_DONE", "REJOIN_DONE", "SUBTREE_SWITCH",
            "SWITCH_SCHEDULED", "PRE_RESERVE", "UNLINK", "CTRL_FWD", "CTRL_ACK",
            "SYNC_REPORT", "ROOT_START", "ROOT_STAT", "RATE_CHANGE"]

SCENARIOS: dict[str, dict] = {
    "baseline": {"mode": 0, "partition": 0, "reverse_s": 0, "sim_s": SIM_DURATION_S,
                 "title": "dual TSCH baseline (unsynchronized, break-before-make)"},
    "sync_unpart": {"mode": 1, "partition": 0, "reverse_s": 0, "sim_s": SIM_DURATION_S,
                    "title": "synchronized SDN make-before-break, unpartitioned"},
    "sync_part": {"mode": 1, "partition": 1, "reverse_s": 0, "sim_s": SIM_DURATION_S,
                  "title": "synchronized SDN make-before-break, partitioned"},
    "dynamic_reverse": {"mode": 1, "partition": 1, "reverse_s": 800, "sim_s": 1500,
                        "title": "synchronized SDN MBB, partitioned, load reversal at 800 s"},
}

# SDN controller parameters (shared by all synchronized scenarios)
CONTROLLER_CFG = {
    "root_r1": ROOT_R1,
    "root_r2": ROOT_R2,
    "start_s": 2,              # common START of both roots (all motes booted <= 1 s)
    "sync_period_s": 4,        # A3: re-sync / monitoring period
    "sync_alarm_us": 550,      # A3: half of the one-sided guard (TsRxWait / 4)
    "ctrl_start_s": HANDOFF_TIME_S - 20,  # first evaluation: switch at 450 s as in baseline
    "pre_window_s": 20,        # SWITCH + cells sent 20 s (2000 slots, ~285 slotframes) ahead
    "eval_s": 10,
    "window_s": 60,
    "j_threshold": 0.9,
    "min_gain": 0.05,
    "cooldown_s": 120,
    "slot_us": 10000,
    "cmd_gap_ms": 100,         # spacing of serial commands to one root
    "retx_s": 4,               # command retransmission timeout (>= in-band RTT)
    "max_tries": 6,
    "slotframe_len": 7,
    "partition_choffs": {"1": [0, 2], "2": [1, 3]},
    # Border subtree roots and their candidate parent in each network
    "candidates": [{"node": 4, "parents": {"1": 1, "2": 6}}],
    "log_tags": LOG_TAGS,
}


def home_net(mote_id: int) -> int:
    if mote_id == ROOT_R1:
        return 1
    if mote_id == ROOT_R2:
        return 2
    return 1 if mote_id % 2 else 2


def distance(a: int, b: int) -> float:
    (xa, ya), (xb, yb) = POSITIONS[a], POSITIONS[b]
    return math.hypot(xa - xb, ya - yb)


def links(max_range: float = TX_RANGE_M) -> list[tuple[int, int]]:
    ids = sorted(POSITIONS)
    return [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:] if distance(a, b) <= max_range]


def csc_path(name: str) -> Path:
    return HERE / f"topo_dual_tsch_{name}.csc"


def _defines(sc: dict) -> str:
    d = [f"SYNC_LB_MODE={sc['mode']}", f"SYNC_LB_PARTITION={sc['partition']}"]
    if sc["reverse_s"]:
        d.append(f"SYNC_LB_REVERSE_TIME_S={sc['reverse_s']}")
    return " DEFINES=" + ",".join(d)


def _mote_type(name: str, source: str, mote_ids: list[int], extra_make: str) -> str:
    ifaces = "\n".join(f"      <moteinterface>{i}</moteinterface>" for i in MOTE_INTERFACES)
    motes = []
    for mid in mote_ids:
        x, y = POSITIONS[mid]
        motes.append(f"""      <mote>
        <interface_config>
          org.contikios.cooja.interfaces.Position
          <pos x="{x}" y="{y}" />
        </interface_config>
        <interface_config>
          org.contikios.cooja.contikimote.interfaces.ContikiMoteID
          <id>{mid}</id>
        </interface_config>
      </mote>""")
    return f"""    <motetype>
      org.contikios.cooja.contikimote.ContikiMoteType
      <description>{name}</description>
      <source>[CONFIG_DIR]/../src/{source}.c</source>
      <commands>$(MAKE) TARGET=cooja clean
$(MAKE) -j$(CPUS) {source}.cooja TARGET=cooja{extra_make}</commands>
{ifaces}
{chr(10).join(motes)}
    </motetype>"""


def _logger_script(sim_s: int) -> str:
    tags = "|".join(LOG_TAGS)
    return f"""TIMEOUT({sim_s * 1000}, log.testOK());
var re = /^({tags}) /;
while(true) {{
  if(re.test(msg)) {{
    log.log(time + " ID:" + id + " " + msg + "\\n");
  }}
  YIELD();
}}"""


def _controller_script(sc: dict) -> str:
    cfg = dict(CONTROLLER_CFG, partition=sc["partition"], sim_end_ms=sc["sim_s"] * 1000)
    body = CONTROLLER_JS.read_text().replace("@SIM_END_MS@", str(sc["sim_s"] * 1000))
    # Cooja's ScriptParser strips /* */ comments with a recursive regex that
    # overflows the Java stack on long comments: strip them here instead.
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    return f"var CFG = {json.dumps(cfg)};\n{body}"


def render_csc(name: str) -> str:
    sc = SCENARIOS[name]
    extra = _defines(sc)
    script = _logger_script(sc["sim_s"]) if sc["mode"] == 0 else _controller_script(sc)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- Generated by scenarios/topology.py - do not edit by hand. -->
<simconf version="2022112801">
  <simulation>
    <title>tsch-sync-lb {escape(sc['title'])}</title>
    <randomseed>1</randomseed>
    <motedelay_us>{MOTE_STARTUP_DELAY_US}</motedelay_us>
    <radiomedium>
      org.contikios.cooja.radiomediums.UDGM
      <transmitting_range>{TX_RANGE_M}</transmitting_range>
      <interference_range>{INT_RANGE_M}</interference_range>
      <success_ratio_tx>{SUCCESS_RATIO_TX}</success_ratio_tx>
      <success_ratio_rx>{SUCCESS_RATIO_RX}</success_ratio_rx>
    </radiomedium>
    <events>
      <logoutput>40000</logoutput>
    </events>
{_mote_type("tsch-sync-lb root (R1/R2)", "tsch-root", ROOTS, extra)}
{_mote_type("tsch-sync-lb sensor", "tsch-node", SENSORS, extra)}
  </simulation>
  <plugin>
    org.contikios.cooja.plugins.ScriptRunner
    <plugin_config>
      <script>{escape(script)}</script>
      <active>true</active>
    </plugin_config>
    <bounds x="0" y="0" height="700" width="600" />
  </plugin>
</simconf>
"""


def main() -> None:
    for name in SCENARIOS:
        csc_path(name).write_text(render_csc(name))
        print(f"wrote {csc_path(name).relative_to(ROOT_DIR)}")
    print(f"{len(POSITIONS)} motes, {len(links())} TX links (<= {TX_RANGE_M:g} m)")
    for a, b in links():
        cross = home_net(a) != home_net(b)
        print(f"  {a:>2} - {b:>2}  {distance(a, b):5.1f} m{'  (cross-network)' if cross else ''}")


if __name__ == "__main__":
    main()
