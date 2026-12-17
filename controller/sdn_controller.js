/*
 * tsch-sync-lb SDN controller (Cooja ScriptRunner, Nashorn / ECMAScript 5).
 *
 * The controller sits on a wired backbone behind the two border routers
 * (roots R1, R2). In Cooja the backbone is modelled by the roots' serial
 * lines: the controller ONLY reads lines printed by the roots and ONLY writes
 * commands to the roots. Everything else travels in-band (UDP) through the
 * TSCH networks:
 *   - telemetry   node -> root  (TELEM_RX, every 30 s)
 *   - data        node -> root  (DATA_RX, used to measure per-root load)
 *   - commands    root -> node  (CTRL_FWD: LINK / UNLINK / SWITCH)
 *   - acks        node -> root  (CTRL_ACK)
 *
 * Functions:
 *   B3  START both roots at the same instant (same ASN 0, aligned slots);
 *       every CFG.sync_period_s probe both roots and log SYNC_DIFF.
 *   B4  every CFG.eval_s compute the per-root delivered load over the last
 *       CFG.window_s and Jain's index J; if J < CFG.j_threshold pick the
 *       border subtree whose move maximizes the predicted J (CTRL_DECISION).
 *   B5  allocate non-conflicting dedicated cells (timeslot, channel offset)
 *       on the new uplink path and the reverse parent->node link, and
 *       install them CFG.pre_window_s before the switch (PRE_RESERVE).
 *   B6  send SWITCH with a common target ASN to the whole subtree.
 *   B7  CFG.partition: channel offsets {0,2} for R1 and {1,3} for R2.
 *
 * CFG (injected by scenarios/topology.py before this file) holds the
 * scenario parameters; this file must stay free of scenario constants.
 * Log lines written by the controller use the pseudo mote ID 0.
 */

var LOG_RE = new RegExp("^(" + CFG.log_tags.join("|") + ") ");
var ROOT_OF_NET = {1: CFG.root_r1, 2: CFG.root_r2};
var NET_OF_ROOT = {};
NET_OF_ROOT[CFG.root_r1] = 1;
NET_OF_ROOT[CFG.root_r2] = 2;
var rootMote = {1: sim.getMoteWithID(CFG.root_r1), 2: sim.getMoteWithID(CFG.root_r2)};

var started = false;
var t0_us = null;            /* global time of ASN 0 (R1 start) */
var probeSeq = 0;
var probes = {};             /* seq -> {1: {t, nt, asn}, 2: {...}} */
var nextProbe = CFG.start_s + CFG.sync_period_s;
var nextEval = CFG.ctrl_start_s;
var rx = [];                 /* recent DATA_RX: {t, root, src} */
var nodeNet = {};
var nodeParent = {};
var cells = [];              /* allocated dedicated cells */
var allocOf = {};            /* candidate node -> cells currently reserved for it */
var pending = null;
var lastMove = -1e9;

function clog(s) {
  log.log(time + " ID:0 " + s + "\n");
}

function nowS() {
  return time / 1e6;
}

function kv(line) {
  var out = {};
  var parts = line.split(" ");
  for(var i = 1; i < parts.length; i++) {
    var p = parts[i].split("=");
    if(p.length == 2) {
      out[p[0]] = p[1];
    }
  }
  return out;
}

function jain(a, b) {
  var s = a + b, q = a * a + b * b;
  return q > 0 ? (s * s) / (2 * q) : 1.0;
}

function fmt(x) {
  return (Math.round(x * 10000) / 10000).toString();
}

/*
 * Command transport. Contiki's serial-line driver hands every line to the
 * application in one static buffer, so lines written to a root within the
 * same instant overwrite each other: commands are queued per root and
 * written CFG.cmd_gap_ms apart. A command for a sensor is retransmitted
 * every CFG.retx_s until its CTRL_ACK arrives (at most CFG.max_tries).
 */
var cmdQ = {1: [], 2: []};
var outstanding = {};
var pumping = false;

function ackKey(node, type, b, c, d) {
  return node + ":" + type + ":" + b + ":" + c + ":" + d;
}

function sendRoot(net, cmd, key) {
  cmdQ[net].push({cmd: cmd, key: key});
  if(!pumping) {
    pumping = true;
    GENERATE_MSG(1, "ctrl-pump");
  }
}

function pump() {
  var more = false;
  for(var net = 1; net <= 2; net++) {
    var e = cmdQ[net].shift();
    if(e === undefined) {
      continue;
    }
    write(rootMote[net], e.cmd);
    clog("CTRL_TX net=" + net + " cmd=" + e.cmd.split(" ").join("_"));
    if(e.key !== null) {
      var o = outstanding[e.key];
      if(o === undefined) {
        outstanding[e.key] = {net: net, cmd: e.cmd, t: time, tries: 1};
      } else {
        o.t = time;
        o.tries += 1;
      }
    }
    more = more || cmdQ[net].length > 0;
  }
  if(more) {
    GENERATE_MSG(CFG.cmd_gap_ms, "ctrl-pump");
  } else {
    pumping = false;
  }
}

function retransmit() {
  for(var k in outstanding) {
    var o = outstanding[k];
    if(o.tries > 0 && time - o.t >= CFG.retx_s * 1e6) {
      var late = o.cmd.indexOf("SWITCH ") == 0 && pending !== null &&
                 (time - t0_us) / CFG.slot_us >= pending.target;
      if(o.tries >= CFG.max_tries || late) {
        clog("CTRL_GIVEUP cmd=" + o.cmd.split(" ").join("_"));
        delete outstanding[k];
      } else {
        o.t = time;
        var words = o.cmd.split(" ");
        sendRoot(words[0] == "SWITCH" ? o.net : netOf(parseInt(words[1], 10)), o.cmd, k);
      }
    }
  }
}

/* Dependent commands: a command with a dependency key is sent only after
 * the command with that key has been acknowledged (or given up) */
var waiting = [];

function queueDep(net, words, dep) {
  var k = keyOf(words);
  if(k !== null && outstanding[k] === undefined) {
    outstanding[k] = {net: net, cmd: words.join(" "), t: time, tries: 0};
  }
  waiting.push({net: net, words: words, dep: dep});
  advanceDeps();
  return k;
}

function advanceDeps() {
  var still = [];
  for(var i = 0; i < waiting.length; i++) {
    var w = waiting[i];
    if(w.dep === null || outstanding[w.dep] === undefined) {
      /* Route through the node's current network (it may have moved) */
      sendCmd(w.words[0] == "SWITCH" ? w.net : netOf(w.words[1]), w.words);
    } else {
      still.push(w);
    }
  }
  waiting = still;
}

function keyOf(words) {
  var node = words[1];
  if(NET_OF_ROOT[node] !== undefined) {
    return null;          /* applied locally by the root, no in-band ACK */
  }
  if(words[0] == "LINK") {
    return ackKey(node, 1, words[3], words[4], words[5]);
  } else if(words[0] == "UNLINK") {
    return ackKey(node, 2, 0, words[2], words[3]);
  } else if(words[0] == "SWITCH") {
    return ackKey(node, 3, words[3], 0, 0);
  }
  return null;
}

function sendCmd(net, words) {
  /* words: [verb, node, ...]; commands for a root are applied locally */
  var key = keyOf(words);
  sendRoot(net, words.join(" "), key);
  return key;
}

function netOf(id) {
  if(NET_OF_ROOT[id] !== undefined) {
    return NET_OF_ROOT[id];
  }
  return nodeNet[id];
}

/* ---------------------------------------------------------------- B3 sync */
function probe() {
  probeSeq++;
  probes[probeSeq] = {};
  write(rootMote[1], "PROBE " + probeSeq);
  write(rootMote[2], "PROBE " + probeSeq);
}

function onSyncReport(net, f) {
  var p = probes[f.seq];
  if(p === undefined) {
    return;
  }
  p[net] = {t: time, nt: parseFloat(f.nt_us), asn: f.asn};
  if(p[1] !== undefined && p[2] !== undefined) {
    /* Offset of each network's ASN-0 epoch w.r.t. the global reference */
    var diff = (p[2].t - p[2].nt) - (p[1].t - p[1].nt);
    clog("SYNC_DIFF t_ms=" + Math.round(time / 1000) + " r1_asn=" + p[1].asn +
         " r2_asn=" + p[2].asn + " diff_us=" + diff + " seq=" + f.seq);
    if(Math.abs(diff) > CFG.sync_alarm_us) {
      clog("SYNC_ALARM diff_us=" + diff + " threshold_us=" + CFG.sync_alarm_us);
    }
    delete probes[f.seq];
  }
}

/* ------------------------------------------------------ B4 load and Jain */
function measure() {
  var t = nowS(), w0 = t - CFG.window_s;
  var load = {1: 0, 2: 0}, src = {};
  var keep = [];
  for(var i = 0; i < rx.length; i++) {
    var r = rx[i];
    if(r.t >= w0) {
      keep.push(r);
      load[r.root] += 1;
      if(src[r.src] === undefined) {
        src[r.src] = {1: 0, 2: 0};
      }
      src[r.src][r.root] += 1;
    }
  }
  rx = keep;
  load[1] /= CFG.window_s;
  load[2] /= CFG.window_s;
  return {load: load, src: src};
}

function subtree(root, net) {
  var out = [root], changed = true;
  while(changed) {
    changed = false;
    for(var n in nodeParent) {
      var id = parseInt(n, 10);
      if(out.indexOf(id) < 0 && out.indexOf(nodeParent[n]) >= 0 && nodeNet[id] == net) {
        out.push(id);
        changed = true;
      }
    }
  }
  return out;
}

function evaluate() {
  var m = measure(), load = m.load, t = nowS();
  var J = jain(load[1], load[2]);
  clog("CTRL_EVAL t_ms=" + Math.round(time / 1000) + " j=" + fmt(J) +
       " load_r1=" + fmt(load[1]) + " load_r2=" + fmt(load[2]));
  if(pending !== null || t < CFG.ctrl_start_s || t - lastMove < CFG.cooldown_s ||
     J >= CFG.j_threshold) {
    return;
  }
  var over = load[1] > load[2] ? 1 : 2, under = 3 - over, best = null;
  for(var i = 0; i < CFG.candidates.length; i++) {
    var c = CFG.candidates[i];
    if(nodeNet[c.node] != over) {
      continue;
    }
    var sub = subtree(c.node, over), moved = 0;
    for(var k = 0; k < sub.length; k++) {
      var s = m.src[sub[k]];
      moved += s === undefined ? 0 : s[over] / CFG.window_s;
    }
    var nl = {};
    nl[over] = load[over] - moved;
    nl[under] = load[under] + moved;
    var pj = jain(nl[1], nl[2]);
    if(best === null || pj > best.pj) {
      best = {c: c, sub: sub, moved: moved, pj: pj};
    }
  }
  if(best === null || best.pj < J + CFG.min_gain) {
    clog("CTRL_HOLD t_ms=" + Math.round(time / 1000) + " j=" + fmt(J) +
         " best_pred_j=" + (best === null ? "na" : fmt(best.pj)));
    return;
  }
  decide(best, over, under, J);
}

/* ------------------------------------------------- B5 cell allocation */
function alloc(net, tx, rxn) {
  var chs = CFG.partition ? CFG.partition_choffs[net] : [0, 1, 2, 3];
  for(var ts = 1; ts < CFG.slotframe_len; ts++) {
    for(var j = 0; j < chs.length; j++) {
      var ch = chs[j], ok = true;
      for(var i = 0; i < cells.length && ok; i++) {
        var c = cells[i];
        if(c.ts == ts && (c.tx == tx || c.rx == tx || c.tx == rxn || c.rx == rxn)) {
          ok = false;     /* a node can use only one cell per timeslot */
        }
        if(c.ts == ts && c.ch == ch && (c.net == net || CFG.partition)) {
          ok = false;     /* (ts, ch) already used in this network */
        }
      }
      if(ok) {
        return {net: net, tx: tx, rx: rxn, ts: ts, ch: ch};
      }
    }
  }
  return null;
}

/* ------------------------------------------- B5/B6 pre-reserve + switch */
function decide(best, over, under, J) {
  var c = best.c;
  var targetAsn = Math.round((time + CFG.pre_window_s * 1e6 - t0_us) / CFG.slot_us);
  clog("CTRL_DECISION t_ms=" + Math.round(time / 1000) + " j=" + fmt(J) +
       " pred_j=" + fmt(best.pj) + " moved_load=" + fmt(best.moved) +
       " move=" + c.node + " subtree=" + best.sub.join(",") + " from=R" + over +
       " to=R" + under + " parent=" + c.parents[under] + " target_asn=" + targetAsn +
       " pre_window_ms=" + CFG.pre_window_s * 1000);

  /* New uplink path: node -> new parent -> ... -> root, from telemetry */
  var path = [c.node, c.parents[under]];
  while(path.length < 16 && NET_OF_ROOT[path[path.length - 1]] === undefined) {
    var up = nodeParent[path[path.length - 1]];
    if(up === undefined || up == 0) {
      break;
    }
    path.push(up);
  }
  clog("CTRL_PATH to=R" + under + " path=" + path.join(","));
  var links = [];
  for(var i = 0; i + 1 < path.length; i++) {
    links.push([path[i], path[i + 1]]);      /* uplink cells */
  }
  links.push([path[1], path[0]]);            /* new parent -> node (DIO, ACKs, control) */
  /* Subtree edges keep their parent but move to the other network: reserve
   * both directions there as well (child data, DIS/DIO, ACKs) */
  for(var e = 0; e < best.sub.length; e++) {
    var child = best.sub[e];
    if(child != c.node && nodeParent[child] !== undefined) {
      links.push([child, nodeParent[child]]);
      links.push([nodeParent[child], child]);
    }
  }

  var reserved = [];
  /* SWITCH first: it is the only command that must arrive before the target
   * ASN (a subtree node that misses it is orphaned); cells may complete later
   * because the shared cell remains a fallback */
  for(var k = 0; k < best.sub.length; k++) {
    var n = best.sub[k];
    var parent = n == c.node ? c.parents[under] : nodeParent[n];
    queueDep(over, ["SWITCH", n, under, parent, targetAsn], null);
  }
  for(var l = 0; l < links.length; l++) {
    var tx = links[l][0], rxn = links[l][1];
    var cell = alloc(under, tx, rxn);
    if(cell === null) {
      clog("PRE_RESERVE_FAIL tx=" + tx + " rx=" + rxn);
      continue;
    }
    cells.push(cell);
    reserved.push(cell);
    clog("PRE_RESERVE net=R" + under + " tx=" + tx + " rx=" + rxn + " ts=" + cell.ts +
         " ch=" + cell.ch + " target_asn=" + targetAsn);
    /* Receiver first: once a sender has a dedicated TX cell to a neighbour,
     * TSCH no longer uses the shared cell for it, so a TX cell installed
     * before the peer's RX cell could block the command installing it. */
    var rk = queueDep(netOf(rxn), ["LINK", rxn, 2, tx, cell.ts, cell.ch], null);
    queueDep(netOf(tx), ["LINK", tx, 1, rxn, cell.ts, cell.ch], rk);
  }
  pending = {node: c.node, sub: best.sub, to: under, target: targetAsn,
             old: allocOf[c.node] || [], cells: reserved};
  lastMove = nowS();
}

function complete(t) {
  clog("CTRL_DONE node=" + pending.node + " to=R" + pending.to + " t_ms=" + Math.round(t / 1000));
  /* Release the cells of the previous move of this subtree */
  /* Sender side first (reverse order of installation, same reason) */
  for(var i = 0; i < pending.old.length; i++) {
    var c = pending.old[i];
    var tk = queueDep(netOf(c.tx), ["UNLINK", c.tx, c.ts, c.ch], null);
    queueDep(netOf(c.rx), ["UNLINK", c.rx, c.ts, c.ch], tk);
    cells.splice(cells.indexOf(c), 1);
  }
  allocOf[pending.node] = pending.cells;
  pending = null;
}

/* ------------------------------------------------------------ dispatch */
function onRootLine(rootId, line) {
  var net = NET_OF_ROOT[rootId];
  var f = kv(line);
  if(line.indexOf("DATA_RX ") == 0) {
    var s = parseInt(f.src, 10);
    rx.push({t: nowS(), root: net, src: s});
    nodeNet[s] = net;
    if(pending !== null && s == pending.node && net == pending.to &&
       (time - t0_us) / CFG.slot_us >= pending.target) {
      complete(time);
    }
  } else if(line.indexOf("TELEM_RX ") == 0) {
    nodeNet[parseInt(f.node, 10)] = parseInt(f.net, 10);
    nodeParent[f.node] = parseInt(f.parent, 10);
  } else if(line.indexOf("CTRL_ACK ") == 0) {
    delete outstanding[ackKey(f.node, f.type, f.b, f.c, f.d)];
    advanceDeps();
  } else if(line.indexOf("SYNC_REPORT ") == 0) {
    onSyncReport(net, f);
  } else if(line.indexOf("ROOT_START ") == 0 && net == 1) {
    t0_us = time;
  }
}

function onTick() {
  var t = nowS();
  if(!started && t >= CFG.start_s) {
    write(rootMote[1], "START");
    write(rootMote[2], "START");
    clog("CTRL_START t_ms=" + Math.round(time / 1000));
    started = true;
  }
  if(started && t >= nextProbe) {
    probe();
    nextProbe += CFG.sync_period_s;
  }
  retransmit();
  advanceDeps();
  if(t0_us !== null && t >= nextEval) {
    evaluate();
    nextEval += CFG.eval_s;
  }
}

/* ---------------------------------------------------------- main loop */
TIMEOUT(@SIM_END_MS@, log.testOK()); /* literal substituted by topology.py */
GENERATE_MSG(1000, "ctrl-tick");
while(true) {
  if(msg == "ctrl-tick") {
    onTick();
    GENERATE_MSG(1000, "ctrl-tick");
  } else if(msg == "ctrl-pump") {
    pump();
  } else {
    if(LOG_RE.test(msg)) {
      log.log(time + " ID:" + id + " " + msg + "\n");
    }
    if(NET_OF_ROOT[id] !== undefined) {
      onRootLine(id, msg);
    }
  }
  YIELD();
}
