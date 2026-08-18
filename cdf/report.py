# -*- coding: utf-8 -*-
"""
HTML report with SVG graphics.

The central idea: every defect is shown TWICE.

  1. A glyph overview, telling you where in the letter the problem sits.
  2. A magnifier — a blown-up fragment around the defect showing the kink
     itself, the green dashed ideal line the contour strayed from, and the
     size of the deviation spelled out.

Without the magnifier the report would be useless: a 2-unit shift on a glyph
700 units tall is physically invisible in a stamp-sized preview.

Each glyph's outline is written into the document once, inside <defs>, and the
overview and every magnifier reference it through <use>. Otherwise a report on
a large font swells to hundreds of megabytes.
"""

from __future__ import annotations

import html
import math
from typing import Dict, List, Optional, Sequence, Tuple

from .detectors import BUMP, KIND_LABEL, SHORT, STEP, TILT, Defect
from .geometry import (
    CURVE, QCURVE, Contour, Point, bbox_of, cross, dist, dot, sub, unit,
)

KIND_COLOR = {
    STEP: "#ff453a",
    BUMP: "#ff9f0a",
    TILT: "#ffd60a",
    SHORT: "#64d2ff",
}

KIND_ORDER = (STEP, BUMP, TILT, SHORT)


# ── SVG path ─────────────────────────────────────────────────────────────────

def _n(v: float) -> str:
    """A number for SVG, with trailing zeros stripped."""
    if abs(v - round(v)) < 1e-4:
        return str(int(round(v)))
    return ("%.2f" % v).rstrip("0").rstrip(".")


def contours_to_path(contours: Sequence[Contour]) -> str:
    """
    Contours to a d attribute. The Y axis is flipped here and only here: from
    this point on the whole report lives in screen coordinates, Y growing
    downward.
    """
    out: List[str] = []
    for c in contours:
        segs = c.segments
        if not segs:
            continue
        out.append("M%s %s" % (_n(segs[0].p0[0]), _n(-segs[0].p0[1])))
        for s in segs:
            if s.kind == CURVE and len(s.controls) == 2:
                a, b = s.controls
                out.append("C%s %s %s %s %s %s" % (
                    _n(a[0]), _n(-a[1]), _n(b[0]), _n(-b[1]),
                    _n(s.p1[0]), _n(-s.p1[1])))
            elif s.kind == QCURVE and len(s.controls) == 1:
                a = s.controls[0]
                out.append("Q%s %s %s %s" % (
                    _n(a[0]), _n(-a[1]), _n(s.p1[0]), _n(-s.p1[1])))
            else:
                out.append("L%s %s" % (_n(s.p1[0]), _n(-s.p1[1])))
        out.append("Z")
    return "".join(out)


# ── Defect annotation ────────────────────────────────────────────────────────

def _measure(defect: Defect) -> Optional[Tuple[Point, Point, float]]:
    """
    Returns the callout segment — from the projection onto the ideal line to
    the node itself — together with its length. This is what carries the size
    label in the magnifier.
    """
    a, b = defect.ref_line
    u = unit(sub(b, a))
    if u == (0.0, 0.0) or not defect.markers:
        return None
    best = None
    best_abs = 0.0
    for m in defect.markers:
        d = sub(m, a)
        perp = cross(u, d)
        if abs(perp) > best_abs:
            best_abs = abs(perp)
            proj = (a[0] + u[0] * dot(u, d), a[1] + u[1] * dot(u, d))
            best = (proj, m, abs(perp))
    if best is None or best[2] < 1e-6:
        return None
    return best


def _defect_layers(defect: Defect, scale: float, with_measure: bool) -> str:
    """
    Shared defect graphics: the dashed ideal line, the nodes, the size
    callout. `scale` is how many font units fall on one notional pixel of the
    magnifier; line widths and dot radii follow from it.
    """
    color = KIND_COLOR.get(defect.kind, "#ff453a")
    sw = scale * 1.1
    parts: List[str] = []

    a, b = defect.ref_line
    parts.append(
        '<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#30d158" stroke-width="%s"'
        ' stroke-dasharray="%s %s" stroke-linecap="round" opacity=".85"/>'
        % (_n(a[0]), _n(-a[1]), _n(b[0]), _n(-b[1]), _n(sw * 0.8),
           _n(scale * 4), _n(scale * 3)))

    measure = _measure(defect) if with_measure else None
    if measure is not None:
        proj, node, value = measure
        parts.append(
            '<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s"'
            ' stroke-linecap="round"/>'
            % (_n(proj[0]), _n(-proj[1]), _n(node[0]), _n(-node[1]), color, _n(sw * 1.6)))

    for m in defect.markers:
        parts.append('<circle cx="%s" cy="%s" r="%s" fill="%s"/>'
                     % (_n(m[0]), _n(-m[1]), _n(scale * 2.0), color))

    if measure is not None:
        proj, node, value = measure
        # The label goes BEYOND the strayed node, along the callout: that
        # space is always free, whereas above the midpoint it would land on
        # the dashed line itself.
        away = unit(sub(node, proj))
        tx = node[0] + away[0] * scale * 12
        ty = -(node[1] + away[1] * scale * 12)
        parts.append(
            '<text x="%s" y="%s" fill="%s" font-size="%s" font-family="ui-monospace,'
            'SFMono-Regular,Menlo,monospace" text-anchor="middle"'
            ' dominant-baseline="central" paint-order="stroke"'
            ' stroke="#0d0d10" stroke-width="%s" stroke-linejoin="round">%s</text>'
            % (_n(tx), _n(ty), color, _n(scale * 11), _n(scale * 3.5),
               html.escape("%.2f" % value)))

    return "".join(parts)


# ── SVG views ────────────────────────────────────────────────────────────────

def overview_svg(gid: str, bbox: Tuple[float, float, float, float],
                 defects: Sequence[Defect], size: int = 150) -> str:
    """The whole glyph: where to look for problems."""
    x0, y0, x1, y1 = bbox
    w = max(x1 - x0, 1.0)
    h = max(y1 - y0, 1.0)
    pad = max(w, h) * 0.10
    vw = w + pad * 2
    vh = h + pad * 2
    side = max(vw, vh)
    cx = (x0 + x1) * 0.5
    cy = (y0 + y1) * 0.5
    vb = (cx - side / 2, -cy - side / 2, side, side)
    scale = side / float(size)

    marks: List[str] = []
    for d in defects:
        color = KIND_COLOR.get(d.kind, "#ff453a")
        marks.append(
            '<circle cx="%s" cy="%s" r="%s" fill="none" stroke="%s"'
            ' stroke-width="%s"/>'
            % (_n(d.center[0]), _n(-d.center[1]), _n(scale * 9), color, _n(scale * 2.2)))
        marks.append('<circle cx="%s" cy="%s" r="%s" fill="%s"/>'
                     % (_n(d.center[0]), _n(-d.center[1]), _n(scale * 2.6), color))

    return (
        '<svg class="ov" viewBox="%s %s %s %s" width="%d" height="%d">'
        '<use href="#%s" fill="#40434d"/>'
        '<use href="#%s" fill="none" stroke="#7c8190" stroke-width="%s"/>'
        '%s</svg>'
        % (_n(vb[0]), _n(vb[1]), _n(vb[2]), _n(vb[3]), size, size,
           gid, gid, _n(scale * 0.9), "".join(marks))
    )


def lens_svg(gid: str, defect: Defect, upm: float, size: int = 208) -> str:
    """
    A magnified fragment around the defect.

    The scale is chosen so that the magnitude of the defect fills roughly a
    tenth of the frame; otherwise a two-unit shift looks no different from a
    perfectly straight line. At the same time the frame has to contain every
    node of the finding, which is what sets the size for a merged staircase.
    """
    k = upm / 1000.0
    cx, cy = defect.center
    extent = max((dist(defect.center, m) for m in defect.markers), default=0.0)
    radius = max(defect.value * 5.0, extent * 1.35, 12.0 * k)
    radius = min(radius, 400.0 * k)
    vb = (cx - radius, -cy - radius, radius * 2, radius * 2)
    scale = (radius * 2) / float(size)

    return (
        '<svg class="lens" viewBox="%s %s %s %s" width="%d" height="%d">'
        '<use href="#%s" fill="#3c3f49"/>'
        '<use href="#%s" fill="none" stroke="#8e94a3" stroke-width="%s"/>'
        '%s</svg>'
        % (_n(vb[0]), _n(vb[1]), _n(vb[2]), _n(vb[3]), size, size,
           gid, gid, _n(scale * 0.9), _defect_layers(defect, scale, True))
    )


# ── Assembling the document ──────────────────────────────────────────────────

class GlyphResult(object):
    __slots__ = ("font_label", "name", "char", "unicode", "upm", "contours", "defects")

    def __init__(self, font_label: str, name: str, char: str, uni: Optional[int],
                 upm: float, contours: Sequence[Contour], defects: Sequence[Defect]):
        self.font_label = font_label
        self.name = name
        self.char = char
        self.unicode = uni
        self.upm = upm
        self.contours = list(contours)
        self.defects = list(defects)

    @property
    def worst(self) -> float:
        return max((d.weight for d in self.defects), default=0.0)

    @property
    def kinds(self) -> List[str]:
        seen = []
        for d in self.defects:
            if d.kind not in seen:
                seen.append(d.kind)
        return seen


def _card(result: GlyphResult, gid: str) -> str:
    bbox = bbox_of(result.contours)
    if bbox is None:
        return ""

    rows: List[str] = []
    for i, d in enumerate(result.defects):
        color = KIND_COLOR.get(d.kind, "#ff453a")
        badge = KIND_LABEL.get(d.kind, d.kind)
        if d.count > 1:
            badge += u" ×%d" % d.count
        rows.append(
            '<div class="d" data-kind="%s" data-w="%.3f">'
            '%s'
            '<div class="di">'
            '<div class="dt" style="color:%s">%s</div>'
            '<div class="dn">%s</div>'
            '<div class="dd">%s</div>'
            '<div class="dc">contour %d · X %s  Y %s</div>'
            '</div></div>'
            % (d.kind, d.weight,
               lens_svg(gid, d, result.upm),
               color, html.escape(badge),
               html.escape(d.note), html.escape(d.detail),
               d.contour_index, _n(d.center[0]), _n(d.center[1]))
        )

    uni_txt = "U+%04X" % result.unicode if result.unicode is not None else "—"
    char_html = ('<span class="ch">%s</span>' % html.escape(result.char)) if result.char else ""

    counts = {}
    for d in result.defects:
        counts[d.kind] = counts.get(d.kind, 0) + 1
    pills = "".join(
        '<span class="pill" style="--c:%s">%s %d</span>'
        % (KIND_COLOR[k], html.escape(KIND_LABEL[k]), counts[k])
        for k in KIND_ORDER if k in counts)

    return (
        '<article class="g" data-name="%s" data-font="%s" data-kinds="%s"'
        ' data-max="%.3f" data-count="%d">'
        '<div class="gh">%s<span class="gn">%s</span><span class="gu">%s</span>'
        '<span class="gf">%s</span><span class="sp"></span>%s</div>'
        '<div class="gb"><div class="ovwrap">%s</div><div class="ds">%s</div></div>'
        '</article>'
        % (html.escape(result.name.lower()), html.escape(result.font_label),
           " ".join(result.kinds), result.worst, len(result.defects),
           char_html, html.escape(result.name), uni_txt,
           html.escape(result.font_label), pills,
           overview_svg(gid, bbox, result.defects), "".join(rows))
    )


BASE_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0d0d10;--panel:#16161b;--line:#26262e;--txt:#c9ccd4;--dim:#6b7080}
body{background:var(--bg);color:var(--txt);font:13px/1.5 -apple-system,BlinkMacSystemFont,
"Segoe UI",Roboto,sans-serif;padding:0 0 80px}
header{padding:30px 28px 18px;border-bottom:1px solid var(--line)}
h1{font-size:19px;font-weight:600;color:#f0f2f6;letter-spacing:-.2px}
.sub{color:var(--dim);font-size:12px;margin-top:5px}
.tot{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
.tot b{font-variant-numeric:tabular-nums}
.tt{background:var(--panel);border:1px solid var(--line);border-radius:7px;
padding:7px 12px;font-size:12px}
.tt i{font-style:normal;color:var(--dim)}
details{margin-top:14px;font-size:12px}
summary{cursor:pointer;color:var(--dim);user-select:none}
summary:hover{color:var(--txt)}
.params{margin-top:10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));
gap:4px 20px;color:var(--dim);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px}
.params span{color:#9aa0b0}
.bar{position:sticky;top:0;z-index:9;background:rgba(13,13,16,.94);
backdrop-filter:blur(12px);border-bottom:1px solid var(--line);
padding:11px 28px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
input[type=search],select{background:var(--panel);border:1px solid var(--line);
color:var(--txt);border-radius:7px;padding:6px 10px;font-size:12px;font-family:inherit}
input[type=search]{width:170px}
input[type=search]:focus,select:focus{outline:none;border-color:#3a3a46}
.k{display:inline-flex;align-items:center;gap:6px;background:var(--panel);
border:1px solid var(--line);border-radius:7px;padding:6px 11px;cursor:pointer;
font-size:12px;user-select:none}
.k input{accent-color:var(--c);margin:0}
.k b{color:var(--c);font-variant-numeric:tabular-nums}
.k.off{opacity:.4}
.rng{display:flex;align-items:center;gap:7px;color:var(--dim);font-size:12px}
.rng input{width:110px;accent-color:#8e94a3}
.rng b{color:var(--txt);font-variant-numeric:tabular-nums;min-width:34px;
font-family:ui-monospace,Menlo,monospace}
.shown{margin-left:auto;color:var(--dim);font-size:12px;font-variant-numeric:tabular-nums}
main{padding:0 28px}
.g{border-bottom:1px solid var(--line);padding:20px 0}
.gh{display:flex;align-items:baseline;gap:11px;margin-bottom:13px;flex-wrap:wrap}
.ch{font-size:27px;line-height:1;color:#f0f2f6;min-width:22px}
.gn{font-size:14px;font-weight:600;color:#e3e6ec}
.gu,.gf{font-size:11px;color:var(--dim);font-family:ui-monospace,Menlo,monospace}
.gf{background:var(--panel);border:1px solid var(--line);border-radius:5px;padding:2px 7px}
.sp{flex:1}
.pill{font-size:11px;color:var(--c);border:1px solid color-mix(in srgb,var(--c) 35%,transparent);
border-radius:20px;padding:2px 9px}
.gb{display:flex;gap:20px;align-items:flex-start}
.ovwrap{flex:0 0 auto;position:sticky;top:64px}
.ov{background:#151519;border:1px solid var(--line);border-radius:9px;display:block}
.ds{display:flex;gap:12px;flex-wrap:wrap;flex:1}
.d{display:flex;gap:12px;background:var(--panel);border:1px solid var(--line);
border-radius:9px;padding:11px;width:430px}
.lens{background:#101014;border:1px solid var(--line);border-radius:7px;
display:block;flex:0 0 auto}
.di{min-width:0;display:flex;flex-direction:column;gap:3px;padding-top:2px}
.dt{font-size:12.5px;font-weight:600}
.dn{font-size:12px;color:#b6bac4}
.dd{font-size:11.5px;color:var(--dim)}
.dc{font-size:11px;color:#4e5260;font-family:ui-monospace,Menlo,monospace;margin-top:auto}
.hide{display:none!important}
.empty{padding:60px 28px;color:var(--dim);text-align:center}
.legend{display:flex;gap:18px;flex-wrap:wrap;margin-top:14px;font-size:11.5px;color:var(--dim)}
.legend i{display:inline-block;width:22px;height:0;border-top:2px dashed #30d158;
vertical-align:middle;margin-right:6px}
.legend u{display:inline-block;width:9px;height:9px;border-radius:50%;background:#ff453a;
vertical-align:middle;margin-right:6px}
"""

_JS = """
const q=document.getElementById('q'),sev=document.getElementById('sev'),
sevv=document.getElementById('sevv'),sort=document.getElementById('sort'),
shown=document.getElementById('shown'),list=document.getElementById('list'),
empty=document.getElementById('empty');
const boxes=[...document.querySelectorAll('.k input')];
const cards=[...document.querySelectorAll('.g')];

function apply(){
  const text=q.value.trim().toLowerCase();
  const min=parseFloat(sev.value);
  const on=new Set(boxes.filter(b=>b.checked).map(b=>b.dataset.k));
  boxes.forEach(b=>b.parentElement.classList.toggle('off',!b.checked));
  sevv.textContent=min.toFixed(1);
  let vg=0,vd=0;
  for(const card of cards){
    let any=0;
    for(const d of card.querySelectorAll('.d')){
      const ok=on.has(d.dataset.kind)&&parseFloat(d.dataset.w)>=min;
      d.classList.toggle('hide',!ok);
      if(ok)any++;
    }
    const nameOk=!text||card.dataset.name.includes(text);
    const vis=any>0&&nameOk;
    card.classList.toggle('hide',!vis);
    for(const c of card.querySelectorAll('.ov circle')){
      c.style.display='';
    }
    if(vis){vg++;vd+=any;}
  }
  shown.textContent=vg+' glyphs · '+vd+' findings';
  empty.classList.toggle('hide',vg>0);
}

function resort(){
  const mode=sort.value;
  const arr=[...cards];
  arr.sort((a,b)=>{
    if(mode==='name')return a.dataset.name.localeCompare(b.dataset.name);
    if(mode==='count')return b.dataset.count-a.dataset.count||b.dataset.max-a.dataset.max;
    return b.dataset.max-a.dataset.max;
  });
  arr.forEach(c=>list.appendChild(c));
}

boxes.forEach(b=>b.addEventListener('change',apply));
q.addEventListener('input',apply);
sev.addEventListener('input',apply);
sort.addEventListener('change',resort);
apply();resort();
"""


def render_html(results: Sequence[GlyphResult], params_dict: Dict[str, float],
                checks: Sequence[str], sources: Sequence[str],
                scanned: int, elapsed: float) -> str:
    """Assembles the finished HTML document."""
    counts: Dict[str, int] = {}
    max_val = 0.0
    for r in results:
        for d in r.defects:
            counts[d.kind] = counts.get(d.kind, 0) + 1
            max_val = max(max_val, d.weight)

    defs: List[str] = []
    cards: List[str] = []
    for i, r in enumerate(results):
        gid = "p%d" % i
        defs.append('<path id="%s" d="%s"/>' % (gid, contours_to_path(r.contours)))
        cards.append(_card(r, gid))

    total = sum(counts.values())
    chips = "".join(
        '<label class="k" style="--c:%s"><input type="checkbox" data-k="%s" checked>'
        '%s <b>%d</b></label>'
        % (KIND_COLOR[k], k, html.escape(KIND_LABEL[k]), counts.get(k, 0))
        for k in KIND_ORDER if k in checks)

    totals = "".join(
        '<div class="tt"><i>%s</i> <b>%d</b></div>'
        % (html.escape(KIND_LABEL[k]), counts.get(k, 0))
        for k in KIND_ORDER if k in checks)

    par = "".join('<div>%s <span>%s</span></div>'
                  % (html.escape(k), _n(float(v)))
                  for k, v in sorted(params_dict.items()))

    slider_max = max(1.0, math.ceil(max_val))

    return u"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Contour Defect Finder</title>
<style>%(css)s</style></head><body>

<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>%(defs)s</defs></svg>

<header>
  <h1>Contour Defect Finder</h1>
  <div class="sub">%(sources)s · glyphs scanned: %(scanned)d · with findings: %(hits)d
  · findings in total: %(total)d · %(elapsed).1f s</div>
  <div class="tot">%(totals)s</div>
  <div class="legend">
    <span><i></i>the green dashed line is where the contour should have gone</span>
    <span><u></u>a coloured dot marks a node that strayed; the number beside it is the amount, in font units</span>
  </div>
  <details><summary>Detector thresholds</summary><div class="params">%(params)s</div></details>
</header>

<div class="bar">
  <input type="search" id="q" placeholder="glyph name…">
  %(chips)s
  <span class="rng">from <input type="range" id="sev" min="0" max="%(smax)s" step="0.1" value="0">
  <b id="sevv">0.0</b> units</span>
  <select id="sort">
    <option value="sev">largest first</option>
    <option value="count">most frequent first</option>
    <option value="name">by name</option>
  </select>
  <span class="shown" id="shown"></span>
</div>

<main id="list">%(cards)s</main>
<div class="empty hide" id="empty">Nothing matches the current filters.</div>

<script>%(js)s</script>
</body></html>""" % {
        "css": BASE_CSS,
        "js": _JS,
        "defs": "".join(defs),
        "cards": "".join(cards),
        "chips": chips,
        "totals": totals,
        "params": par,
        "sources": html.escape(" · ".join(sources)),
        "scanned": scanned,
        "hits": len(results),
        "total": total,
        "elapsed": elapsed,
        "smax": _n(slider_max),
    }
