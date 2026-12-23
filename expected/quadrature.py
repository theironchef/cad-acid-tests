"""The volumes in values.py that need more than a closed form, worked out again from the dimensions in TESTS.md.

No CAD program is involved: each shape is integrated directly, with numpy. values.py holds the results as plain
numbers, so that a harness (some run inside a CAD program's own Python) needs no numpy to import it. Run this after
changing a dimension: it prints each number beside the one values.py holds, and exits 1 if any differs.

python expected/quadrature.py
"""
import math
import sys

import numpy as np

import values as V

pi, tan, cos, sqrt = math.pi, math.tan, math.cos, math.sqrt


def nodes(a, b, n=8, pieces=40):
    """Composite Gauss-Legendre points and weights on [a, b]."""
    g, w = np.polynomial.legendre.leggauss(n)
    h = (b - a) / pieces
    return np.concatenate([a + h * (i + (g + 1) / 2) for i in range(pieces)]), np.tile(w * h / 2, pieces)


def notch1():
    """acid-1 stage 3: what the notch removes. Over its circle, the height of the half torus, at most 3."""
    r, w = nodes(0, 0.7, 24, 20)
    t = np.linspace(0, 2 * pi, 2000, endpoint=False)
    R, T = np.meshgrid(r, t, indexing="ij")
    d = np.hypot(R * np.cos(T), 38 + R * np.sin(T)) - 30
    h = np.minimum(np.sqrt(np.maximum(64 - d * d, 0)), 3)
    return float((h * R * w[:, None]).sum() * 2 * pi / len(t))


def holes4():
    """acid-4 stage 3: the cube less all seven holes. At height z the material is what the strips of the X and Y
    holes leave of the square, rectangles, less the disc of the Z hole."""
    def gaps(strips):
        merged, out, at = [], [], -20
        for lo, hi in sorted(s for s in strips if s[1] > s[0]):
            if merged and lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        for lo, hi in merged:
            out.append((at, lo))
            at = hi
        return out + [(at, 20)]

    def area(z):
        a, b = sqrt(max(0, 81 - z * z)), sqrt(max(0, 16 - z * z))
        c = sqrt(max(0, 16 - (z - 1e-5) ** 2))
        ys = gaps([(-a, a), (10 - b, 10 + b), (-10 - b, b - 10)])
        xs = gaps([(-a, a), (10 - c, 10 + c), (-10 - c, c - 10)])
        return sum((x1 - x0) * (y1 - y0) - V.polygon_disc_area([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], 9)
                   for x0, x1 in xs for y0, y1 in ys)

    kinks = [0, sqrt(32.5), 4, 4 + 1e-5, sqrt(15), sqrt(45), 9, 20]
    kinks = sorted({s * k for s in (-1, 1) for k in kinks})
    return sum(V.gauss_legendre(area, a, b, 24, 60) for a, b in zip(kinks, kinks[1:]))


def shell7():
    """acid-7 stage 6: stage 5 less the void, whose side and hole walls are offset 2 and whose floor is open."""
    side = lambda z: 100 - z * V._T18 - 2 / cos(math.radians(18))
    void = V.gauss_legendre(lambda z: pi * side(z) ** 2, 0, 198) - pi * 62 ** 2 * 82 \
        - 6 * V.gauss_legendre(lambda z: V.circles_overlap(side(z), 7, 32), 148, 198)
    # the R 0.5 rounds remove about 11 of 2,156,000; the window covers them
    return V._drafted - pi * 60 ** 2 * 80 - void


def shell8():
    """acid-8 stage 5: stage 4 less the void, a cylinder less the 120 bores grown by the 2 wall."""
    r, wr = nodes(28, 48, 8, 60)
    p, wp = nodes(0, math.radians(7.5), 8, 60)
    R, P = np.meshgrid(r, p, indexing="ij")
    h = np.zeros_like(R)
    for k in (-1, 0, 1, 2):  # the grown bores overlap their neighbours near their inner ends
        x, y = R * np.cos(P - k * pi / 12), R * np.sin(P - k * pi / 12)
        h = np.maximum(h, np.where(x >= 28, np.sqrt(np.maximum(25 - y * y, 0)), 0))
    bores = 5 * 48 * float((2 * h * R * np.outer(wr, wp)).sum())
    hole = V.gauss_legendre(lambda y: 2 * sqrt(9 - y * y) * (sqrt(2500 - y * y) - 30), -3, 3, 48, 60)
    return pi * 2500 * 120 - 120 * hole + 7 * pi * 4 * 3 - (pi * 48 ** 2 * 116 - bores)


def shell3():
    """acid-3 stage 6: stage 5 less the void: the block 1.2 in, up into the pads, less what stands in it: the
    threaded hole, the eight holes and the notch, each grown by 1.2. The thread's own offset is not followed."""
    r = 4.917 / 2 + 1.2
    notch, w = nodes(0, 2.7, 24, 20)       # half width of the grown notch, over y from 1.2
    y = np.where(notch >= 1.2, notch, 0)
    half = np.sqrt(np.maximum(2.7 ** 2 - y * y, 0))
    strip = np.where(notch >= 1.2, np.minimum(1.50001 + half, 78.8) - np.maximum(1.50001 - half, 1.2), 0)
    void = 77.6 * 57.6 * 27.6 + 6 * 0.6 ** 2 * 2 - pi * r * r * 20 - 8 * pi * 2.45 ** 2 * 10 - float((strip * w).sum()) * 4
    drilled = 144108 - pi * (4.917 / 2) ** 2 * 20 - 15 * V.THREAD_M6 - 8 * pi * 1.25 ** 2 * 10 - pi * 1.5 ** 2 / 2 * 4
    return drilled - void


def shell2():
    """acid-2 stage 5: the drafted body less the void. At height z both are the outline moved out along its normals
    by z tan 3 degrees, the void 1.5 further in; its area is A + P d + pi d**2. The R 3 round goes round both."""
    A, P, t3, c3 = V.SPLINE_AREA, V.SPLINE_PER, tan(math.radians(3)), cos(math.radians(3))
    offset = lambda d: A + P * d + pi * d * d
    body = V.gauss_legendre(lambda z: offset(z * t3), 0, 25) - V.QR * 9 * P + 4 * pi * 9 * 10
    void = V.gauss_legendre(lambda z: offset(z * t3 - 1.5 / c3), 0, 23.5) - V.QR * 1.5 ** 2 * P + 4 * pi * 1.5 ** 2 * 10
    return body - void


# ------------------------------------------------------------------ acid-9
def _face9(p):
    """Signed distance (positive outside) of the points p to the tower's first twisted face, by Newton's method."""
    a, b = V.tower_section(0), V.tower_section(100)
    a0, a1, b0, b1 = (np.array(q) for q in ([*a[0], 0], [*a[1], 0], [*b[0], 100], [*b[1], 100]))
    t = p[:, 2] / 100
    A, B = a0 + t[:, None] * (b0 - a0), a1 + t[:, None] * (b1 - a1)
    u = ((p - A) * (B - A)).sum(1) / ((B - A) ** 2).sum(1)
    for _ in range(12):
        A, B = a0 + u[:, None] * (a1 - a0), b0 + u[:, None] * (b1 - b0)
        s, st = A + t[:, None] * (B - A), B - A
        su = (1 - t)[:, None] * (a1 - a0) + t[:, None] * (b1 - b0)
        r = p - s
        E, F, G = (su * su).sum(1), (su * st).sum(1), (st * st).sum(1)
        g1, g2, d = (r * su).sum(1), (r * st).sum(1), E * G - F * F
        u, t = u + (G * g1 - F * g2) / d, t + (E * g2 - F * g1) / d
    n = np.cross(su, st)
    n /= np.linalg.norm(n, axis=1)[:, None]
    n *= -np.sign((n * (np.array([0, 0, 50.0]) - s)).sum(1))[:, None]
    return ((p - s) * n).sum(1), n


def rounds9():
    """acid-9 stage 4: what the R 1 rounds remove: along each edge of the sphere and a twisted face,
    r**2 (cot(a/2) - (pi - a)/2) per unit length at interior angle a."""
    a, b = V.tower_section(0), V.tower_section(100)
    a0, a1, b0, b1 = (np.array(q) for q in ([*a[0], 0], [*a[1], 0], [*b[0], 100], [*b[1], 100]))
    face = lambda u, t: (1 - t)[:, None] * (a0 + u[:, None] * (a1 - a0)) + t[:, None] * (b0 + u[:, None] * (b1 - b0))
    out = lambda u, t: np.linalg.norm(face(u, t) - [0, 0, 50], axis=1) - 55
    u, total = np.linspace(0, 1, 200001), 0.0
    for end in (0.0, 1.0):
        lo, hi = np.full(len(u), end), np.full(len(u), 0.5)
        for _ in range(60):
            mid = (lo + hi) / 2
            beyond = out(u, mid) > 0
            lo, hi = np.where(beyond, mid, lo), np.where(beyond, hi, mid)
        on = out(u, np.full(len(u), end)) > 0          # the sphere cuts this ruling before the tower's end
        p = face(u, hi)
        n = _face9(p)[1]
        ang = pi - np.arccos(np.clip((n * (p - [0, 0, 50]) / 55).sum(1), -1, 1))
        rate = 1 / np.tan(ang / 2) - (pi - ang) / 2
        step = np.linalg.norm(np.diff(p, axis=0), axis=1) * (on[1:] & on[:-1])
        total += float((step * (rate[1:] + rate[:-1]) / 2).sum())
    return 4 * total


def void9():
    """acid-9 stage 5's void: the points more than 1 from every face that is kept, up to the open top."""
    z, wz = nodes(1, 100, 8, 25)
    ph, wp = nodes(0, pi / 2, 8, 20)
    Z, P = (m.ravel() for m in np.meshgrid(z, ph, indexing="ij"))
    lo, hi = np.full(len(Z), V._bore9), np.full(len(Z), 29.0)
    for _ in range(34):
        m = (lo + hi) / 2
        far = np.full(len(Z), -1e9)
        for k in range(4):
            a = P - k * pi / 2
            far = np.maximum(far, _face9(np.stack([m * np.cos(a), m * np.sin(a), Z], 1))[0])
        lo, hi = np.where(far < -1, m, lo), np.where(far < -1, hi, m)
    r2 = np.minimum(lo ** 2, 54 ** 2 - (Z - 50) ** 2) - (V._bore9 + 1) ** 2
    return 4 * float((np.outer(wz, wp).ravel() * np.maximum(r2, 0)).sum()) / 2


def main():
    r9 = rounds9()
    rows = [("NOTCH1", notch1(), 1e-6), ("HOLES4", holes4(), 1e-8), ("SHELL2", shell2(), 1e-6), ("SHELL3", shell3(), 1e-6),
            ("SHELL7", shell7(), 1e-6), ("SHELL8", shell8(), 1e-5), ("ROUNDS9", r9, 1e-4),
            ("SHELL9", V._sphere9 - r9 - void9(), 1e-5)]
    bad = 0
    for name, got, tol in rows:
        held = getattr(V, name, float("nan"))
        ok = abs(got - held) <= tol * abs(got)
        bad += not ok
        print("%-8s %16.6f   values.py has %16.6f   %s" % (name, got, held, "ok" if ok else "DIFFERS"))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
