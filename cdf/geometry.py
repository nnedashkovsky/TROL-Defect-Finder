# -*- coding: utf-8 -*-
"""
Vector geometry and the contour model.

This module deliberately depends on neither fontTools nor GlyphsApp: the same
core is shared by the standalone CLI and by the Glyphs.app script.

All coordinates are in font units, with the Y axis pointing up.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

Point = Tuple[float, float]

EPS = 1e-9


# ── Vectors ──────────────────────────────────────────────────────────────────

def sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1])


def add(a: Point, b: Point) -> Point:
    return (a[0] + b[0], a[1] + b[1])


def mul(a: Point, k: float) -> Point:
    return (a[0] * k, a[1] * k)


def dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def cross(a: Point, b: Point) -> float:
    """Z component of the cross product. The sign tells which side (left > 0)."""
    return a[0] * b[1] - a[1] * b[0]


def length(a: Point) -> float:
    return math.hypot(a[0], a[1])


def dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def unit(v: Point) -> Point:
    n = math.hypot(v[0], v[1])
    if n < EPS:
        return (0.0, 0.0)
    return (v[0] / n, v[1] / n)


def midpoint(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def angle_between(u: Point, v: Point) -> float:
    """Angle between unit vectors in degrees, 0..180."""
    if u == (0.0, 0.0) or v == (0.0, 0.0):
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(u, v)))))


# ── Segment ──────────────────────────────────────────────────────────────────

LINE = "line"
CURVE = "curve"     # cubic bezier, 2 control points
QCURVE = "qcurve"   # quadratic bezier, 1 control point


class Segment(object):
    """
    A single contour segment, from p0 to p1.

    `controls` holds the off-curve points (empty for a line). They are kept
    exactly as they came out of the font so that the report can redraw the
    contour without losing anything.
    """

    __slots__ = ("p0", "p1", "kind", "controls", "_chord", "_flat")

    def __init__(self, p0: Point, p1: Point, kind: str = LINE,
                 controls: Optional[Sequence[Point]] = None):
        self.p0 = (float(p0[0]), float(p0[1]))
        self.p1 = (float(p1[0]), float(p1[1]))
        self.kind = kind
        self.controls: List[Point] = [(float(c[0]), float(c[1])) for c in (controls or ())]
        self._chord: Optional[float] = None
        self._flat: Optional[float] = None

    @property
    def chord(self) -> float:
        """Length of the chord p0→p1. For a line this is the segment length."""
        if self._chord is None:
            self._chord = dist(self.p0, self.p1)
        return self._chord

    @property
    def direction(self) -> Point:
        """Unit vector along the chord."""
        return unit(sub(self.p1, self.p0))

    @property
    def flatness(self) -> float:
        """
        Greatest distance from the control points to the chord.

        Zero for a line. This is a conservative upper bound on how far the
        curve itself strays from the chord — a cubic bezier never deviates by
        more than 3/4 of this value — so flat curves are detected reliably.
        """
        if self._flat is None:
            if not self.controls:
                self._flat = 0.0
            else:
                u = self.direction
                if u == (0.0, 0.0):
                    self._flat = max(dist(self.p0, c) for c in self.controls)
                else:
                    self._flat = max(abs(cross(u, sub(c, self.p0))) for c in self.controls)
        return self._flat

    def is_straight(self, flat_tol: float) -> bool:
        """
        Whether the segment is effectively straight: either a real line, or
        a curve that strays from its chord by no more than flat_tol units.

        This matters. In real fonts long "straight" sides are often drawn as
        curves whose handles sit almost on the line, and a step on such a side
        is every bit as visible as one on a true line.
        """
        return self.flatness <= flat_tol

    def point_at(self, t: float) -> Point:
        """Point on the segment at parameter t ∈ [0, 1]."""
        if self.kind == LINE or not self.controls:
            return (self.p0[0] + (self.p1[0] - self.p0[0]) * t,
                    self.p0[1] + (self.p1[1] - self.p0[1]) * t)
        if len(self.controls) == 1:
            c = self.controls[0]
            m = 1.0 - t
            return (m * m * self.p0[0] + 2 * m * t * c[0] + t * t * self.p1[0],
                    m * m * self.p0[1] + 2 * m * t * c[1] + t * t * self.p1[1])
        c1, c2 = self.controls[0], self.controls[1]
        m = 1.0 - t
        a, b = m * m * m, 3 * m * m * t
        c, d = 3 * m * t * t, t * t * t
        return (a * self.p0[0] + b * c1[0] + c * c2[0] + d * self.p1[0],
                a * self.p0[1] + b * c1[1] + c * c2[1] + d * self.p1[1])

    def samples(self, n: int = 8) -> List[Point]:
        """Points along the segment, used to measure bumps on curves."""
        if self.kind == LINE or not self.controls:
            return [self.p0, self.p1]
        return [self.point_at(i / float(n)) for i in range(n + 1)]

    def __repr__(self) -> str:
        return "Segment(%s→%s, %s)" % (self.p0, self.p1, self.kind)


# ── Contour ──────────────────────────────────────────────────────────────────

class Contour(object):
    """A closed sequence of segments."""

    __slots__ = ("segments", "_area")

    def __init__(self, segments: List[Segment]):
        self.segments = segments
        self._area: Optional[float] = None

    def __len__(self) -> int:
        return len(self.segments)

    @property
    def oncurve_points(self) -> List[Point]:
        return [s.p0 for s in self.segments]

    @property
    def area(self) -> float:
        """
        Signed area of the polygon through the on-curve points.
        Positive means counter-clockwise winding, negative means clockwise.
        Accuracy does not matter here; only the sign is used.
        """
        if self._area is None:
            pts = self.oncurve_points
            acc = 0.0
            for i in range(len(pts)):
                a, b = pts[i], pts[(i + 1) % len(pts)]
                acc += a[0] * b[1] - b[0] * a[1]
            self._area = acc * 0.5
        return self._area

    def seg(self, i: int) -> Segment:
        """Segment by cyclic index."""
        return self.segments[i % len(self.segments)]


def clean_contour(segments: List[Segment], dupe_eps: float = 0.01) -> Optional[Contour]:
    """
    Drops degenerate segments (coincident nodes), which would otherwise break
    direction maths: a zero-length segment has no meaningful direction and
    severs the A→B→C→D chain.

    Duplicate nodes are not lost in the process — a separate detector counts
    them before this cleanup runs.
    """
    kept = [s for s in segments if s.chord >= dupe_eps or s.controls]
    if len(kept) < 2:
        return None
    return Contour(kept)


def bbox_of(contours: Sequence[Contour]) -> Optional[Tuple[float, float, float, float]]:
    """Bounding box (xMin, yMin, xMax, yMax) over on-curve and control points."""
    xs: List[float] = []
    ys: List[float] = []
    for c in contours:
        for s in c.segments:
            for p in [s.p0, s.p1] + s.controls:
                xs.append(p[0])
                ys.append(p[1])
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))
