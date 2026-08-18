# -*- coding: utf-8 -*-
"""
Contour defect detectors.

Four independent checks, all performed in the local frame of a reference
line. None of them is tied to the horizontal or vertical axis, so they work
the same on upright, slanted and italic strokes.

  step   — short step: the contour shifts sideways and does NOT come back
  bump   — unexpected excursion: it strays and RETURNS to the same line
  tilt   — long segment that is almost, but not quite, axis-aligned
  short  — abnormally short straight segment

What separates step from bump is where the contour ends up: at a different
level (step) or back at the level it started from (bump).
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from .geometry import (
    LINE, Contour, Point,
    angle_between, cross, dist, dot, midpoint, mul, sub, unit,
)

STEP = "step"
BUMP = "bump"
TILT = "tilt"
SHORT = "short"

ALL_CHECKS = (STEP, BUMP, TILT, SHORT)
DEFAULT_CHECKS = (STEP, BUMP)

KIND_LABEL = {
    STEP: u"Step",
    BUMP: u"Contour excursion",
    TILT: u"Micro-tilt",
    SHORT: u"Short segment",
}


# ── Parameters ───────────────────────────────────────────────────────────────

class Params(object):
    """
    Detector thresholds. Every value expressed in font units is written for
    UPM 1000 and is scaled automatically to the font's real UPM (see for_upm).

    Angles are in degrees and do not depend on UPM.
    """

    #: flatness tolerance below which a curve counts as a straight side
    flat_tol = 1.0

    #: minimum length of the anchor segments before and after the defect
    min_neighbor = 15.0

    #: max angular divergence between the anchor directions
    collinear_deg = 6.0
    #: max lateral gap between the anchor lines for the contour to count as
    #: having returned to the same line — this is what separates bump from step
    collinear_tol = 0.75

    # ── step ────────────────────────────────────────────────────────────
    step_min_offset = 0.5    # smaller shifts are rounding noise
    step_max_offset = 6.0    # larger ones are most likely deliberate design
    step_max_along = 2.0     # absolute tolerance for the along-axis component
    step_perp_deg = 30.0     # how far the step may lean off the perpendicular
    step_run_gap = 120.0     # steps closer than this merge into one staircase

    # ── bump ────────────────────────────────────────────────────────────
    bump_max_segs = 4        # max number of segments inside the excursion
    bump_min_height = 0.5    # below this it is rounding noise
    bump_max_height = 15.0   # above this it is a serif, a spur, a real detail
    bump_max_width = 40.0    # width of the excursion along the reference line
    bump_max_perimeter = 90.0  # total length of the excursion's segments

    # ── tilt ────────────────────────────────────────────────────────────
    tilt_min_length = 50.0   # only long segments are worth checking
    tilt_max_offset = 3.0    # deviation from the axis that counts as an error

    # ── short ───────────────────────────────────────────────────────────
    short_max_length = 8.0

    #: segments shorter than this are treated as duplicate nodes and dropped
    dupe_eps = 0.01

    #: thresholds in font units — these are the only ones for_upm scales
    UNIT_SCALED = (
        "flat_tol", "min_neighbor", "collinear_tol",
        "step_min_offset", "step_max_offset", "step_max_along", "step_run_gap",
        "bump_min_height", "bump_max_height", "bump_max_width",
        "bump_max_perimeter", "tilt_min_length", "tilt_max_offset",
        "short_max_length", "dupe_eps",
    )

    def __init__(self, **overrides):
        self._apply(overrides)

    def _apply(self, overrides: dict) -> None:
        for key, value in overrides.items():
            if value is None:
                continue
            if not hasattr(Params, key):
                raise KeyError(u"Unknown parameter: %s" % key)
            setattr(self, key, value)

    @classmethod
    def for_upm(cls, upm: float, **overrides) -> "Params":
        """
        Thresholds in font units are scaled to the UPM; angles and counts are
        not. Explicit overrides are applied AFTER scaling, so they are taken as
        absolute values for this particular font.
        """
        p = cls()
        k = float(upm) / 1000.0
        if abs(k - 1.0) > 1e-6:
            for name in cls.UNIT_SCALED:
                setattr(p, name, getattr(p, name) * k)
        p._apply(overrides)
        return p

    def as_dict(self) -> Dict[str, float]:
        return {name: getattr(self, name)
                for name in dir(Params)
                if not name.startswith("_") and name != "UNIT_SCALED"
                and isinstance(getattr(Params, name), (int, float))}


# ── Result ───────────────────────────────────────────────────────────────────

class Defect(object):
    """
    A single finding.

    value    — the measured magnitude in font units: step offset, bump height,
               deviation from the axis, segment length. This is what a person
               actually sees.
    weight   — priority for sorting and for the cut-off slider. Usually equal
               to value, but for a short segment the two run opposite: the
               shorter the segment, the more suspicious it is, so the weight is
               how far it falls below the threshold.
    ref_line — the ideal line the contour strayed from. This is what the report
               draws as a green dashed line, showing at a glance where the
               contour should have gone.
    markers  — the nodes to highlight.
    span     — characteristic size of the defect; sets the magnifier scale.
    """

    __slots__ = ("kind", "value", "weight", "center", "markers", "ref_line",
                 "span", "note", "detail", "contour_index", "count")

    def __init__(self, kind: str, value: float, center: Point,
                 markers: Sequence[Point], ref_line: Tuple[Point, Point],
                 span: float, note: str, detail: str = "",
                 contour_index: int = 0, count: int = 1,
                 weight: Optional[float] = None):
        self.kind = kind
        self.value = value
        self.weight = value if weight is None else weight
        self.center = center
        self.markers = list(markers)
        self.ref_line = ref_line
        self.span = max(span, 1.0)
        self.note = note
        self.detail = detail
        self.contour_index = contour_index
        self.count = count

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "label": KIND_LABEL.get(self.kind, self.kind),
            "value": round(self.value, 3),
            "weight": round(self.weight, 3),
            "count": self.count,
            "contour": self.contour_index,
            "x": round(self.center[0], 2),
            "y": round(self.center[1], 2),
            "note": self.note,
            "detail": self.detail,
        }


# ── step: short staircase ────────────────────────────────────────────────────

def find_steps(contour: Contour, p: Params, ci: int) -> List[Defect]:
    u"""
    The A→B→C→D pattern:

        A ─────── long ─────── B
                               │  ← the step B→C: short and sideways
                               C ─────── long ─────── D

    Conditions:
      1. A→B and C→D are effectively straight and longer than min_neighbor;
      2. they point the same way — the angle between them is ≤ collinear_deg;
      3. the lateral component of the step (offset) falls within
         [step_min_offset, step_max_offset];
      4. the along-axis component is small, so the step really is sideways
         rather than a clipped corner:
         along ≤ max(step_max_along, offset·tan(step_perp_deg)).

    Everything is computed in the local frame (u, n) of the anchor A→B, so
    nothing here requires the stroke to be horizontal or vertical.
    """
    n_seg = len(contour)
    if n_seg < 3:
        return []

    tan_perp = math.tan(math.radians(p.step_perp_deg))
    raw: List[Tuple[int, Defect]] = []

    for i in range(n_seg):
        prev_s = contour.seg(i - 1)
        step_s = contour.seg(i)
        next_s = contour.seg(i + 1)

        # The step itself must be a line: a step on a curve is a bump.
        if step_s.kind != LINE:
            continue
        if not prev_s.is_straight(p.flat_tol) or not next_s.is_straight(p.flat_tol):
            continue
        if prev_s.chord < p.min_neighbor or next_s.chord < p.min_neighbor:
            continue

        u_prev = prev_s.direction
        u_next = next_s.direction
        if u_prev == (0.0, 0.0) or u_next == (0.0, 0.0):
            continue
        if angle_between(u_prev, u_next) > p.collinear_deg:
            continue

        d = sub(step_s.p1, step_s.p0)
        offset = abs(cross(u_prev, d))
        along = abs(dot(u_prev, d))

        if offset < p.step_min_offset or offset > p.step_max_offset:
            continue
        if along > max(p.step_max_along, offset * tan_perp):
            continue

        b, c = step_s.p0, step_s.p1
        back = min(prev_s.chord, p.step_run_gap)
        fwd = min(next_s.chord, p.step_run_gap)
        ref = (sub(b, mul(u_prev, back)), add_pt(b, mul(u_prev, fwd + along)))

        note = u"shifted %.2f units across the line" % offset
        detail = (u"anchors %.0f and %.0f units, kink %.1f°, along-axis drift %.2f units"
                  % (prev_s.chord, next_s.chord,
                     angle_between(u_prev, u_next), along))
        raw.append((i, Defect(STEP, offset, midpoint(b, c), [b, c], ref,
                              max(offset, along, step_s.chord),
                              note, detail, ci)))

    return _merge_step_runs(contour, raw, p, ci)


def add_pt(a: Point, b: Point) -> Point:
    return (a[0] + b[0], a[1] + b[1])


def _merge_step_runs(contour: Contour, raw: List[Tuple[int, Defect]],
                     p: Params, ci: int) -> List[Defect]:
    u"""
    A real staircase is several steps in a row separated by short treads.
    Taken one at a time they look trivial; taken together they are an obvious
    defect, so they are merged into a single finding with count > 1.

    Steps at indices i and j merge when exactly one tread segment sits between
    them (j == i + 2) and that tread is shorter than step_run_gap.
    """
    if len(raw) < 2:
        return [d for _, d in raw]

    by_index = dict(raw)
    indices = sorted(by_index)
    used = set()
    result: List[Defect] = []

    for start in indices:
        if start in used:
            continue
        chain = [start]
        used.add(start)
        cur = start
        while True:
            nxt = cur + 2
            key = nxt % len(contour)
            if key in used or key not in by_index:
                break
            shelf = contour.seg(cur + 1)
            if shelf.chord > p.step_run_gap:
                break
            used.add(key)
            chain.append(key)
            cur = nxt

        parts = [by_index[k] for k in chain]
        if len(parts) == 1:
            result.append(parts[0])
            continue

        markers: List[Point] = []
        for d in parts:
            markers.extend(d.markers)
        cx = sum(m[0] for m in markers) / len(markers)
        cy = sum(m[1] for m in markers) / len(markers)
        worst = max(d.value for d in parts)

        # The reference line for the whole staircase extends the side where
        # the drift began, and the total deviation is measured against it:
        # three steps of 2 units each carry the contour 6 units away, and the
        # report must say 6, not 2.
        a0, b0 = parts[0].ref_line
        u = unit(sub(b0, a0))
        projections = [dot(u, sub(m, a0)) for m in markers]
        lo, hi = min(projections), max(projections)
        run_length = hi - lo
        pad = run_length * 0.15 + p.min_neighbor
        ref = (add_pt(a0, mul(u, lo - pad)), add_pt(a0, mul(u, hi + pad)))
        drift = max(abs(cross(u, sub(m, a0))) for m in markers)

        result.append(Defect(
            STEP, drift, (cx, cy), markers, ref, max(run_length, 1.0),
            u"staircase of %d steps, %.2f units of drift from the line"
            % (len(parts), drift),
            u"largest single shift %.2f units over a %.0f unit run"
            % (worst, run_length),
            ci, count=len(parts),
        ))

    return result


# ── bump: unexpected contour excursion ───────────────────────────────────────

def find_bumps(contour: Contour, p: Params, ci: int, ink_left: bool) -> List[Defect]:
    u"""
    The contour runs along a line, makes a short sideways excursion and
    returns to exactly the same line:

        ───────────┐   ┌───────────      ← a notch cut into the body
                   └───┘

        ───────────┐   ┌───────────
                   └───┘                  ← or a spur sticking out

    Unlike a step, the level before and after is the same: the return point E
    sits within collinear_tol of the reference line.

    The k = 1 case, with a single segment between the anchors, catches a bulge
    on a curve: the side is drawn as a curve whose handles have drifted off the
    chord, so the segment looks straight but carries a hump.
    """
    n_seg = len(contour)
    if n_seg < 3:
        return []

    out: List[Defect] = []

    for a in range(n_seg):
        anchor_in = contour.seg(a)
        if not anchor_in.is_straight(p.flat_tol) or anchor_in.chord < p.min_neighbor:
            continue
        u_ref = anchor_in.direction
        if u_ref == (0.0, 0.0):
            continue
        b = anchor_in.p1

        for k in range(1, p.bump_max_segs + 1):
            if k + 2 > n_seg:
                break
            anchor_out = contour.seg(a + k + 1)
            if not anchor_out.is_straight(p.flat_tol) or anchor_out.chord < p.min_neighbor:
                continue
            if angle_between(u_ref, anchor_out.direction) > p.collinear_deg:
                continue

            e = anchor_out.p0
            de = sub(e, b)
            if abs(cross(u_ref, de)) > p.collinear_tol:
                continue                      # level changed, so it is a step
            width = dot(u_ref, de)
            if width < -p.collinear_tol or width > p.bump_max_width:
                continue

            probes: List[Point] = []
            perimeter = 0.0
            long_inside = False
            for t in range(1, k + 1):
                s = contour.seg(a + t)
                perimeter += s.chord
                if s.chord > p.bump_max_width:
                    long_inside = True
                    break
                probes.extend(s.samples(6) if s.controls else [s.p1])
            if long_inside or perimeter > p.bump_max_perimeter or not probes:
                continue

            # The peak of the excursion may fall in the middle of a curve
            # rather than on a node, so its position is tracked separately —
            # that is where the report puts the measurement callout.
            signed = 0.0
            peak = b
            for q in probes:
                offset = cross(u_ref, sub(q, b))
                if abs(offset) > abs(signed):
                    signed = offset
                    peak = q
            height = abs(signed)
            if height < p.bump_min_height or height > p.bump_max_height:
                continue

            outward = (signed < 0) if ink_left else (signed > 0)
            side = u"outward" if outward else u"inward"

            markers = [b] + [contour.seg(a + t).p1 for t in range(1, k + 1)] + [peak]
            # The reference line runs strictly through b along u_ref, not
            # through the return point: that point may itself sit slightly off
            # within tolerance, which would tilt the line just enough for the
            # size printed in the magnifier to disagree with the measured
            # height of the excursion.
            back = min(anchor_in.chord, p.bump_max_width * 2)
            fwd = width + min(anchor_out.chord, p.bump_max_width * 2)
            ref = (sub(b, mul(u_ref, back)), add_pt(b, mul(u_ref, fwd)))
            cx = (b[0] + e[0]) * 0.5
            cy = (b[1] + e[1]) * 0.5

            out.append(Defect(
                BUMP, height, (cx, cy), markers, ref,
                max(height, width, 4.0),
                u"excursion %.2f units %s, %.1f units wide"
                % (height, side, max(width, 0.0)),
                u"%d segment(s) in the excursion, anchors %.0f and %.0f units"
                % (k, anchor_in.chord, anchor_out.chord),
                ci,
            ))
            break   # keep the most compact excursion from this anchor

    return out


# ── tilt: long, almost-orthogonal segment ────────────────────────────────────

def find_tilts(contour: Contour, p: Params, ci: int) -> List[Defect]:
    u"""
    A long straight segment that is nearly horizontal or nearly vertical but
    misses the axis by 0 < d ≤ tilt_max_offset units.

    The classic trace of an edit made by eye: a stem looks vertical yet drifts
    a unit off, which shows up as a ragged edge when rasterised at small
    sizes.
    """
    out: List[Defect] = []
    for s in contour.segments:
        if s.kind != LINE or s.chord < p.tilt_min_length:
            continue
        dx = abs(s.p1[0] - s.p0[0])
        dy = abs(s.p1[1] - s.p0[1])
        off = min(dx, dy)
        if off <= 0 or off > p.tilt_max_offset:
            continue

        horizontal = dx >= dy
        ideal_end = (s.p1[0], s.p0[1]) if horizontal else (s.p0[0], s.p1[1])
        angle = math.degrees(math.atan2(off, max(dx, dy)))
        axis = u"horizontal" if horizontal else u"vertical"

        out.append(Defect(
            TILT, off, midpoint(s.p0, s.p1), [s.p0, s.p1], (s.p0, ideal_end),
            max(off, s.chord * 0.12),
            u"off %s by %.2f units (%.2f°)" % (axis, off, angle),
            u"segment length %.0f units" % s.chord,
            ci,
        ))
    return out


# ── short: abnormally short segment ──────────────────────────────────────────

def find_shorts(contour: Contour, p: Params, ci: int) -> List[Defect]:
    u"""A straight segment shorter than short_max_length: a redundant-node candidate."""
    out: List[Defect] = []
    for s in contour.segments:
        if s.kind != LINE:
            continue
        if not (0 < s.chord < p.short_max_length):
            continue
        out.append(Defect(
            SHORT, s.chord, midpoint(s.p0, s.p1),
            [s.p0, s.p1], (s.p0, s.p1), max(s.chord, 4.0),
            u"segment length %.2f units" % s.chord,
            u"threshold %.1f units" % p.short_max_length,
            ci, weight=p.short_max_length - s.chord,
        ))
    return out


# ── Assembly ─────────────────────────────────────────────────────────────────

def _dedupe(defects: List[Defect], radius: float) -> List[Defect]:
    """
    The same flaw can trip two detectors. When the centres are closer than
    radius and the kind matches, keep the one with the larger weight.
    """
    result: List[Defect] = []
    for d in sorted(defects, key=lambda x: -x.weight):
        clash = False
        for kept in result:
            if kept.kind == d.kind and dist(kept.center, d.center) < radius:
                clash = True
                break
        if not clash:
            result.append(d)
    return result


#: the lower the number, the more informative the diagnosis
_PRIORITY = {BUMP: 0, STEP: 1, TILT: 2, SHORT: 3}


def _suppress_subsumed(defects: List[Defect], tol: float) -> List[Defect]:
    u"""
    One stretch of contour can be honestly described by several detectors at
    once: both side walls of an excursion formally match the definition of a
    step, and a step is also a short segment.

    Keep the most informative diagnosis. "6 units of excursion outward" is more
    useful than "two 6-unit steps" plus "two short segments" about the same
    place. A finding is dropped only when ALL of its nodes already belong to a
    higher-priority finding on the same contour; partial overlaps are left
    alone.
    """
    ordered = sorted(defects, key=lambda d: (_PRIORITY.get(d.kind, 9), -d.weight))
    kept: List[Defect] = []
    for d in ordered:
        dominated = False
        for other in kept:
            if _PRIORITY[other.kind] >= _PRIORITY[d.kind]:
                continue
            if other.contour_index != d.contour_index:
                continue
            if all(any(dist(m, q) <= tol for q in other.markers) for m in d.markers):
                dominated = True
                break
        if not dominated:
            kept.append(d)
    return kept


def analyze_contours(contours: Sequence[Contour], p: Params,
                     checks: Sequence[str] = DEFAULT_CHECKS) -> List[Defect]:
    """
    Runs the enabled detectors over every contour of a glyph.

    Which side the ink is on is read from the winding of the largest contour:
    in PostScript/CFF the outer contour runs counter-clockwise, in TrueType
    clockwise. That tells us whether an excursion points outward or inward, and
    it works for inner contours (counters) too — their winding is reversed, so
    the sign flips by itself.
    """
    if not contours:
        return []

    outer = max(contours, key=lambda c: abs(c.area))
    ink_left = outer.area > 0

    found: List[Defect] = []
    for ci, contour in enumerate(contours):
        if STEP in checks:
            found.extend(find_steps(contour, p, ci))
        if BUMP in checks:
            found.extend(find_bumps(contour, p, ci, ink_left))
        if TILT in checks:
            found.extend(find_tilts(contour, p, ci))
        if SHORT in checks:
            found.extend(find_shorts(contour, p, ci))

    found = _dedupe(found, radius=max(p.step_max_offset, 2.0))
    found = _suppress_subsumed(found, tol=max(p.dupe_eps * 10.0, 0.05))
    found.sort(key=lambda d: -d.weight)
    return found
