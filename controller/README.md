# controller/

`sdn_controller.js` is the SDN controller used by the synchronized scenarios. It runs in the Cooja
ScriptRunner (Nashorn, ECMAScript 5). `scenarios/topology.py` prepends `var CFG = {...}` (parameters from
`CONTROLLER_CFG`), substitutes the simulation length into `TIMEOUT(...)` and strips block comments
(Cooja's script parser cannot handle long comments) before embedding the script into the `.csc`.

## Backbone model

The controller is attached to both border routers (R1 = mote 13, R2 = mote 14) by a wired backbone,
modelled by the roots' serial lines. It reads only lines printed by the roots and writes only commands to
the roots. Commands are queued per root and written 100 ms apart, because Contiki's serial-line driver
passes every line to the application in one shared buffer. Commands for sensors are retransmitted every
4 s (at most 6 tries) until the matching `CTRL_ACK` arrives; a `SWITCH` is not retransmitted after its
target ASN (`CTRL_GIVEUP`).

## Root serial commands

| Command | Effect |
|---------|--------|
| `START` | create the TSCH network at ASN 0 now (both roots receive it in the same simulation step) |
| `PROBE <seq>` | root prints `SYNC_REPORT root=<net> seq=<seq> asn=<asn> nt_us=<us since ASN 0>` |
| `LINK <node> <opt> <peer> <ts> <ch>` | install a dedicated cell (opt 1 = TX, 2 = RX) in slotframe handle 1 |
| `UNLINK <node> <ts> <ch>` | remove a dedicated cell |
| `SWITCH <node> <net> <parent> <target_asn>` | node moves to network `<net>` and parent `<parent>` at `<target_asn>` |

Commands for another node are sent in-band (UDP port 5680) and acknowledged by that node; commands for the
root itself are applied locally.

## Controller log lines (pseudo mote ID 0)

`CTRL_START`, `SYNC_DIFF`, `SYNC_ALARM`, `CTRL_EVAL`, `CTRL_HOLD`, `CTRL_DECISION`, `CTRL_PATH`,
`PRE_RESERVE`, `PRE_RESERVE_FAIL`, `CTRL_TX`, `CTRL_GIVEUP`, `CTRL_DONE`.
