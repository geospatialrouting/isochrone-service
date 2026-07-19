"""Adaptive geometric predicates.

Delaunay triangulation is only as reliable as its two orientation predicates.
Evaluated in plain floating point they can return the *wrong sign* for nearly
degenerate inputs, and a single wrong sign is enough to make Bowyer–Watson
produce a non-triangulation (overlapping triangles, or a cavity that is not
star-shaped) — a failure that shows up much later as a nonsensical isochrone.

Rather than pull in a compiled exact-arithmetic library, both predicates here
use the standard *adaptive* strategy: evaluate in floating point, and only when
the result is too close to zero to trust, re-evaluate with
:class:`fractions.Fraction`. Python floats are binary rationals, so the
``Fraction`` path is exact — no rounding at all — and it is taken for a
vanishing fraction of calls, so the cost is negligible in practice.

Both functions return an ``int`` sign (-1, 0, +1) rather than a float, because
callers only ever care about the sign and comparing floats to zero is exactly
the mistake this module exists to prevent.
"""

from __future__ import annotations

from fractions import Fraction

Point = tuple[float, float]

# Relative slack used to decide "this float result is not trustworthy".
# The true forward error bound for these determinants is a small multiple of
# the unit roundoff times the sum of magnitudes of the terms; 1e-12 is a
# deliberately generous multiple so that we fall back to exact arithmetic
# slightly more often than strictly necessary.
_EPS = 1e-12


def orient2d(a: Point, b: Point, c: Point) -> int:
    """Return the orientation of the triangle ``a, b, c``.

    ``+1`` if ``c`` lies to the left of the directed line ``a -> b``
    (counter-clockwise), ``-1`` if it lies to the right, and ``0`` if the three
    points are exactly collinear.
    """
    detleft = (a[0] - c[0]) * (b[1] - c[1])
    detright = (a[1] - c[1]) * (b[0] - c[0])
    det = detleft - detright
    if abs(det) > _EPS * (abs(detleft) + abs(detright)):
        return 1 if det > 0 else -1
    return _orient2d_exact(a, b, c)


def _orient2d_exact(a: Point, b: Point, c: Point) -> int:
    ax, ay = Fraction(a[0]), Fraction(a[1])
    bx, by = Fraction(b[0]), Fraction(b[1])
    cx, cy = Fraction(c[0]), Fraction(c[1])
    det = (ax - cx) * (by - cy) - (ay - cy) * (bx - cx)
    if det > 0:
        return 1
    if det < 0:
        return -1
    return 0


def in_circle(a: Point, b: Point, c: Point, d: Point) -> int:
    """Test ``d`` against the circumcircle of the counter-clockwise triangle ``a, b, c``.

    Returns ``+1`` when ``d`` is strictly inside the circumcircle, ``-1`` when
    strictly outside and ``0`` when the four points are exactly cocircular.

    The caller *must* pass ``a, b, c`` in counter-clockwise order; the sign of
    the determinant flips otherwise. :func:`orient2d` is the cheap way to check.
    """
    adx, ady = a[0] - d[0], a[1] - d[1]
    bdx, bdy = b[0] - d[0], b[1] - d[1]
    cdx, cdy = c[0] - d[0], c[1] - d[1]

    alift = adx * adx + ady * ady
    blift = bdx * bdx + bdy * bdy
    clift = cdx * cdx + cdy * cdy

    bdxcdy = bdx * cdy
    cdxbdy = cdx * bdy
    cdxady = cdx * ady
    adxcdy = adx * cdy
    adxbdy = adx * bdy
    bdxady = bdx * ady

    det = alift * (bdxcdy - cdxbdy) + blift * (cdxady - adxcdy) + clift * (adxbdy - bdxady)
    permanent = (
        alift * (abs(bdxcdy) + abs(cdxbdy))
        + blift * (abs(cdxady) + abs(adxcdy))
        + clift * (abs(adxbdy) + abs(bdxady))
    )
    if abs(det) > _EPS * permanent:
        return 1 if det > 0 else -1
    return _in_circle_exact(a, b, c, d)


def _in_circle_exact(a: Point, b: Point, c: Point, d: Point) -> int:
    adx, ady = Fraction(a[0]) - Fraction(d[0]), Fraction(a[1]) - Fraction(d[1])
    bdx, bdy = Fraction(b[0]) - Fraction(d[0]), Fraction(b[1]) - Fraction(d[1])
    cdx, cdy = Fraction(c[0]) - Fraction(d[0]), Fraction(c[1]) - Fraction(d[1])
    det = (
        (adx * adx + ady * ady) * (bdx * cdy - cdx * bdy)
        + (bdx * bdx + bdy * bdy) * (cdx * ady - adx * cdy)
        + (cdx * cdx + cdy * cdy) * (adx * bdy - bdx * ady)
    )
    if det > 0:
        return 1
    if det < 0:
        return -1
    return 0


def circumcircle(a: Point, b: Point, c: Point) -> tuple[float, float, float] | None:
    """Return ``(centre_x, centre_y, radius)`` of the circumcircle of ``a, b, c``.

    Returns ``None`` for a degenerate (collinear or repeated-vertex) triangle,
    which has no finite circumcircle. Callers use this for the alpha-shape
    radius filter and for spatial indexing, never for orientation decisions —
    those go through the adaptive predicates above.
    """
    ax, ay = a
    bx, by = b[0] - ax, b[1] - ay
    cx, cy = c[0] - ax, c[1] - ay
    d = 2.0 * (bx * cy - by * cx)
    if d == 0.0:
        return None
    bl = bx * bx + by * by
    cl = cx * cx + cy * cy
    ux = (cy * bl - by * cl) / d
    uy = (bx * cl - cx * bl) / d
    radius = (ux * ux + uy * uy) ** 0.5
    return (ax + ux, ay + uy, radius)
