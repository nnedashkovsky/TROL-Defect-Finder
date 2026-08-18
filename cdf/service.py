# -*- coding: utf-8 -*-
"""
The analysis pass that both front ends share.

The local server and the browser build run the very same function. The server
imports it directly; the GitHub Pages build runs it under Pyodide, inside a Web
Worker. Neither one owns a private copy of the pipeline, so the two can never
disagree about what counts as a defect or what a payload looks like.

Results are pushed out one event at a time through an `emit` callback rather
than returned in a lump. On a font with thirty thousand ideographs the scan
takes minutes, and something has to keep moving on screen the whole time.

Events, distinguished by their "type" field:

    meta      once, up front: font details, thresholds, cmap coverage
    progress  every so often while scanning
    glyph     one per glyph that has findings, with its graphics ready to use
    done      once, at the end, with totals
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Sequence

from .detectors import (
    ALL_CHECKS, DEFAULT_CHECKS, KIND_LABEL, Params, analyze_contours,
)
from .geometry import bbox_of
from .report import KIND_COLOR, contours_to_path, lens_svg, overview_svg

#: option name as it arrives from the front end → detector parameter name
PARAM_ALIASES = {
    "minNeighbor": "min_neighbor",
    "minOffset": "step_min_offset",
    "maxOffset": "step_max_offset",
    "maxBump": "bump_max_height",
    "flat": "flat_tol",
    "collinear": "collinear_deg",
    "tiltMax": "tilt_max_offset",
    "shortMax": "short_max_length",
}

#: how often progress events go out, in seconds
PROGRESS_EVERY = 0.25


def normalise_checks(raw: Any) -> List[str]:
    """Accepts "all", a comma-separated string, or a list. Never returns empty."""
    if raw is None:
        return list(DEFAULT_CHECKS)
    if isinstance(raw, str):
        if raw.strip().lower() == "all":
            return list(ALL_CHECKS)
        raw = raw.split(",")
    picked = [str(c).strip().lower() for c in raw]
    kept = [c for c in picked if c in ALL_CHECKS]
    return kept or list(DEFAULT_CHECKS)


def normalise_overrides(opts: Dict[str, Any]) -> Dict[str, float]:
    """Pulls threshold overrides out of the front end's option bag."""
    out: Dict[str, float] = {}
    for key, name in PARAM_ALIASES.items():
        value = opts.get(key)
        if value in (None, ""):
            continue
        try:
            out[name] = float(value)
        except (TypeError, ValueError):
            pass
    return out


def analyze_font(data: bytes, label: str, opts: Dict[str, Any],
                 emit: Callable[[Dict[str, Any]], None]) -> None:
    """Parses a font from memory and emits events as findings come in."""
    from .fontsource import FontSource

    checks = normalise_checks(opts.get("checks"))
    skip_composites = bool(opts.get("skipComposites", True))

    src = FontSource.from_bytes(data, label)
    params = Params.for_upm(src.upm, **normalise_overrides(opts))

    emit({
        "type": "meta",
        "label": src.label,
        "family": src.family,
        "upm": src.upm,
        "total": len(src),
        "checks": checks,
        "params": {k: round(float(v), 3) for k, v in params.as_dict().items()},
        "colors": KIND_COLOR,
        "labels": KIND_LABEL,
        "covered": src.codepoints,
    })

    started = time.time()
    scanned = 0
    hits = 0
    found = 0
    last_ping = 0.0

    for name in src.glyph_order:
        if skip_composites and src.is_composite(name):
            continue
        glyph = src.glyph(name)
        if glyph is None:
            continue

        scanned += 1
        now = time.time()
        if now - last_ping > PROGRESS_EVERY:
            last_ping = now
            emit({"type": "progress", "scanned": scanned,
                  "total": len(src), "hits": hits})

        defects = analyze_contours(glyph.contours, params, checks)
        if not defects:
            continue

        hits += 1
        found += len(defects)
        emit(glyph_payload(glyph, src.upm, defects, hits))

    emit({"type": "done", "scanned": scanned, "hits": hits,
          "found": found, "elapsed": round(time.time() - started, 2)})


def glyph_payload(glyph, upm: float, defects: Sequence, index: int) -> Dict[str, Any]:
    """
    A glyph together with its finished graphics.

    The outline travels once, in its own field: the page puts it into a shared
    <defs>, and the overview and every magnifier reference it through <use>.
    Otherwise the markup would grow in proportion to the number of findings.
    """
    gid = "wp%d" % index
    bbox = bbox_of(glyph.contours)

    kinds: List[str] = []
    for d in defects:
        if d.kind not in kinds:
            kinds.append(d.kind)

    return {
        "type": "glyph",
        "gid": gid,
        "name": glyph.name,
        "char": glyph.char,
        "unicode": glyph.unicode,
        "kinds": kinds,
        "worst": round(max(d.weight for d in defects), 3),
        "count": len(defects),
        "path": contours_to_path(glyph.contours),
        "overview": overview_svg(gid, bbox, defects) if bbox else "",
        "defects": [{
            "kind": d.kind,
            "label": KIND_LABEL.get(d.kind, d.kind),
            "value": round(d.value, 2),
            "weight": round(d.weight, 3),
            "count": d.count,
            "contour": d.contour_index,
            "x": round(d.center[0], 2),
            "y": round(d.center[1], 2),
            "note": d.note,
            "detail": d.detail,
            "lens": lens_svg(gid, d, upm),
        } for d in defects],
    }
