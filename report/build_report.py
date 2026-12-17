#!/usr/bin/env python3
"""Typeset report/aykhan_shirinzade_odev2.tex into a PDF without a TeX engine.

The report source is ordinary LaTeX (it also compiles with pdflatex/xelatex).
This script implements the restricted subset the source uses, so that the PDF
can be produced in the isolated environment, where no TeX distribution is
installed, using only matplotlib (already pinned in requirements.txt):

  preamble : \\title, \\author (lines separated by \\\\), \\date
  blocks   : \\section, \\subsection, paragraphs, abstract, itemize/enumerate,
             figure (\\includegraphics[width=x\\linewidth], \\caption, \\label),
             table (\\caption, \\label, tabular with l/c/r/p{} columns, \\hline),
             display math \\[ ... \\], thebibliography/\\bibitem
  inline   : \\textbf, \\emph, \\textit, \\texttt, \\url, $math$ (matplotlib
             mathtext), \\cite, \\ref, ~, \\%, \\_, \\&, \\#, --, ---, ``'', \\ldots

Layout: A4, single column, justified text, numbered sections, figures and
tables numbered in source order, floats deferred to the next page when they
do not fit, page numbers in the footer.

Usage: ./.venv/bin/python report/build_report.py [--tex FILE] [--out FILE]
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.image as mpimg  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402
from matplotlib.textpath import text_to_path  # noqa: E402

HERE = Path(__file__).resolve().parent

# ----------------------------------------------------------------- geometry (pt)
PAGE_W, PAGE_H = 595.28, 841.89          # A4
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 56.0, 52.0, 56.0
TEXT_W = PAGE_W - 2 * MARGIN_X
BODY_PT = 9.6
LEAD = 1.27                              # line height / font size
PAR_SKIP = 3.2
FLOAT_SKIP = 7.0
CAPTION_GAP = 7.0                        # space between a figure image and its caption

plt.rcParams["mathtext.fontset"] = "stix"
# Embed TrueType (Type 42) fonts: crisp glyphs and correct text extraction
plt.rcParams["pdf.fonttype"] = 42
# Unhinted glyphs in the PNG previews so that they match the PDF metrics
plt.rcParams["text.hinting"] = "none"
FAMILY = {"rm": "STIXGeneral", "tt": "DejaVu Sans Mono"}
_fp_cache: dict = {}


def fprop(style: str, size: float) -> FontProperties:
    key = (style, size)
    if key not in _fp_cache:
        fam = FAMILY["tt"] if "tt" in style else FAMILY["rm"]
        _fp_cache[key] = FontProperties(
            family=fam, size=size * (0.86 if "tt" in style else 1.0),
            weight="bold" if "bf" in style else "normal",
            style="italic" if "it" in style else "normal")
    return _fp_cache[key]


_w_cache: dict = {}


def text_width(s: str, style: str, size: float, math: bool) -> float:
    """Advance width in pt from unhinted outlines (matches the PDF backend)."""
    key = (s, style, size, math)
    if key not in _w_cache:
        if s.strip() == "" and not math:
            # TextToPath ignores pure whitespace: measure it between two glyphs
            w = (text_to_path.get_text_width_height_descent("x" + s + "x", fprop(style, size), ismath=False)[0]
                 - text_to_path.get_text_width_height_descent("xx", fprop(style, size), ismath=False)[0])
        else:
            w, _, _ = text_to_path.get_text_width_height_descent(s, fprop(style, size), ismath=math)
        _w_cache[key] = w
    return _w_cache[key]


# ----------------------------------------------------------------- inline parsing
@dataclass
class Piece:
    text: str
    style: str = "rm"        # rm | bf | it | bfit | tt
    math: bool = False


SIMPLE = [("---", "\u2014"), ("--", "\u2013"), ("``", "\u201c"), ("''", "\u201d"),
          ("\\%", "%"), ("\\_", "_"), ("\\&", "&"), ("\\#", "#"), ("\\ldots", "\u2026"),
          ("\\textmu", "\u00b5"), ("\\,", "\u2009"), ("\\quad", "\u2003"), ("\\{", "{"), ("\\}", "}"), ("~", "\u00a0"), ("\\\\", "\n")]


def read_group(s: str, i: int) -> tuple[str, int]:
    """s[i] == '{': return group content and index after the closing brace."""
    depth, j = 0, i
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    raise ValueError(f"unbalanced braces near: {s[i:i + 60]!r}")


class Refs:
    def __init__(self) -> None:
        self.labels: dict[str, str] = {}
        self.cites: dict[str, int] = {}


def parse_inline(s: str, refs: Refs, style: str = "rm") -> list[Piece]:
    out: list[Piece] = []
    buf: list[str] = []

    def flush():
        if buf:
            out.append(Piece("".join(buf), style))
            buf.clear()

    i = 0
    while i < len(s):
        c = s[i]
        if c == "$":
            flush()
            j = s.index("$", i + 1)
            if s[i + 1:j].strip() == "\\pm":
                # STIX text glyph: same weight and baseline as the surrounding digits
                out.append(Piece("\u00b1", style))
            else:
                out.append(Piece(s[i:j + 1], style, math=True))
            i = j + 1
            continue
        if c == "\\":
            m = re.match(r"\\(textbf|emph|textit|texttt|url|cite|ref|mbox)\{", s[i:])
            if m:
                flush()
                inner, j = read_group(s, i + len(m.group(0)) - 1)
                cmd = m.group(1)
                if cmd == "textbf":
                    out += parse_inline(inner, refs, "bfit" if "it" in style else "bf")
                elif cmd in ("emph", "textit"):
                    out += parse_inline(inner, refs, "bfit" if "bf" in style else "it")
                elif cmd in ("texttt", "url"):
                    out += parse_inline(inner, refs, "tt")
                elif cmd == "mbox":
                    out += parse_inline(inner, refs, style)
                elif cmd == "cite":
                    nums = [str(refs.cites.get(k.strip(), "?")) for k in inner.split(",")]
                    out.append(Piece("[" + ", ".join(nums) + "]", style))
                elif cmd == "ref":
                    out.append(Piece(refs.labels.get(inner, "??"), style))
                i = j
                continue
            for a, b in SIMPLE:
                if s.startswith(a, i):
                    buf.append(b)
                    i += len(a)
                    break
            else:
                m = re.match(r"\\[a-zA-Z]+\s*", s[i:])
                raise ValueError(f"unsupported command {m.group(0) if m else s[i:i + 10]!r}")
            continue
        for a, b in SIMPLE:
            if not a.startswith("\\") and s.startswith(a, i):
                buf.append(b)
                i += len(a)
                break
        else:
            buf.append(c)
            i += 1
    flush()
    return out


def words_of(pieces: list[Piece]) -> list[list[Piece] | str]:
    """Split pieces at (breakable) whitespace; '\\n' entries force a line break."""
    words: list = []
    cur: list[Piece] = []
    for p in pieces:
        if p.math:
            cur.append(p)
            continue
        parts = re.split(r"(\s)", p.text)
        for part in parts:
            if part == "\n":
                if cur:
                    words.append(cur)
                    cur = []
                words.append("\n")
            elif part in (" ", "\t", "\r"):
                if cur:
                    words.append(cur)
                    cur = []
            elif part:
                cur.append(Piece(part.replace("\u00a0", " "), p.style))
    if cur:
        words.append(cur)
    return words


def word_width(w: list[Piece], size: float) -> float:
    return sum(text_width(p.text, p.style, size, p.math) for p in w)


# ----------------------------------------------------------------- block parsing
@dataclass
class Block:
    kind: str
    data: dict = field(default_factory=dict)


def strip_comments(tex: str) -> str:
    return "\n".join(re.sub(r"(?<!\\)%.*$", "", ln) for ln in tex.splitlines())


def parse_blocks(body: str) -> list[Block]:
    blocks: list[Block] = []
    pos = 0
    env_re = re.compile(r"\\begin\{(figure\*?|table\*?|itemize|enumerate|thebibliography|abstract)\}")
    cmd_re = re.compile(r"\\(section|subsection)\*?\{")
    par: list[str] = []

    def flush_par():
        text = " ".join(" ".join(par).split())
        if text:
            blocks.append(Block("par", {"text": text}))
        par.clear()

    lines = body.split("\n")
    text = "\n".join(lines)
    while pos < len(text):
        m_env = env_re.search(text, pos)
        m_cmd = cmd_re.search(text, pos)
        m_dm = re.compile(r"\\\[").search(text, pos)
        m_np = re.compile(r"\\(newpage|clearpage|maketitle)").search(text, pos)
        cands = [m for m in (m_env, m_cmd, m_dm, m_np) if m]
        nxt = min(cands, key=lambda m: m.start()) if cands else None
        chunk = text[pos:nxt.start() if nxt else len(text)]
        for para in re.split(r"\n\s*\n", chunk):
            par.append(para.strip())
            flush_par()
        if nxt is None:
            break
        flush_par()
        if nxt is m_cmd:
            content, end = read_group(text, nxt.end() - 1)
            blocks.append(Block(nxt.group(1), {"text": content, "star": "*" in nxt.group(0)}))
            pos = end
        elif nxt is m_dm:
            end = text.index("\\]", nxt.end())
            blocks.append(Block("dmath", {"text": " ".join(text[nxt.end():end].split())}))
            pos = end + 2
        elif nxt is m_np:
            blocks.append(Block(nxt.group(1)))
            pos = nxt.end()
        else:
            env = nxt.group(1)
            end_tag = "\\end{" + env + "}"
            end = text.index(end_tag, nxt.end())
            inner = text[nxt.end():end]
            pos = end + len(end_tag)
            blocks.append(parse_env(env.rstrip("*"), inner))
    return blocks


def parse_env(env: str, inner: str) -> Block:
    if env in ("itemize", "enumerate"):
        items = [" ".join(x.split()) for x in re.split(r"\\item\s", inner)[1:]]
        return Block(env, {"items": items})
    if env == "abstract":
        return Block("abstract", {"text": " ".join(inner.split())})
    if env == "thebibliography":
        inner = re.sub(r"^\s*\{[^}]*\}", "", inner)
        items = []
        for part in re.split(r"\\bibitem\{", inner)[1:]:
            key, rest = part.split("}", 1)
            items.append((key.strip(), " ".join(rest.split())))
        return Block("bib", {"items": items})
    d: dict = {}
    m = re.search(r"\\caption\{", inner)
    if m:
        d["caption"], _ = read_group(inner, m.end() - 1)
        d["caption"] = " ".join(d["caption"].split())
    m = re.search(r"\\label\{([^}]*)\}", inner)
    d["label"] = m.group(1) if m else None
    if env == "figure":
        imgs = re.findall(r"\\includegraphics\[width=([\d.]+)\\(?:linewidth|textwidth)\]\{([^}]*)\}", inner)
        d["images"] = [(float(w), p) for w, p in imgs]
        return Block("figure", d)
    m = re.search(r"\\begin\{tabular\}\{", inner)
    spec, j = read_group(inner, m.end() - 1)
    body = inner[j:inner.index("\\end{tabular}")]
    d["cols"] = re.findall(r"p\{([\d.]+)\\linewidth\}|([lcr])", spec)
    rows, hl = [], []
    for raw in re.split(r"\\\\", body):
        n_hl = raw.count("\\hline")
        raw = raw.replace("\\hline", "").strip()
        if n_hl:
            hl.append(len(rows))
        if raw:
            rows.append([" ".join(c.split()) for c in re.split(r"(?<!\\)&", raw)])
    d["rows"], d["hlines"] = rows, hl
    m = re.search(r"\\small|\\footnotesize", inner)
    d["size"] = {"\\small": 8.6, "\\footnotesize": 7.9}.get(m.group(0) if m else "", 8.9)
    return Block("table", d)


# ----------------------------------------------------------------- typesetter
class Doc:
    def __init__(self, out: Path, base: Path, refs: Refs, preview: Path | None = None) -> None:
        self.preview = preview
        self.pdf = PdfPages(out, metadata={"Title": "", "Author": ""})
        self.base = base
        self.refs = refs
        self.page_no = 0
        self.fig = None
        self.y = 0.0
        self.deferred: list[Block] = []
        self.new_page()

    # -- page handling
    def new_page(self) -> None:
        if self.fig is not None:
            self.footer()
            self.emit()
        self.fig = plt.figure(figsize=(PAGE_W / 72, PAGE_H / 72), dpi=72)
        self.page_no += 1
        self.y = MARGIN_TOP
        pend, self.deferred = self.deferred, []
        for b in pend:
            self.place_float(b)

    def emit(self) -> None:
        """Write the current page to the PDF (and optionally a PNG preview)."""
        self.pdf.savefig(self.fig)
        if self.preview is not None:
            self.preview.mkdir(parents=True, exist_ok=True)
            self.fig.savefig(self.preview / f"page{self.page_no:02d}.png", dpi=110)
        plt.close(self.fig)

    def footer(self) -> None:
        self.put(PAGE_W / 2, PAGE_H - MARGIN_BOTTOM / 2, str(self.page_no), "rm", 8.5, False, "center")

    def space_left(self) -> float:
        return PAGE_H - MARGIN_BOTTOM - self.y

    def need(self, h: float) -> None:
        if h > self.space_left():
            self.new_page()

    def put(self, x, y, s, style, size, math, ha="left") -> None:
        self.fig.text(x / PAGE_W, 1 - y / PAGE_H, s, fontproperties=fprop(style, size),
                      ha=ha, va="baseline", usetex=False)

    def finish(self, meta: dict) -> None:
        self.footer()
        self.emit()
        info = self.pdf.infodict()
        info["Title"] = meta.get("title", "")
        info["Author"] = meta.get("author", "")
        self.pdf.close()

    # -- text
    def lines_of(self, pieces: list[Piece], width: float, size: float, indent: float = 0.0):
        words = words_of(pieces)
        space = text_width(" ", "rm", size, False)
        lines, cur, cur_w = [], [], 0.0
        avail = width - indent
        for w in words:
            if w == "\n":
                lines.append((cur, True))
                cur, cur_w = [], 0.0
                avail = width
                continue
            ww = word_width(w, size)
            if cur and cur_w + space + ww > avail:
                lines.append((cur, False))
                cur, cur_w = [], 0.0
                avail = width
            cur_w += (space if cur else 0) + ww
            cur.append(w)
        if cur:
            lines.append((cur, True))
        return lines

    def draw_line(self, words, x0, width, size, justify) -> None:
        space = text_width(" ", "rm", size, False)
        widths = [word_width(w, size) for w in words]
        gap = space
        if justify and len(words) > 1:
            gap = (width - sum(widths)) / (len(words) - 1)
            gap = min(gap, space * 3.0)
        x = x0
        for w, ww in zip(words, widths):
            px = x
            for p in w:
                self.put(px, self.y, p.text, p.style, size, p.math)
                px += text_width(p.text, p.style, size, p.math)
            x += ww + gap

    def paragraph(self, pieces, size=BODY_PT, x0=MARGIN_X, width=TEXT_W, indent=0.0,
                  justify=True, align="left", first_x=None) -> None:
        lh = size * LEAD
        lines = self.lines_of(pieces, width, size, indent)
        for k, (words, last) in enumerate(lines):
            if self.y + lh > PAGE_H - MARGIN_BOTTOM:
                self.new_page()
            self.y += lh
            xi = x0 + (indent if k == 0 else 0.0)
            if align == "center":
                w = sum(word_width(x, size) for x in words) + text_width(" ", "rm", size, False) * (len(words) - 1)
                xi = x0 + (width - w) / 2
                self.draw_line(words, xi, w, size, False)
            else:
                self.draw_line(words, xi, width - (indent if k == 0 else 0), size, justify and not last)
        self.y += PAR_SKIP

    # -- floats
    def float_height(self, b: Block) -> float:
        if b.kind == "figure":
            h = 0.0
            for w, path in b.data["images"]:
                img = mpimg.imread(self.base / path)
                h += w * TEXT_W * img.shape[0] / img.shape[1] + CAPTION_GAP
            cap = self.lines_of(self.caption_pieces(b), TEXT_W, 8.4)
            return h + len(cap) * 8.4 * LEAD + FLOAT_SKIP * 2
        return self.table_layout(b)["height"] + FLOAT_SKIP * 2

    def caption_pieces(self, b: Block) -> list[Piece]:
        name = "Şekil" if b.kind == "figure" else "Tablo"
        return [Piece(f"{name} {b.data['num']}: ", "bf")] + parse_inline(b.data.get("caption", ""), self.refs)

    def float_block(self, b: Block) -> None:
        h = self.float_height(b)
        if h <= self.space_left() and not self.deferred:
            self.place_float(b)
        elif self.y <= MARGIN_TOP + 1:
            self.place_float(b)
        else:
            self.deferred.append(b)

    def place_float(self, b: Block) -> None:
        h = self.float_height(b)
        if h > self.space_left() and self.y > MARGIN_TOP + 1:
            self.deferred.append(b)
            return
        self.y += FLOAT_SKIP
        if b.kind == "figure":
            for w, path in b.data["images"]:
                img = mpimg.imread(self.base / path)
                iw = w * TEXT_W
                ih = iw * img.shape[0] / img.shape[1]
                x = MARGIN_X + (TEXT_W - iw) / 2
                ax = self.fig.add_axes([x / PAGE_W, 1 - (self.y + ih) / PAGE_H, iw / PAGE_W, ih / PAGE_H])
                # interpolation="none" makes the PDF backend embed the PNG at its native
                # resolution (300 DPI) instead of resampling it to the 72 DPI page canvas
                ax.imshow(img, interpolation="none", aspect="auto")
                ax.axis("off")
                self.y += ih + CAPTION_GAP
            self.paragraph(self.caption_pieces(b), size=8.4, justify=True)
        else:
            self.paragraph(self.caption_pieces(b), size=8.4, justify=True)
            self.draw_table(b)
        self.y += FLOAT_SKIP - PAR_SKIP

    def table_layout(self, b: Block) -> dict:
        size = b.data["size"]
        rows = [[parse_inline(c, self.refs) for c in r] for r in b.data["rows"]]
        ncol = max(len(r) for r in rows)
        cols = b.data["cols"][:ncol]
        pad = 4.0
        natural = [0.0] * ncol
        for r in rows:
            for k, c in enumerate(r):
                if not cols[k][0]:
                    natural[k] = max(natural[k], sum(word_width(w, size) for w in words_of(c) if w != "\n")
                                     + text_width(" ", "rm", size, False) * (len(words_of(c)) - 1) + 2 * pad + 1.5)
        widths = [float(cols[k][0]) * TEXT_W + 2 * pad if cols[k][0] else natural[k] for k in range(ncol)]
        total = sum(widths)
        if total > TEXT_W:
            # shrink the p{} columns first, otherwise scale everything
            widths = [w * TEXT_W / total for w in widths]
            total = TEXT_W
        cell_lines, heights = [], []
        for r in rows:
            cl = []
            hmax = 1
            for k in range(ncol):
                c = r[k] if k < len(r) else []
                ls = self.lines_of(c, widths[k] - 2 * pad, size)
                cl.append(ls)
                hmax = max(hmax, len(ls))
            cell_lines.append(cl)
            heights.append(hmax * size * LEAD + 3)
        return {"size": size, "widths": widths, "total": total, "cells": cell_lines,
                "heights": heights, "height": sum(heights) + 6,
                "align": [c[1] or "l" for c in cols], "pad": pad}

    def draw_table(self, b: Block) -> None:
        L = self.table_layout(b)
        size, pad = L["size"], L["pad"]
        x0 = MARGIN_X + (TEXT_W - L["total"]) / 2
        x1 = x0 + L["total"]

        def hline(y, lw):
            self.fig.add_artist(plt.Line2D([x0 / PAGE_W, x1 / PAGE_W], [1 - y / PAGE_H] * 2,
                                           linewidth=lw, color="black"))

        self.y += 2
        hl = set(b.data["hlines"])
        n = len(L["cells"])
        for ri, (cl, h) in enumerate(zip(L["cells"], L["heights"])):
            if ri in hl:
                hline(self.y, 0.9 if ri == 0 else 0.5)
            x = x0
            for k, ls in enumerate(cl):
                yy = self.y + 1.5
                for words, _ in ls:
                    yy += size * LEAD
                    w = sum(word_width(wd, size) for wd in words) + text_width(" ", "rm", size, False) * (len(words) - 1)
                    a = L["align"][k]
                    xx = x + pad if a == "l" else (x + L["widths"][k] - pad - w if a == "r"
                                                   else x + (L["widths"][k] - w) / 2)
                    save = self.y
                    self.y = yy
                    self.draw_line(words, xx, w, size, False)
                    self.y = save
                x += L["widths"][k]
            self.y += h
        if n in hl:
            hline(self.y + 1, 0.9)
        self.y += 4

    # -- blocks
    def heading(self, text: str, size: float, num: str) -> None:
        lh = size * LEAD
        if self.space_left() < lh + 4 * BODY_PT * LEAD:
            self.new_page()
        self.y += 6 if size > 11 else 3
        lead = [Piece(f"{num}\u2002", "bf")] if num else []
        self.paragraph(lead + parse_inline(text, self.refs, "bf"),
                       size=size, justify=False)

    def render(self, blocks: list[Block], meta: dict) -> None:
        sec = sub = 0
        for bi, b in enumerate(blocks):
            k = b.kind
            if k == "maketitle":
                self.title(meta)
            elif k in ("newpage", "clearpage"):
                self.new_page()
            elif k == "section":
                if b.data["star"]:
                    self.heading(b.data["text"], 12.0, "")
                else:
                    sec, sub = sec + 1, 0
                    self.heading(b.data["text"], 12.0, f"{sec}")
            elif k == "subsection":
                sub += 1
                self.heading(b.data["text"], 10.4, f"{sec}.{sub}")
            elif k == "par":
                pieces = parse_inline(b.data["text"], self.refs)
                nxt = blocks[bi + 1] if bi + 1 < len(blocks) else None
                if nxt is not None and nxt.kind == "dmath":
                    # keep a short lead-in line ("... is computed as:") with its display formula
                    n = len(self.lines_of(pieces, TEXT_W, BODY_PT))
                    if n <= 2:
                        self.need(n * BODY_PT * LEAD + self.dmath_height(nxt))
                self.paragraph(pieces)
            elif k == "abstract":
                self.y += 2
                self.paragraph([Piece("Özet\u2014", "bf")] + parse_inline(b.data["text"], self.refs, "it"),
                               size=9.0, x0=MARGIN_X + 24, width=TEXT_W - 48)
                self.y += 4
            elif k == "dmath":
                size = BODY_PT + 0.8
                expr = f"${b.data['text']}$"
                _, h, d = text_to_path.get_text_width_height_descent(expr, fprop("rm", size), ismath=True)
                pad = 0.45 * BODY_PT
                self.need(self.dmath_height(b))
                self.y += pad + (h - d)
                self.put(PAGE_W / 2, self.y, expr, "rm", size, True, "center")
                self.y += d + pad
            elif k in ("itemize", "enumerate"):
                for n, it in enumerate(b.data["items"], 1):
                    mark = "\u2022" if k == "itemize" else f"{n}."
                    item = parse_inline(it, self.refs)
                    n = len(self.lines_of(item, TEXT_W - 14, BODY_PT))
                    # keep short items on one page so the marker stays on the first line
                    self.need((n if n <= 6 else 1) * BODY_PT * LEAD)
                    y_before = self.y
                    self.paragraph(item, x0=MARGIN_X + 14, width=TEXT_W - 14)
                    yb = y_before + BODY_PT * LEAD if self.y > y_before else self.y
                    if self.y < y_before:       # paragraph started on a new page
                        yb = MARGIN_TOP + BODY_PT * LEAD
                    self.put(MARGIN_X + 4, yb, mark, "rm", BODY_PT, False)
                    self.y -= PAR_SKIP * 0.6
                self.y += PAR_SKIP
            elif k in ("figure", "table"):
                self.float_block(b)
            elif k == "bib":
                self.heading("Kaynakça", 12.0, "")
                for n, (key, text) in enumerate(b.data["items"], 1):
                    pieces = [Piece(f"[{n}]\u2002")] + parse_inline(text, self.refs)
                    self.paragraph(pieces, size=8.4, x0=MARGIN_X, width=TEXT_W)
                    self.y -= PAR_SKIP * 0.5
        while self.deferred:
            self.new_page()

    def dmath_height(self, b: Block) -> float:
        _, h, _ = text_to_path.get_text_width_height_descent(
            f"${b.data['text']}$", fprop("rm", BODY_PT + 0.8), ismath=True)
        return h + 0.9 * BODY_PT

    def title(self, meta: dict) -> None:
        self.paragraph(parse_inline(meta["title"], self.refs, "bf"), size=15.5, align="center", justify=False)
        self.y += 2
        for ln in meta["author"].split("\\\\"):
            if ln.strip():
                self.paragraph(parse_inline(ln.strip(), self.refs), size=9.6, align="center", justify=False)
                self.y -= PAR_SKIP
        if meta.get("date"):
            self.y += 2
            self.paragraph(parse_inline(meta["date"], self.refs), size=9.6, align="center", justify=False)
        self.y += 4


# ----------------------------------------------------------------- driver
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tex", default=str(HERE / "aykhan_shirinzade_odev2.tex"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--preview", default=None, help="directory for per-page PNG previews")
    a = ap.parse_args()
    tex_path = Path(a.tex)
    out = Path(a.out) if a.out else tex_path.with_suffix(".pdf")
    tex = strip_comments(tex_path.read_text(encoding="utf-8"))

    meta = {}
    for key in ("title", "author", "date"):
        m = re.search(r"\\" + key + r"\{", tex)
        if m:
            meta[key], _ = read_group(tex, m.end() - 1)
            meta[key] = " ".join(meta[key].split()) if key != "author" else meta[key]
    m = re.search(r"\\graphicspath\{\{([^}]*)\}\}", tex)
    base = (tex_path.parent / m.group(1)).resolve() if m else tex_path.parent
    body = tex[tex.index("\\begin{document}") + len("\\begin{document}"):tex.index("\\end{document}")]
    blocks = parse_blocks(body)

    refs = Refs()
    nfig = ntab = 0
    for b in blocks:
        if b.kind == "figure":
            nfig += 1
            b.data["num"] = nfig
        elif b.kind == "table":
            ntab += 1
            b.data["num"] = ntab
        else:
            continue
        if b.data.get("label"):
            refs.labels[b.data["label"]] = str(b.data["num"])
        if b.kind == "bib":
            pass
    for b in blocks:
        if b.kind == "bib":
            for n, (key, _) in enumerate(b.data["items"], 1):
                refs.cites[key] = n

    plain = re.sub(r"\\[a-zA-Z]+|[{}$\\]", "", meta.get("title", ""))
    doc = Doc(out, base, refs, Path(a.preview) if a.preview else None)
    doc.render(blocks, meta)
    doc.finish({"title": " ".join(plain.split()), "author": "Aykhan Shirinzade"})
    print(f"wrote {out} ({doc.page_no} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
