"""Expected values for every stage of the eleven acid tests, worked out from the dimensions in TESTS.md.

Plain Python, no CAD program: each number is a closed form, a quadrature of an exact shape, or a
window bounded by simpler shapes. Every pipeline imports this file and checks its results against it.

A stage's checks (any may be absent):
  bodies      exact number of solids
  vol         ("exact", V)          total volume, to EXACT_REL relative
              ("delta", lo, hi)     the change from the previous stage's measured volume lies in [lo, hi],
                                    widened by DELTA_SLACK_REL x the previous total (measurement noise)
              ("window", lo, hi)    total volume lies in [lo, hi]
              ("times", k)          total volume is k times the previous stage's measured volume, to SAME_REL
                                    relative: a split, a move or a mirror changes no volume
  solid_vol   [V, ...]              each value is the volume of some solid, to EXACT_REL relative
  inside      [(x, y, z), ...]      points that must be inside the result
  outside     [(x, y, z), ...]      points that must be outside it
  new_faces   (lo, hi)              the faces the stage adds, counted over the whole result. Only where the change
                                    is too small for a volume or a probe to show it

volume_problems and face_problems apply the volume and face checks. Every harness calls them, so no program is
held to a different rule.

Programs report volume by numerical integration. EXACT_REL, SAME_REL and DELTA_SLACK_REL leave room for that,
not for a different shape: a wrong shape shows in the probes, the body count, or a much larger error.

The numbers in capitals (NOTCH1, HOLES4, ...) are integrals too heavy to repeat on every import. quadrature.py
works each one out from the dimensions and compares it with the one here.

python expected/values.py           prints the exact values
python expected/quadrature.py       checks the integrals (needs numpy)
python expected/values.py --poles   prints acid-2's outline as Bezier segments (control points)
"""
import math
import sys
from math import acos, atan2, cos, pi, radians, sin, sqrt, tan

EXACT_REL = 1e-5
DELTA_SLACK_REL = 1e-6
SAME_REL = 2e-5  # two measurements of one volume, each to EXACT_REL
QR = 1 - pi / 4  # a round of radius r on a straight 90-degree edge removes QR * r**2 per unit length


# ------------------------------------------------------------------ geometry helpers
class PeriodicSpline:
    """The C2 periodic cubic through the points, parameterised by chord length (acid-2's outline)."""

    def __init__(self, pts):
        n = len(pts)
        self.p, self.h = pts, [math.dist(pts[(i + 1) % n], pts[i]) for i in range(n)]
        self.d = [self._slopes(k) for k in range(2)]

    def _slopes(self, k):
        n, p, h = len(self.p), self.p, self.h
        m = [[0.0] * n + [0.0] for _ in range(n)]
        for i in range(n):
            hp, hn = h[i - 1], h[i]
            m[i][(i - 1) % n] += hn
            m[i][i] += 2 * (hp + hn)
            m[i][(i + 1) % n] += hp
            m[i][n] = 3 * (hn * (p[i][k] - p[i - 1][k]) / hp + hp * (p[(i + 1) % n][k] - p[i][k]) / hn)
        for c in range(n):
            for r in range(n):
                if r != c:
                    f = m[r][c] / m[c][c]
                    m[r] = [x - f * y for x, y in zip(m[r], m[c])]
        return [m[i][n] / m[i][i] for i in range(n)]

    def at(self, i, t, deriv=False):
        n, h = len(self.p), self.h[i]
        if deriv:
            w = (6 * t * t - 6 * t, 3 * t * t - 4 * t + 1, -6 * t * t + 6 * t, 3 * t * t - 2 * t)
        else:
            w = (2 * t ** 3 - 3 * t * t + 1, t ** 3 - 2 * t * t + t, -2 * t ** 3 + 3 * t * t, t ** 3 - t * t)
        return [w[0] * self.p[i][k] + w[1] * h * self.d[k][i] + w[2] * self.p[(i + 1) % n][k]
                + w[3] * h * self.d[k][(i + 1) % n] for k in range(2)]

    def bezier(self):
        """Each segment as 4 Bezier control points; the segments join C2 at the given points."""
        n, out = len(self.p), []
        for i in range(n):
            p0, p1, h = self.p[i], self.p[(i + 1) % n], self.h[i]
            d0 = [h * self.d[k][i] for k in range(2)]
            d1 = [h * self.d[k][(i + 1) % n] for k in range(2)]
            out.append([list(p0), [p0[0] + d0[0] / 3, p0[1] + d0[1] / 3],
                        [p1[0] - d1[0] / 3, p1[1] - d1[1] / 3], list(p1)])
        return out

    def area_perimeter(self, steps=4000):
        """Green's theorem and arc length, by Simpson's rule on each segment."""
        area = per = 0.0
        for i in range(len(self.p)):
            fa, fp = [], []
            for j in range(steps + 1):
                t = j / steps
                (x, y), (dx, dy) = self.at(i, t), self.at(i, t, True)
                fa.append(x * dy - y * dx)
                fp.append(math.hypot(dx, dy))
            simp = lambda f: (f[0] + f[-1] + 4 * sum(f[1:-1:2]) + 2 * sum(f[2:-1:2])) / (3 * steps)
            area += simp(fa) / 2
            per += simp(fp)
        return area, per


def circles_overlap(R, r, d):
    """The overlap area of circles of radii R and r whose centres are d apart."""
    if d >= R + r:
        return 0.0
    if d <= abs(R - r):
        return pi * min(R, r) ** 2
    a = r * r * math.acos((d * d + r * r - R * R) / (2 * d * r))
    b = R * R * math.acos((d * d + R * R - r * r) / (2 * d * R))
    c = 0.5 * sqrt((-d + r + R) * (d + r - R) * (d - r + R) * (d + r + R))
    return a + b - c


def circle_lens(r, d):
    """The overlap area of two circles of radius r whose centres are d apart."""
    if d >= 2 * r:
        return 0.0
    return 2 * r * r * math.acos(d / (2 * r)) - d / 2 * sqrt(4 * r * r - d * d)


def _seg_circle(ax, ay, bx, by, r):
    """Signed area of the triangle (origin, a, b) intersected with the disc of radius r at the origin."""
    def sector(px, py, qx, qy):
        return 0.5 * r * r * atan2(px * qy - py * qx, px * qx + py * qy)
    dx, dy = bx - ax, by - ay
    A, B, C = dx * dx + dy * dy, 2 * (ax * dx + ay * dy), ax * ax + ay * ay - r * r
    disc = B * B - 4 * A * C
    ins_a, ins_b = C <= 0, bx * bx + by * by <= r * r
    if disc <= 0:
        return sector(ax, ay, bx, by)
    s = sqrt(disc)
    t1, t2 = (-B - s) / (2 * A), (-B + s) / (2 * A)
    if ins_a and ins_b:
        return 0.5 * (ax * by - ay * bx)
    if ins_a:
        px, py = ax + t2 * dx, ay + t2 * dy
        return 0.5 * (ax * py - ay * px) + sector(px, py, bx, by)
    if ins_b:
        px, py = ax + t1 * dx, ay + t1 * dy
        return sector(ax, ay, px, py) + 0.5 * (px * by - py * bx)
    if 0 < t1 < 1 and 0 < t2 < 1:
        p1x, p1y, p2x, p2y = ax + t1 * dx, ay + t1 * dy, ax + t2 * dx, ay + t2 * dy
        return sector(ax, ay, p1x, p1y) + 0.5 * (p1x * p2y - p1y * p2x) + sector(p2x, p2y, bx, by)
    return sector(ax, ay, bx, by)


def polygon_disc_area(poly, r):
    """The area of a convex polygon (centred anywhere) intersected with the disc of radius r at the origin."""
    n = len(poly)
    return abs(sum(_seg_circle(*poly[i], *poly[(i + 1) % n], r) for i in range(n)))


def gauss_legendre(f, a, b, n=48, pieces=40):
    """Composite Gauss-Legendre quadrature (nodes by Newton iteration)."""
    xs, ws = [], []
    for i in range(1, n + 1):
        x = cos(pi * (i - 0.25) / (n + 0.5))
        for _ in range(100):
            p0, p1 = 1.0, x
            for k in range(2, n + 1):
                p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
            dp = n * (x * p1 - p0) / (x * x - 1)
            x -= p1 / dp
        xs.append(x)
        ws.append(2 / ((1 - x * x) * dp * dp))
    total, hw = 0.0, (b - a) / pieces
    for j in range(pieces):
        lo = a + j * hw
        total += sum(w * f(lo + (x + 1) * hw / 2) for x, w in zip(xs, ws)) * hw / 2
    return total


# ------------------------------------------------------------------ the checks every harness shares
def volume_problems(exp, total, prev, solids):
    """What is wrong with a stage's volumes: exp is the stage's entry in TESTS, total the result's volume, prev the
    previous stage's measured volume (None if it has none) and solids each solid's volume."""
    bad = []
    v = exp.get("vol")
    if v:
        slack = DELTA_SLACK_REL * abs(prev or 0)
        if v[0] == "exact" and not abs(total - v[1]) <= EXACT_REL * max(1.0, abs(v[1])):
            bad.append("volume %.6f, expected %.6f" % (total, v[1]))
        elif v[0] == "window" and not v[1] <= total <= v[2]:
            bad.append("volume %.6f outside [%.6f, %.6f]" % (total, v[1], v[2]))
        elif v[0] == "delta" and prev is not None and not v[1] - slack <= total - prev <= v[2] + slack:
            bad.append("volume change %.6f outside [%.6f, %.6f]" % (total - prev, v[1], v[2]))
        elif v[0] == "times" and prev is not None and not abs(total - v[1] * prev) <= SAME_REL * abs(v[1] * prev):
            bad.append("volume %.6f, expected %.6f, %s" % (
                total, v[1] * prev, "as before" if v[1] == 1 else "%g times the volume before" % v[1]))
    for sv in exp.get("solid_vol", []):
        if not any(abs((x or 0) - sv) <= EXACT_REL * max(1.0, sv) for x in solids):
            bad.append("no solid of volume %.6f (have %s)" % (sv, ", ".join("%.6f" % (x or 0) for x in solids)))
    return bad


def face_problems(exp, faces, prev_faces):
    """What is wrong with a stage's face count: faces and prev_faces are the whole result's, now and a stage earlier."""
    if "new_faces" not in exp:
        return []
    if faces is None or prev_faces is None:
        return ["the faces were not counted"]
    lo, hi = exp["new_faces"]
    n = faces - prev_faces
    return [] if lo <= n <= hi else ["%d new faces, expected %d to %d" % (n, lo, hi)]


# ------------------------------------------------------------------ acid-1 Seamstress
_t1 = pi ** 2 * 30 * 64
_bx = sqrt(30 ** 2 - 0.95001 ** 2)
NOTCH1 = 1.539556  # what the notch takes out of the half torus
A1 = {
    1: dict(bodies=1, vol=("exact", _t1), outside=[(30, 0, -0.5)], inside=[(30, 0, 4)]),
    2: dict(bodies=1, vol=("exact", _t1 + pi * 0.95 ** 2 * 1.9), inside=[(_bx, 0.95001, -1)]),
    3: dict(bodies=1, vol=("delta", -1.15 * NOTCH1, -0.85 * NOTCH1), outside=[(0, 38.1, 0.5)], inside=[(0, 36.5, 0.5)]),
    # the tube curves away from the flat, so a round there takes more than on a straight edge
    4: dict(bodies=1, vol=("delta", -QR * 0.64 * 2 * pi * (38 + 22) * 1.5, -QR * 0.64 * 2 * pi * (38 + 22)), outside=[(-37.9, 0, 0.05)]),
    5: dict(bodies=1, vol=("window", 3900, 4600), outside=[(-30, 0, 4)], inside=[(-30, 0, 7.7)]),
    # each hole goes through two 0.6 walls, both level at the centre circle
    6: dict(bodies=1, vol=("delta", -12 * pi * 0.25 * 1.2 * 1.05, -12 * pi * 0.25 * 1.2 * 0.95), outside=[(30 * cos(radians(15)), 30 * sin(radians(15)), 7.7)]),
    7: dict(bodies=2, vol=("times", 1), inside=[(-36.6, 0, 3.9), (-36.6, 0, 4.1)]),
    8: dict(bodies=2, vol=("times", 1), inside=[(10000 - 30, 0, 7.7)], outside=[(10000 - 30, 0, 4)]),
}

# ------------------------------------------------------------------ acid-2 Spline bracelet
SPLINE_PTS = [(60, 0), (42, 30), (0, 40), (-42, 30), (-60, 0), (-42, -28), (0, -35), (42, -28)]
SPLINE = PeriodicSpline(SPLINE_PTS)
SPLINE_AREA, SPLINE_PER = SPLINE.area_perimeter()
# Spline solids: volume is a +-0.5% window at first, because programs integrate B-spline volumes coarsely
# (FreeCAD 1.1.4 reports this extrusion 0.15% low, 270 of 184,279). The changes a stage makes are smaller than the
# body, so they get 15% and more. The probes carry the exact checks.
_round2 = QR * 9 * SPLINE_PER
_tan3 = tan(radians(3))
_draft2 = SPLINE_PER * _tan3 * 25 ** 2 / 2 + pi * _tan3 ** 2 * 25 ** 3 / 3
SHELL2 = 23180.856777  # the outline moved out by the draft, less the void 1.5 further in
A2 = {
    1: dict(bodies=1, vol=("window", 25 * SPLINE_AREA * 0.995, 25 * SPLINE_AREA * 1.005),
            inside=[(0, 0, 12.5), (59.9, 0, 12.5)], outside=[(60.1, 0, 12.5), (54.85, 16.9, 12.5)]),
    2: dict(bodies=1, vol=("delta", -1.15 * _round2, -0.85 * _round2), outside=[(59.9, 0, 24.9)], inside=[(57, 0, 22)]),
    3: dict(bodies=1, vol=("delta", 0.85 * 4 * pi * 90, 1.15 * 4 * pi * 90), inside=[(30, 12, 34), (-30, -12, 34)]),
    4: dict(bodies=1, vol=("delta", 0.8 * _draft2, 1.2 * _draft2), inside=[(60.5, 0, 20)]),
    5: dict(bodies=1, vol=("window", 0.98 * SHELL2, 1.02 * SHELL2), outside=[(0, 0, 10)], inside=[(0, 0, 24), (30, 12, 34)]),
    # each hole takes the 1.5 roof of its boss, and a ring from 1.5 to 2 off the 10 of boss wall below it
    6: dict(bodies=1, vol=("delta", -1.02 * 94 * pi, -0.98 * 94 * pi), outside=[(30, 12, 30), (-30, -12, 24)]),
    7: dict(bodies=2, vol=("times", 2), outside=[(130, 12, 30)], inside=[(130, 0, 24)]),
    # the bar, 2500, less what lies in the two 1.5 walls it runs into: at least 75 each, more where they slant
    8: dict(bodies=1, vol=("delta", 2500 - 2 * 75 * 1.5, 2500 - 2 * 75), inside=[(80, 0, 2.5)]),
}

# ------------------------------------------------------------------ acid-3 Hollow clockwork
_m6_minor = 4.917 / 2
_BORE3 = pi * _m6_minor ** 2 * 20
# The basic M6 x 1 thread's groove: 60 degrees, out to the major radius 3, where it is 1/8 wide. Per mm of length.
_open = lambda q: 1 / 8 + 2 * tan(radians(30)) * (3 - q)
THREAD_M6 = gauss_legendre(lambda q: 2 * pi * q * _open(q), _m6_minor, 3, 8, 4)
SHELL3 = 22253.926906  # with the thread's own offset left out
A3 = {
    1: dict(bodies=1, vol=("exact", 144000.0)),
    2: dict(bodies=1, vol=("exact", 144108.0), inside=[(20, 20, 31)]),
    # The bore and the thread. A program may cut its thread to a tolerance class rather than the basic profile, and a
    # class only makes an internal thread larger (Fusion's 6H takes 76, the basic profile 59.5): up to 80 passes.
    # A V that is too narrow, or no thread at all, does not.
    3: dict(bodies=1, vol=("delta", -_BORE3 - 80, -_BORE3 - 0.95 * 15 * THREAD_M6), outside=[(40, 30, 25), (40, 30, 12)]),
    4: dict(bodies=1, vol=("delta", -8 * pi * 1.25 ** 2 * 10 - 2 * pi * 1.25 ** 2 * 2, -8 * pi * 1.25 ** 2 * 10),
            outside=[(52, 30, 25)]),
    5: dict(bodies=1, vol=("delta", -pi * 1.5 ** 2 / 2 * 4, -pi * 1.5 ** 2 / 2 * 4),
            outside=[(1.5, 0.5, 29)], inside=[(0.005, 0.5, 29)]),
    6: dict(bodies=1, vol=("window", 0.98 * SHELL3, 1.02 * SHELL3), outside=[(10, 10, 10)], inside=[(0.6, 10, 10)]),
    7: dict(bodies=1, vol=("delta", -QR * 0.25 * 280 * 1.15, -QR * 0.25 * 280 * 0.85), outside=[(79.95, 59.95, 29.95)]),
}

# ------------------------------------------------------------------ acid-4 Crossfire
_r = 9
_tri = 3 * pi * _r * _r * 40 - 3 * (16 / 3) * _r ** 3 + 8 * (2 - sqrt(2)) * _r ** 3
_cyls = 2 * pi * 25 * 60 - circle_lens(5, 9.99999) * 60
_sph_cap = pi * 1e-5 ** 2 * (3 * 5 - 1e-5) / 3
HOLES4 = 39190.471286  # the cube less all seven holes
A4 = {
    1: dict(bodies=1, vol=("exact", 64000.0)),
    2: dict(bodies=1, vol=("exact", 64000.0 - _tri), outside=[(0, 0, 0), (15, 0, 0)]),
    # 0.05% rather than EXACT_REL: FreeCAD integrates these crossing holes 0.018% low on the right shape
    3: dict(bodies=1, vol=("window", 0.9995 * HOLES4, 1.0005 * HOLES4), outside=[(10, 10, 0), (15, 10, 0)]),
    4: dict(bodies=2, solid_vol=[_cyls], inside=[(30, 0, 0)]),
    5: dict(bodies=2, solid_vol=[_cyls + 4 / 3 * pi * 125 - _sph_cap], inside=[(26, 0, 39)]),
    6: dict(bodies=2, vol=("delta", -QR * 4 * 40 * 12, -QR * 4 * 36 * 12), outside=[(19.9, 19.9, 0)]),
}

# ------------------------------------------------------------------ acid-5 Corner cascade
_shell5 = 0.4 * (2 * 30 * 10 + 2 * 20 * 10 + 30 * 20)
A5 = {
    1: dict(bodies=1, vol=("exact", 6000.0)),
    2: dict(bodies=1, vol=("exact", 6000 - 4 * QR * 1.3 ** 2 * 10), outside=[(1000.05, 1000.05, 1005)]),
    3: dict(bodies=1, vol=("delta", -QR * 1.29 ** 2 * 100, -QR * 1.29 ** 2 * (2 * 27.4 + 2 * 17.4) * 0.8),
            outside=[(1015, 1000.05, 1009.95)]),
    # A bevel 0.00002 wide takes 5e-9 off the volume, less than a program can be asked to report, and no probe fits in
    # it. The faces show it: one for the bevel, and at most one at each end. Bevelling the whole bottom loop adds 8.
    4: dict(bodies=1, vol=("delta", -1e-3, 0), new_faces=(1, 3)),
    5: dict(bodies=1, vol=("delta", -1e-3, 0), new_faces=(1, 3)),
    6: dict(bodies=1, vol=("window", _shell5 * 0.85, _shell5 * 1.05),
            outside=[(1015, 1010, 1005)], inside=[(1015, 1019.8, 1005)]),
}

# ------------------------------------------------------------------ acid-6 Needle and planet
_z0 = 499.99975
_cap = pi * (500 - _z0) ** 2 * (3 * 500 - (500 - _z0)) / 3
_sph = 4 / 3 * pi * 500 ** 3 - _cap
_ring = pi ** 2 * 500 * 0.25
_r1 = 0.5 - 1000 * tan(radians(0.02))
_needle = pi * 1000 / 3 * (0.25 + 0.5 * _r1 + _r1 * _r1)
# the ring's void: the half disc of radius 0.44 above 0.06, turned about Z
_void6 = 2 * pi * 500 * (0.44 ** 2 * acos(0.06 / 0.44) - 0.06 * sqrt(0.44 ** 2 - 0.06 ** 2))
# the pin is round: 0.057 is inside and 0.063 outside in every direction (a square one fails at the diagonals)
_pin = lambda rad: [(rad * cos(radians(a)), rad * sin(radians(a)), 500.05) for a in range(0, 360, 45)]
A6 = {
    1: dict(bodies=1, vol=("exact", _sph), outside=[(0, 0, 500.01)], inside=[(0, 0, 499.99)]),
    2: dict(bodies=1, inside=[(0, 0, 500.05)] + _pin(0.057), outside=_pin(0.063)),
    3: dict(bodies=2, solid_vol=[_ring], inside=[(500, 0, 600.25)]),
    4: dict(bodies=2, solid_vol=[_ring - _void6], outside=[(500, 0, 600.25)], inside=[(500, 0, 600.47)]),
    5: dict(bodies=3, solid_vol=[_needle], inside=[(0, 0, -1100)], outside=[(0.3, 0, -700)]),
    6: dict(bodies=2, inside=[(0, 0, -550)]),
}

# ------------------------------------------------------------------ acid-7 Volcano
_cone = pi * 200 / 3 * (100 ** 2 + 100 * 40 + 40 ** 2)
_T18 = tan(radians(18))
_R7 = lambda z: 100 - z * _T18  # the drafted side's radius at height z
_drafted = gauss_legendre(lambda z: pi * _R7(z) ** 2, 0, 200)     - 6 * gauss_legendre(lambda z: circles_overlap(_R7(z), 5, 32), 150, 200)
# The R 0.5 round on the top face's outer loop: the rim arcs (the top meets the side at 108 degrees)
# and the six hole arcs inside the rim (the top meets the hole walls at 90 degrees). A round on a
# straight edge of interior angle a removes r**2 * (cot(a/2) - (pi - a)/2) per unit length: QR * r**2
# at 90 degrees, less at 108. The window runs from every edge at the 90-degree rate (+10%) to every
# edge at the 108-degree rate (-20%), which leaves room for the corner blends where the loop turns.
_Rt = _R7(200)
_rim7 = _Rt * (2 * pi - 12 * acos((32 ** 2 + _Rt ** 2 - 25) / (2 * 32 * _Rt)))
_holes7 = 6 * 5 * (2 * pi - 2 * acos((_Rt ** 2 - 32 ** 2 - 25) / (2 * 32 * 5)))
_r108 = 1 / tan(radians(54)) - (pi - radians(108)) / 2
SHELL7 = 288349.172121  # before the R 0.5 rounds, which take 11
# In acid-7 and acid-8 the void runs round the outside corners of the holes. SHELL7 and SHELL8 take the offset faces on
# to a sharp corner there; a program that rounds the corner instead keeps the wall too, with 0.1% and 0.9% less in it.
A7 = {
    1: dict(bodies=1, vol=("exact", _cone)),
    2: dict(bodies=1, vol=("exact", _cone - 6 * pi * 25 * 50), outside=[(32, 0, 190)]),
    3: dict(bodies=1, vol=("exact", _drafted), outside=[(36, 0, 195), (36, 0, 199)],
            inside=[(30, 10, 100), (35.5, 0, 140)]),
    4: dict(bodies=1, vol=("delta", -QR * 0.25 * (_rim7 + _holes7) * 1.1, -_r108 * 0.25 * (_rim7 + _holes7) * 0.8),
            outside=[(35.0, 4.95, 199.95)]),
    5: dict(bodies=1, vol=("delta", -pi * 60 ** 2 * 80, -pi * 60 ** 2 * 80), outside=[(0, 0, 40)]),
    # Two bodies. The shell wraps the pocket in its own 2 wall, a liner at r 60-62 from z 0 to 80
    # with its roof up to z 82, and the only face that joined it to the outer wall is the bottom
    # face the shell removes. At z = 82 the outer wall's inside face is at 100 - 82 tan 18 deg
    # - 2 / cos 18 deg = 71.25, 9.25 clear of the liner (8.80 square to the wall), so the liner
    # stands free in the hollow (cad-acid-tests#1). Probes: in the liner's wall, and in that gap.
    6: dict(bodies=2, vol=("window", 0.997 * SHELL7, 1.001 * SHELL7), outside=[(0, 0, 150), (66, 0, 40)], inside=[(0, 0, 199), (61, 0, 40)]),
}

# ------------------------------------------------------------------ acid-8 Lattice drum
_hole = pi * 9 * 20
SHELL8 = 217299.263161
_w8 = lambda z: (49 * cos(radians(7.5)), 49 * sin(radians(7.5)), z)  # in the drum's wall, midway between two holes
A8 = {
    1: dict(bodies=1, vol=("exact", pi * 50 ** 2 * 120)),
    2: dict(bodies=1, vol=("delta", -24 * _hole, -24 * _hole * 0.99), outside=[(40, 0, 20)]),
    3: dict(bodies=1, vol=("delta", -4 * 24 * _hole, -4 * 24 * _hole * 0.99), outside=[(40, 0, 100)]),
    4: dict(bodies=1, vol=("delta", 7 * pi * 4 * 3, 7 * pi * 4 * 3), inside=[(30, 0, 122)]),
    5: dict(bodies=1, vol=("window", 0.99 * SHELL8, 1.001 * SHELL8), outside=[(0, 0, 60)], inside=[(49, 0, 50)]),
    6: dict(bodies=2, vol=("times", 1), inside=[_w8(60.9), _w8(61.1)], outside=[(0, 0, 60.9), (0, 0, 61.1)]),
    # the upper body runs from 61 to 123, so its mirror image runs from 157 to 219, bosses down
    7: dict(bodies=3, inside=[(30, 0, 157.5), (0, 30, 157.5), _w8(210), _w8(218.9)],
            outside=[(0, -30, 157.5), (0, 0, 200), _w8(219.1), (30, 0, 341.5)]),
}


# ------------------------------------------------------------------ acid-9 Twisted tower
def tower_section(z):
    """The loft's cross-section at height z: the square whose corners move straight from the
    bottom square's corners to the top square's corners, 45 degrees further around."""
    t = z / 100
    out = []
    for i in range(4):
        a = radians(45 + 90 * i)
        b = radians(90 + 90 * i)
        ra = 20 * sqrt(2)
        out.append(((1 - t) * ra * cos(a) + t * ra * cos(b), (1 - t) * ra * sin(a) + t * ra * sin(b)))
    return out


def _shoelace(p):
    return abs(sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))) / 2


_bore9 = 36.94 / 2
_loft = gauss_legendre(lambda z: _shoelace(tower_section(z)), 0, 100)
_cut9 = _loft - pi * _bore9 ** 2 * 100
_sphere9 = gauss_legendre(lambda z: polygon_disc_area(tower_section(z), sqrt(55 ** 2 - (z - 50) ** 2)), 0, 100) \
    - pi * _bore9 ** 2 * 100
_mid = tower_section(50)
_mid_in = sqrt(_mid[0][0] ** 2 + _mid[0][1] ** 2) / sqrt(2)


def _along(z, rad):
    """A point at height z on the ray toward the section's first corner, at radius rad."""
    c = tower_section(z)[0]
    ang = atan2(c[1], c[0])
    return (rad * cos(ang), rad * sin(ang), z)


def _quarter(p, k):
    """The point turned k quarter turns about Z."""
    for _ in range(k):
        p = (-p[1], p[0], p[2])
    return p


ROUNDS9 = 14.815041  # what the R 1 rounds take, their ends not followed
SHELL9 = 20897.398781


A9 = {
    1: dict(bodies=1, vol=("exact", _loft), inside=[_along(10, 23), _along(50, 26)], outside=[_along(50, 26.3)]),
    2: dict(bodies=1, vol=("exact", _cut9), outside=[(0, 0, 50), (0, 18.4, 50)], inside=[_along(10, 23)]),
    3: dict(bodies=1, vol=("exact", _sphere9), outside=[(19.9, 19.9, 0.1)], inside=[_along(10, 23)]),
    4: dict(bodies=1, vol=("delta", -1.15 * ROUNDS9, -0.85 * ROUNDS9)),
    5: dict(bodies=1, vol=("window", 0.9995 * SHELL9, 1.0005 * SHELL9), outside=[_along(10, 23)], inside=[_along(10, 27)]),
    6: dict(bodies=2, vol=("times", 1), inside=[_quarter(_along(10, 27), k) for k in (1, 3)],
            outside=[_quarter(_along(10, 23), k) for k in (1, 3)]),
}

# ------------------------------------------------------------------ acid-10 Near misses
_h10 = 2e-5  # the dips and the groove: 0.00002 deep, clearly past a 0.00001 tolerance
_seg = 10 * 10 * math.acos(1 - _h10 / 10) - (10 - _h10) * sqrt(2 * 10 * _h10 - _h10 ** 2)  # circular segment, r 10
_cap10 = pi * _h10 ** 2 * (3 * 15 - _h10) / 3  # spherical cap, R 15
_F = (1e6, 1e6, 0)
A10 = {
    1: dict(bodies=1, vol=("exact", 125000.0)),
    2: dict(bodies=1, vol=("exact", 125000 + pi * 100 * 50 - _seg * 50), inside=[(25, 25, 55), (25, 25, 50.000005)]),
    3: dict(bodies=1, vol=("exact", 125000 + pi * 100 * 50 - _seg * 50 + 4 / 3 * pi * 15 ** 3 - _cap10),
            inside=[(79, 25, 25), (50.000005, 25, 25)]),
    # in the groove at its mid-depth; past its floor; beside it at the same depth
    4: dict(bodies=1, outside=[(25, _h10 / 2, 25)], inside=[(25, 2 * _h10, 25), (15, _h10 / 2, 25)]),
    5: dict(bodies=1, vol=("delta", -4 * QR * 25 * 50, -4 * QR * 25 * 50), outside=[(0.1, 0.1, 25)]),
    6: dict(bodies=1, vol=("times", 1),
            outside=[(_F[0] + 25, _F[1] + _h10 / 2, 25), (_F[0] + 0.1, _F[1] + 0.1, 25)],
            inside=[(_F[0] + 25, _F[1] + 2 * _h10, 25), (_F[0] + 79, _F[1] + 25, 25)]),
}

# ------------------------------------------------------------------ acid-11 Orrery
_ring11 = _t1 + pi * 0.95 ** 2 * 1.9 - NOTCH1
_cam11 = (25 * SPLINE_AREA - _round2 + 4 * pi * 90) / 64 - pi * 6.25  # acid-2 at stage 3, scaled, less the axle hole
A11 = {
    1: dict(bodies=1, vol=("exact", 160000 + 2 * pi * 9 * 2), inside=[(-40, 0, 11), (0, 0, 5)]),
    2: dict(bodies=2, vol=("delta", _ring11 - 1, _ring11 + 1), inside=[(-10, 0, 34), (-70, 0, 34)]),
    3: dict(bodies=3, vol=("delta", 0.99 * _cam11, 1.01 * _cam11), inside=[(15.5, 0, 33)], outside=[(13.5, 0, 33)]),
    4: dict(),
    5: dict(motion=dict(ratio=-3, steps=[10 * k for k in range(36)], tol_deg=1e-6)),
    6: dict(interference="none"),
}
CAM_REACH = 0.25 * 60.01286919118682  # the outline's farthest point from its axis, scaled
RIM_GAP = 53.5 - 38 - CAM_REACH

TESTS = {"acid-1": A1, "acid-2": A2, "acid-3": A3, "acid-4": A4, "acid-5": A5,
         "acid-6": A6, "acid-7": A7, "acid-8": A8, "acid-9": A9, "acid-10": A10, "acid-11": A11}
NAMES = {"acid-1": "Seamstress", "acid-2": "Spline bracelet", "acid-3": "Hollow clockwork", "acid-4": "Crossfire",
         "acid-5": "Corner cascade", "acid-6": "Needle and planet", "acid-7": "Volcano", "acid-8": "Lattice drum",
         "acid-9": "Twisted tower", "acid-10": "Near misses", "acid-11": "Orrery"}

if __name__ == "__main__":
    if "--poles" in sys.argv:
        for i, seg in enumerate(SPLINE.bezier()):
            print("segment %d: %s" % (i, ", ".join("(%.12f, %.12f)" % tuple(p) for p in seg)))
        sys.exit()
    print("acid-2 outline area %.9f perimeter %.9f; acid-9 mid-height half-width %.6f" % (SPLINE_AREA, SPLINE_PER, _mid_in))
    for name, stages in TESTS.items():
        for n, c in stages.items():
            if "vol" in c and c["vol"][0] == "exact":
                print("%s stage %d  V = %.6f" % (name, n, c["vol"][1]))
