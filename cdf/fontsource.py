# -*- coding: utf-8 -*-
"""
Reading contours out of TTF/OTF via fontTools.

The only place in the project that depends on fontTools. The Glyphs.app script
builds the very same Contour objects from a GSLayer and then uses the shared
core from there on.
"""

from __future__ import annotations

import io
import os
from typing import Dict, List, Optional, Sequence

from .geometry import CURVE, LINE, QCURVE, Contour, Point, Segment, clean_contour


class GlyphSource(object):
    """A single glyph: name, character, metrics and contours."""

    __slots__ = ("name", "unicode", "char", "advance", "contours")

    def __init__(self, name: str, uni: Optional[int], advance: float,
                 contours: List[Contour]):
        self.name = name
        self.unicode = uni
        self.char = _safe_char(uni)
        self.advance = advance
        self.contours = contours


def _safe_char(uni: Optional[int]) -> str:
    if uni is None:
        return ""
    try:
        ch = chr(uni)
    except (ValueError, OverflowError):
        return ""
    # control characters and surrogates are not displayed
    if uni < 0x20 or 0xD800 <= uni <= 0xDFFF or uni in (0x7F,):
        return ""
    return ch


# ── Turning a pen recording into segments ────────────────────────────────────

def segments_from_recording(value: Sequence[tuple]) -> List[Contour]:
    """
    Converts a RecordingPen recording into a list of contours.

    TrueType quadratic arcs are expanded into separate segments at the implied
    midpoints. Without that, a long chain of off-curve points would look like a
    single segment and a step inside it would be invisible.
    """
    contours: List[Contour] = []
    current: List[Segment] = []
    start: Optional[Point] = None
    pt: Optional[Point] = None

    def flush():
        nonlocal current
        if len(current) >= 2:
            c = clean_contour(current)
            if c is not None:
                contours.append(c)
        current = []

    for op, args in value:
        if op == "moveTo":
            flush()
            start = pt = tuple(args[0])

        elif op == "lineTo":
            end = tuple(args[0])
            if pt is not None:
                current.append(Segment(pt, end, LINE))
            pt = end

        elif op == "curveTo":
            pts = [tuple(a) for a in args]
            end = pts[-1]
            controls = pts[:-1]
            if pt is not None:
                if len(controls) == 2:
                    current.append(Segment(pt, end, CURVE, controls))
                elif len(controls) == 1:
                    current.append(Segment(pt, end, QCURVE, controls))
                else:
                    current.append(Segment(pt, end, LINE))
            pt = end

        elif op == "qCurveTo":
            pts = [tuple(a) if a is not None else None for a in args]
            if pts and pts[-1] is None:
                # an all-off-curve contour: the on-curve points are midpoints
                offs = [q for q in pts[:-1] if q is not None]
                if len(offs) < 2:
                    continue
                implied_start = _mid(offs[-1], offs[0])
                if pt is None:
                    start = pt = implied_start
                for idx, off in enumerate(offs):
                    nxt = offs[(idx + 1) % len(offs)]
                    end = _mid(off, nxt)
                    current.append(Segment(pt, end, QCURVE, [off]))
                    pt = end
            else:
                offs = [q for q in pts[:-1] if q is not None]
                end = pts[-1]
                if pt is None or end is None:
                    continue
                for idx, off in enumerate(offs):
                    stop = end if idx == len(offs) - 1 else _mid(off, offs[idx + 1])
                    current.append(Segment(pt, stop, QCURVE, [off]))
                    pt = stop
                if not offs:
                    current.append(Segment(pt, end, LINE))
                    pt = end

        elif op == "closePath":
            if pt is not None and start is not None and pt != start:
                current.append(Segment(pt, start, LINE))
            flush()
            pt = start

        elif op == "endPath":
            flush()
            pt = start

    flush()
    return contours


def _mid(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


# ── Loading a font ───────────────────────────────────────────────────────────

class FontSource(object):
    """A TTF/OTF opened through fontTools, from disk or from memory."""

    def __init__(self, path: Optional[str] = None, stream=None,
                 label: Optional[str] = None):
        from fontTools.ttLib import TTFont

        if path is None and stream is None:
            raise ValueError("either path or stream is required")

        self.path = path
        self.label = label or (os.path.basename(path) if path else "font")
        self.font = TTFont(path if path is not None else stream,
                           lazy=True, fontNumber=0)
        self.upm = float(self.font["head"].unitsPerEm)
        self.glyph_set = self.font.getGlyphSet()
        self.glyph_order: List[str] = list(self.font.getGlyphOrder())

        cmap = self.font.getBestCmap() or {}
        self.codepoints: List[int] = sorted(cmap)
        self.uni_by_name: Dict[str, int] = {}
        for cp, gname in cmap.items():
            self.uni_by_name.setdefault(gname, cp)

        hmtx = self.font.get("hmtx")
        self.metrics = hmtx.metrics if hmtx is not None else {}

        name_table = self.font.get("name")
        self.family = ""
        if name_table is not None:
            rec = name_table.getDebugName(4) or name_table.getDebugName(1)
            self.family = rec or ""

    @classmethod
    def from_bytes(cls, data: bytes, label: str) -> "FontSource":
        """A font received over the wire, without a temporary file on disk."""
        return cls(stream=io.BytesIO(data), label=label)

    def __len__(self) -> int:
        return len(self.glyph_order)

    def is_composite(self, name: str) -> bool:
        """
        Whether the glyph is built purely from components and has no outlines
        of its own.

        There is no point checking those separately: a defect in the base
        letter would be repeated across every accented variant and drown the
        report in a dozen identical rows.
        """
        glyf = self.font.get("glyf")
        if glyf is None or name not in glyf:
            return False
        try:
            return bool(glyf[name].isComposite())
        except Exception:
            return False

    def glyph(self, name: str) -> Optional[GlyphSource]:
        from fontTools.pens.recordingPen import DecomposingRecordingPen

        if name not in self.glyph_set:
            return None
        pen = DecomposingRecordingPen(self.glyph_set)
        try:
            self.glyph_set[name].draw(pen)
        except Exception:
            return None
        contours = segments_from_recording(pen.value)
        if not contours:
            return None
        advance = float(self.metrics.get(name, (self.upm, 0))[0])
        return GlyphSource(name, self.uni_by_name.get(name), advance, contours)

    def iter_glyphs(self, only: Optional[Sequence[str]] = None,
                    skip_composites: bool = False):
        names = list(only) if only else self.glyph_order
        for name in names:
            if skip_composites and self.is_composite(name):
                continue
            g = self.glyph(name)
            if g is not None:
                yield g
