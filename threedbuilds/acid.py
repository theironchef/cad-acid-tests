"""Build the acid tests in Claude 3D Builds (the claude.ai artifact type), stage by stage.

    python threedbuilds/acid.py PATH/cad --kernel NAME [acid-1 ...] [--out FILE] [--keep DIR]

3D Builds keeps a design as text files in its CAD language, Partdown, and ships a command
(`cli.mjs`; PATH/cad is a script that runs it) which builds them with the same kernel as its
page. Each stage here is the whole design up to that stage, written by hand from TESTS.md and
built from nothing. No language model takes part when it runs.

What the program says itself: errors, "Fault found" (not a valid solid), the total volume (its
own check, printed unrounded) and, in acid-11, interference (`no_collisions`). Its command has
no exact point test, so the solids are counted, measured one by one and probed in the STEP file
it exports, read with Open CASCADE (`pip install cadquery-ocp`). A program that cannot export
a stage has not built it. A test that passes every stage is meshed from that file and drawn by
tools/render.py as docs/img/<test>-claude-3d-builds-<kernel>.png.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "expected"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import render  # noqa: E402
import values  # noqa: E402

UP = 10 ** 9
LIMIT = 300


# ------------------------------------------------------------------ writing a design
def part(lines, material=True):
    return ('partdown 2\npart "Part" {\n  material "6061-T6"\n' + "\n".join("  " + l for l in lines)
            + "\n  frame base = place(origin: [0, 0, 0], z: [0, 0, 1], x: [1, 0, 0])\n}\n")


def assembly(uses):
    """`uses`: (name, file and options, origin) of each part."""
    a = ["partdown 2", 'assembly "Test" {']
    for n, f, o in uses:
        a += [f"  use {n} = part({f})",
              f"  frame at_{n} = place(origin: [{', '.join(repr(c) for c in o)}], z: [0, 0, 1], x: [1, 0, 0])",
              f"  joint j_{n} = fixed(at_{n}, {n}.base, same_way: true)"]
    return "\n".join(a + ["}", ""])


def grow(steps):
    """Each stage's lines after those of the stages before it."""
    out, lines = [], []
    for s in steps:
        lines = lines + s
        out.append(lines)
    return out


def single(steps):
    return [{"main.part": part(l)} for l in grow(steps)]


def near(*pts):
    return " + ".join("edges(near: [%s])" % ", ".join(repr(c) for c in p) for p in pts)


# ------------------------------------------------------------------ the tests
def acid1():
    s = grow([
        ["sketch ring_plan on xz { ring = circle(r: 8, center: [30, 0]) }",
         "torus = revolve(ring_plan, axis: y)",
         "half_cut = cut(below: xy(0))"],
        ["sketch boss_plan on xy { boss = circle(d: 1.9, center: [sqrt(30 * 30 - 0.95001 * 0.95001), 0.95001]) }",
         "boss = extrude(boss_plan, 1.9, down: true)"],
        ["frame under = place(origin: [0, 38, 0], z: [0, 0, -1], x: [1, 0, 0])",
         "sketch notch_plan on under { notch = circle(r: 0.7) }",
         "notch = cut(notch_plan, depth: 3)"],
        ["rims = fillet(%s, 0.8)" % near((-38, 0, 0), (-22, 0, 0), (0, 37.3, 0))],
        ["hollow = shell(open: boss.end, wall: 0.6)"],
        ["sketch hole_plan on xy { holes = repeat(circle(d: 1), at: ring(center: [0, 0], d: 60, count: 12, start: 15 deg)) }",
         "holes = cut(hole_plan)"],
    ])
    out = [{"main.part": part(l)} for l in s]
    halves = part(["param half: count = 0 in 0..1"] + s[-1] + ["seam = split(by: xy(4), half: half)"])
    for x in (0, 10000):
        out.append({"half.part": halves, "main.asm": assembly(
            [("low", '"half.part", half: 0', (x, 0, 0)), ("high", '"half.part", half: 1', (x, 0, 0))])})
    return out


SPLINE_STEPS = 8  # points on each of the curve's eight segments


def spline_outline():
    """acid-2's curve. The language takes only points for a spline, and its own curve through the
    test's eight is another one (0.14 % less area), so it gets points along the exact curve."""
    pts = [values.SPLINE.at(i, j / SPLINE_STEPS) for i in range(8) for j in range(SPLINE_STEPS)]
    return "spline([%s])" % ", ".join("[%.9f, %.9f]" % tuple(p) for p in pts)


def acid2_lines():
    return [
        ["sketch plan on xy { outline = %s }" % spline_outline(), "body = extrude(plan, 25)"],
        ["top_round = fillet(edges(body.top), 3)"],
        ["sketch post_plan on body.top { posts = repeat(circle(d: 6), at: [[30, 12], [-30, 12], [30, -12], [-30, -12]]) }",
         "posts = extrude(post_plan, 10)"],
        ["lean = draft(body.sides, angle: -3 deg, from: xy(0))"],
        ["hollow = shell(open: body.bottom, wall: 1.5)"],
        ["sketch bore_plan on xy { bores = repeat(circle(d: 4), at: [[30, 12], [-30, 12], [30, -12], [-30, -12]]) }",
         "bores = cut(bore_plan)"],
    ]


def acid2():
    s = grow(acid2_lines())
    out = [{"main.part": part(l)} for l in s]
    both = ['one = import("bracelet.part")', "two = mirror(one, across: yz(80))"]
    bar = ["sketch bar_plan on xy { bar = rect(50, 10, center: [80, 0]) }", "bar = extrude(bar_plan, 5)"]
    for l in (both, both + bar):
        out.append({"bracelet.part": part(s[-1]), "main.part": part(l)})
    return out


def acid3():
    return single([
        ["sketch plan on xy { outline = rect(80, 60, center: [40, 30]) }", "block = extrude(plan, 30)"],
        ["sketch pad_plan on block.top { pads = repeat(rect(3, 3), at: grid(center: [40, 30], count: [3, 2], step: [20, 20])) }",
         "pads = extrude(pad_plan, 2)"],
        ["screw_hole = hole(block.top, at: [40, 30], d: 4.917, depth: 20)",
         "turns = thread(screw_hole.wall, pitch: 1, length: 15, from: block.top)"],
        ["sketch ring_plan on xy(32) { holes = repeat(circle(d: 2.5), at: ring(center: [40, 30], d: 24, count: 8)) }",
         "ring_holes = cut(ring_plan, depth: 12)"],
        ["sketch notch_plan on block.top { notch = circle(d: 3, center: [1.50001, 0]) }", "notch = cut(notch_plan, depth: 4)"],
        ["hollow = shell(wall: 1.2)"],
        ["rim = fillet(%s, 0.5, run_on: false)" % near((40, 0, 30), (1.50001, 1.5, 30), (0, 30, 30), (80, 30, 30), (40, 60, 30), (0.000005, 0, 30))],
    ])


def acid4():
    cube = grow([
        ["sketch plan on xy(-20) { outline = rect(40, 40) }", "cube = extrude(plan, 40)"],
        ["sketch on_x on yz { c = circle(d: 18) }", "bore_x = cut(on_x)", "sketch on_y on xz { c = circle(d: 18) }",
         "bore_y = cut(on_y)", "sketch on_z on xy { c = circle(d: 18) }", "bore_z = cut(on_z)"],
        ["sketch pair_x on yz { c = repeat(circle(d: 8), at: [[10, 0], [-10, 0]]) }", "holes_x = cut(pair_x)",
         "sketch pair_y on xz { c = repeat(circle(d: 8), at: [[10, 0.00001], [-10, 0.00001]]) }", "holes_y = cut(pair_y)"],
    ])
    rods = ["sketch rod_a_plan on xy(-30) { c = circle(d: 10, center: [26, 0]) }", "rod_a = extrude(rod_a_plan, 60)",
            "sketch rod_b_plan on xy(-30) { c = circle(d: 10, center: [35.99999, 0]) }", "rod_b = extrude(rod_b_plan, 60)"]
    ball = ["frame ball_at = place(origin: [26, 0, 34.99999], z: [0, -1, 0], x: [1, 0, 0])",
            "sketch ball_plan on ball_at { half = path([0, -5], arc([0, 5], center: [0, 0], way: ccw)) }",
            "ball = revolve(ball_plan, axis: y)"]
    e = [(0, a, b) for a in (20, -20) for b in (20, -20)]
    e += [(a, 0, b) for _, a, b in e[:4]] + [(a, b, 0) for _, a, b in e[:4]]
    out = [{"main.part": part(l)} for l in cube]
    two = [("cube", '"cube.part"', (0, 0, 0)), ("rods", '"rods.part"', (0, 0, 0))]
    for c, r in ((cube[2], rods), (cube[2], rods + ball), (cube[2] + ["rounds = fillet(%s, 2)" % near(*e)], rods + ball)):
        out.append({"cube.part": part(c), "rods.part": part(r), "main.asm": assembly(two)})
    return out


def acid5():
    return single([
        ["sketch plan on xy(1000) { outline = rect(30, 20, center: [1015, 1010]) }", "block = extrude(plan, 10)"],
        ["corners = fillet(%s, 1.3)" % near(*[(x, y, 1005) for x in (1000, 1030) for y in (1000, 1020)])],
        ["rim = fillet(edges(block.top), 1.29)"],
        ["tiny_bevel = chamfer(%s, 0.00002, run_on: false)" % near((1015, 1000, 1000))],
        ["tiny_round = fillet(%s, 0.000025, run_on: false)" % near((1000, 1010, 1000))],
        ["hollow = shell(open: block.bottom, wall: 0.4)"],
    ])


def acid6():
    ball = ["sketch ball_plan on xz { half = path([0, -500], arc([0, 500], center: [0, 0], way: ccw)) }",
            "ball = revolve(ball_plan, axis: y)", "flat = cut(above: xy(499.99975))"]
    pin = ["sketch pin_plan on xy(499.99975) { c = circle(d: 0.12) }", "pin = extrude(pin_plan, 0.12)"]
    ring = ["sketch ring_plan on xz { c = circle(d: 1, center: [500, 0]) }", "ring = revolve(ring_plan, axis: y)",
            "half_cut = cut(below: xy(0))"]
    hollow = ["hollow = shell(wall: 0.06)"]
    needle = ["sketch needle_plan on xy(-1600) { c = circle(d: 1) }", "needle = extrude(needle_plan, 1000)",
              "lean = draft(needle.sides, angle: 0.02 deg, from: xy(-1600))"]
    rod = ['needle = import("needle.part")', "sketch rod_plan on xy(-600) { c = circle(d: 0.8) }", "rod = extrude(rod_plan, 200)"]
    B, R, N = ("ball", '"ball.part"', (0, 0, 0)), ("ring", '"ring.part"', (0, 0, 600)), ("needle", '"needle.part"', (0, 0, 0))
    return [{"main.part": part(ball)}, {"main.part": part(ball + pin)},
            {"ball.part": part(ball + pin), "ring.part": part(ring), "main.asm": assembly([B, R])},
            {"ball.part": part(ball + pin), "ring.part": part(ring + hollow), "main.asm": assembly([B, R])},
            {"ball.part": part(ball + pin), "ring.part": part(ring + hollow), "needle.part": part(needle), "main.asm": assembly([B, R, N])},
            {"ball.part": part(ball + pin + rod), "ring.part": part(ring + hollow), "needle.part": part(needle), "main.asm": assembly([B, R])}]


def acid7():
    return single([
        ["sketch cone_plan on xz { half = polygon([[0, 0], [100, 0], [40, 200], [0, 200]]) }", "cone = revolve(cone_plan, axis: y)"],
        ["sketch hole_plan on cone.top { holes = repeat(circle(d: 10), at: ring(center: [0, 0], d: 64, count: 6)) }",
         "holes = cut(hole_plan, depth: 50)"],
        ["lean = draft(cone.side(half.edge[1]), angle: 18 deg, from: xy(0))"],
        ["rim = fillet(edges(cone.top), 0.5)"],
        ["frame under = place(origin: [0, 0, 0], z: [0, 0, -1], x: [1, 0, 0])", "sketch pocket_plan on under { c = circle(d: 120) }",
         "pocket = cut(pocket_plan, depth: 80)"],
        ["hollow = shell(open: cone.bottom, wall: 2)"],
    ])


def acid8():
    a = [math.radians(15 * k) for k in range(7)]
    s = grow([
        ["sketch plan on xy { c = circle(d: 100) }", "drum = extrude(plan, 120)"],
        ["frame side = place(origin: [50, 0, 20], z: [1, 0, 0], x: [0, 1, 0])", "sketch hole_plan on side { c = circle(d: 6) }",
         "side_hole = cut(hole_plan, depth: 20)", "ring = spin(side_hole, count: 24, about: z)"],
        ["rings = repeat(side_hole + ring, count: 5, by: [0, 0, 20])"],
        ["sketch boss_plan on drum.top { c = repeat(circle(d: 4), at: [%s]) }" % ", ".join(
            "[%.15g, %.15g]" % (30 * math.cos(t), 30 * math.sin(t)) for t in a), "bosses = extrude(boss_plan, 3)"],
        ["hollow = shell(wall: 2)"],
    ])
    out = [{"main.part": part(l)} for l in s]
    half = part(["param half: count = 0 in 0..1"] + s[-1] + ["seam = split(by: xy(61), half: half)"])
    use = [("low", '"half.part", half: 0', (0, 0, 0)), ("high", '"half.part", half: 1', (0, 0, 0))]
    for u in (use, use + [("copy", '"half.part", half: 1, mirror: xy', (0, 0, 280))]):
        out.append({"half.part": half, "main.asm": assembly(u)})
    return out


def acid9():
    s = grow([
        ["sketch low on xy { c = rect(40, 40) }", "sketch high on xy(100) { c = turn(rect(40, 40), 45 deg) }", "tower = loft([low, high])"],
        ["sketch bore_plan on xy { c = circle(d: 36.94) }", "bore = cut(bore_plan)"],
        ["sketch ball_plan on xz { half = path([0, -5], arc([0, 105], center: [0, 50], way: ccw)) }",
         "ball = cut(ball_plan, axis: y, outside: true)"],
        ["rounds = fillet(edges(tower.sides, ball), 1)"],
        ["hollow = shell(open: tower.top, wall: 1)"],
    ])
    half = part(["param half: count = 0 in 0..1"] + s[-1]
                + ["frame seam_at = place(origin: [0, 0, 0], z: [1, -1, 0], x: [0, 0, 1])", "seam = split(by: seam_at, half: half)"])
    return [{"main.part": part(l)} for l in s] + [{"half.part": half, "main.asm": assembly(
        [("a", '"half.part", half: 0', (0, 0, 0)), ("b", '"half.part", half: 1', (0, 0, 0))])}]


def acid10():
    s = grow([
        ["sketch plan on xy { outline = rect(50, 50, center: [25, 25]) }", "block = extrude(plan, 50)"],
        ["frame log_at = place(origin: [0, 25, 59.99998], z: [1, 0, 0], x: [0, 1, 0])", "sketch log_plan on log_at { c = circle(d: 20) }",
         "log = extrude(log_plan, 50)"],
        ["frame ball_at = place(origin: [64.99998, 25, 25], z: [0, -1, 0], x: [1, 0, 0])",
         "sketch ball_plan on ball_at { half = path([0, -15], arc([0, 15], center: [0, 0], way: ccw)) }", "ball = revolve(ball_plan, axis: y)"],
        ["sketch groove_plan on xy(51) { c = rect(10, 1.00002, center: [25, -0.49999]) }", "groove = cut(groove_plan, depth: 52)"],
        ["corners = fillet(%s, 5)" % near(*[(x, y, 25) for x in (0, 50) for y in (0, 50)])],
    ])
    return [{"main.part": part(l)} for l in s] + [{"body.part": part(s[-1]), "main.asm": assembly([("body", '"body.part"', (1000000, 1000000, 0))])}]


def acid11():
    base = part(["sketch plan on xy { c = rect(160, 100) }", "plate = extrude(plan, 10)",
                 "sketch pin_plan on plate.top { c = repeat(circle(d: 6), at: [[-40, 0], [13.5, 0]]) }", "pins = extrude(pin_plan, 2)",
                 "frame ring_axis = place(origin: [-40, 0, 30], z: [0, 0, 1], x: [1, 0, 0])",
                 "frame cam_axis = place(origin: [13.5, 0, 30], z: [0, 0, 1], x: [1, 0, 0])"])
    ring = acid1()[2]["main.part"]
    big = acid2()[2]["main.part"]
    cam = part(['big = import("big.part", scale: 0.25)', "sketch axle_plan on xy { c = circle(d: 2) }", "axle = cut(axle_plan)"])
    b, r = '  use plate = part("plate.part")', '  use ring = part("ring.part")'
    jr = "  joint ring_turn = revolute(plate.ring_axis, ring.base, same_way: true, limit: 0..360 deg)"
    c = '  use cam = part("cam.part")'

    def asm(*l):
        return "\n".join(["partdown 2", 'assembly "Orrery" {'] + list(l) + ["}", ""])
    f3 = {"plate.part": base, "ring.part": ring, "big.part": big, "cam.part": cam}
    geared = asm(b, r, c, jr, "  joint cam_turn = revolute(plate.cam_axis, cam.base, same_way: true, follows: ring_turn, ratio: -3)")
    return [{"main.part": base}, {"plate.part": base, "ring.part": ring, "main.asm": asm(b, r, jr)},
            dict(f3, **{"main.asm": asm(b, r, c, jr, "  joint cam_turn = revolute(plate.cam_axis, cam.base, same_way: true, limit: -1080..1080 deg)")}),
            dict(f3, **{"main.asm": geared})] + [dict(f3, **{"main.asm": geared})] * 2


TESTS = {"acid-%d" % i: f for i, f in enumerate(
    (acid1, acid2, acid3, acid4, acid5, acid6, acid7, acid8, acid9, acid10, acid11), 1)}


# ------------------------------------------------------------------ running it
class Failed(Exception):
    pass


FIGURE = re.compile(r'The check "volume \*.*?It is (-?[0-9.]+(?:e[+-]?\d+)?)')


def command(cad, args, limit=LIMIT):
    try:
        p = subprocess.run([cad] + args, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        raise TimeoutError
    return (p.stdout + p.stderr).splitlines()


def write(folder, files):
    os.makedirs(folder, exist_ok=True)
    for n, t in files.items():
        with open(os.path.join(folder, n + ".txt"), "w", encoding="utf-8") as f:
            f.write(t)


def solids(step):
    """The solids of a STEP file, read by Open CASCADE in mm."""
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    r = STEPControl_Reader()
    r.ReadFile(step)
    r.TransferRoots()
    e, out = TopExp_Explorer(r.OneShape(), TopAbs_SOLID), []
    while e.More():
        s = e.Current()
        out.append(TopoDS.Solid_s(s) if hasattr(TopoDS, "Solid_s") else TopoDS.Solid(s))
        e.Next()
    return out


def volume(s):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(s, g, 1e-9)
    return g.Mass()


def picture(test, version, sols):
    """Mesh the finished output and draw it for the site."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer
    from OCP.TopoDS import TopoDS_Compound
    whole, make = TopoDS_Compound(), BRep_Builder()
    make.MakeCompound(whole)
    for s in sols:
        make.Add(whole, s)
    BRepMesh_IncrementalMesh(whole, 0.05, False, 0.1, True)
    os.makedirs(render.MESHES, exist_ok=True)
    stl = os.path.join(render.MESHES, "%s-%s.stl" % (test, render.slug(version)))
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    writer.Write(whole, stl)
    render.render_completion(test, version, [stl])


def inside(sols, p, tol=1e-9):
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    seen = "out"
    for s in sols:
        st = BRepClass3d_SolidClassifier(s, gp_Pnt(*p), tol).State()
        if st == TopAbs_IN:
            return "in"
        if st == TopAbs_ON:
            seen = "on"
    return seen


def build(cad, files, work, extra=()):
    folder = os.path.join(work, "project")
    write(folder, files)
    step = os.path.join(work, "out.step")
    lines = command(cad, [folder, "--minutes", "6", "--step", step,
                          "--check", f"volume * {UP} <= -1000000000000000000000000000000 mm3"] + list(extra))
    vol, bad = None, []
    for l in lines:
        if l.startswith("ERROR "):
            m = FIGURE.search(l)
            if m:
                vol = float(m.group(1)) / UP
            elif 'The check "' not in l and not l.startswith('ERROR ["'):
                bad.append(l[6:])
    if bad:
        raise Failed(" | ".join(bad)[:500])
    if vol is None or not os.path.exists(step):
        raise Failed("no solid came out: " + " | ".join(lines)[-400:])
    faults = [l for l in lines if "Fault found" in l or "a fault is at" in l]
    return vol, step, faults, lines


def check(test, n, vol, sols, faults, prev):
    exp, bad = values.TESTS[test][n], []
    if faults:
        bad.append("not a valid solid, by its own check: " + " | ".join(faults)[:300])
    if "bodies" in exp and len(sols) != exp["bodies"]:
        bad.append("%d bodies, expected %d" % (len(sols), exp["bodies"]))
    v = exp.get("vol")
    if v:
        slack = values.DELTA_SLACK_REL * abs(prev or 0)
        if v[0] == "exact" and abs(vol - v[1]) > values.EXACT_REL * max(1.0, abs(v[1])):
            bad.append("volume %.6f, expected %.6f" % (vol, v[1]))
        elif v[0] == "window" and not v[1] <= vol <= v[2]:
            bad.append("volume %.6f outside [%.6f, %.6f]" % (vol, v[1], v[2]))
        elif v[0] == "delta" and prev is not None and not v[1] - slack <= vol - prev <= v[2] + slack:
            bad.append("volume change %.6f outside [%.6f, %.6f]" % (vol - prev, v[1], v[2]))
    each = [volume(s) for s in sols] if exp.get("solid_vol") else []
    for sv in exp.get("solid_vol", []):
        if not any(abs(e - sv) <= values.EXACT_REL * max(1.0, sv) for e in each):
            bad.append("no solid of volume %.6f (have %s)" % (sv, ", ".join("%.6f" % e for e in each)))
    for key, want in (("inside", "in"), ("outside", "out")):
        for p in exp.get(key, []):
            got = inside(sols, p)
            if got != want:
                bad.append("%r should be %s (is %s)" % (tuple(round(c, 7) for c in p), key, got))
    return bad


def heading(before, after, axis):
    """The angle in degrees a solid turned about the vertical axis between two STEP exports, from
    its vertices, which keep their order; and how far any vertex is from where that angle puts it."""
    def pts(s):
        from OCP.BRep import BRep_Tool
        from OCP.TopAbs import TopAbs_VERTEX
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS
        e, o = TopExp_Explorer(s, TopAbs_VERTEX), []
        while e.More():
            v = e.Current()
            p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(v) if hasattr(TopoDS, "Vertex_s") else TopoDS.Vertex(v))
            o.append((p.X() - axis[0], p.Y() - axis[1], p.Z()))
            e.Next()
        return o
    a, b = pts(before), pts(after)
    k = sum(p[0] * q[1] - p[1] * q[0] for p, q in zip(a, b))
    c = sum(p[0] * q[0] + p[1] * q[1] for p, q in zip(a, b))
    t = math.atan2(k, c)
    off = max(math.hypot(q[0] - p[0] * math.cos(t) + p[1] * math.sin(t), q[1] - p[0] * math.sin(t) - p[1] * math.cos(t))
              for p, q in zip(a, b))
    return math.degrees(t), off, len(a) == len(b)


def overlap(sols):
    """The volume any two solids share. The program's own check passes overlaps under 0.03 mm."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    total = 0.0
    for i, s in enumerate(sols):
        for other in sols[:i]:
            c = BRepAlgoAPI_Common(s, other)
            if not c.IsDone():
                raise Failed("Open CASCADE could not check two parts for an overlap")
            total += abs(volume(c.Shape()))
    return total


def at_angle(cad, files, work, a, collide):
    """The assembly with the ring turned to `a` degrees: its solids, and what the check says.

    `--pose` moves the ring alone, and the cam follows by itself. `no_collisions` ignores that and
    looks at the joints' `at:`, where the cam's must be written out."""
    w = os.path.join(work, "at%d" % a)
    if not collide:
        return solids(build(cad, files, w, ["--pose", "ring_turn=%ddeg" % a])[1]), None
    main = files["main.asm"].replace("limit: 0..360 deg)", "limit: 0..360 deg, at: %d deg)" % a).replace(
        "ratio: -3)", "ratio: -3, at: %d deg)" % (-3 * a))
    _, step, _, lines = build(cad, dict(files, **{"main.asm": main}), w, ["--check", "no_collisions(sweep: [])"])
    said = [l for l in lines if "no_collisions" in l]
    return solids(step), (said or ["no answer"])[0]


def motion(cad, files, work, collide):
    """acid-11 stages 5 and 6: the ring at each angle, and what the cam or the collision check does."""
    want, bad = values.A11[5]["motion"], []
    angles = list(want["steps"])
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda a: at_angle(cad, files, work, a, collide), angles))
    # the first angle is 0; the ring and the cam are the two smaller solids; the ring is the larger of them
    start = sorted(got[0][0], key=volume)[:2]
    for a, (sols, said) in zip(angles, got):
        if collide:
            if not said.startswith("CHECK ") or "passes" not in said:
                bad.append("ring at %d deg: %s" % (a, said[:200]))
            shared = overlap(sols)
            if shared > 1e-6:
                bad.append("ring at %d deg: parts overlap by %.6f mm3" % (a, shared))
        cam, ring = sorted(sols, key=volume)[:2]
        for what, s0, s, axis, turn in (("ring", start[1], ring, (-40, 0), a), ("cam", start[0], cam, (13.5, 0), -3 * a)):
            angle, off, same = heading(s0, s, axis)
            d = (angle - turn + 180) % 360 - 180
            if not same or off > 1e-6 or abs(d) > want["tol_deg"]:
                bad.append("ring at %d deg: the %s is off by %.3g deg and %.3g mm" % (a, what, d, off))
    return bad


def run(cad, test, emit, keep, version):
    prev, stages, passed = None, TESTS[test](), 0
    for n, files in enumerate(stages, 1):
        t0 = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            work = os.path.join(keep, f"{test}-{n}") if keep else tmp
            try:
                if test == "acid-11" and n >= 5:
                    bad, m = motion(cad, files, work, n == 6), {}
                    s = time.time() - t0
                else:
                    vol, step, faults, _ = build(cad, files, work)
                    s = time.time() - t0
                    sols = solids(step)
                    bad = check(test, n, vol, sols, faults, prev)
                    m = {"measured": {"bodies": len(sols), "volume_mm3": vol, "valid": not faults}}
                    prev = vol
                emit(test, n, "fail" if bad else "pass", s, "; ".join(bad), m)
                passed += not bad
                if passed == len(stages):
                    # acid-11's last stages turn the assembly, so its picture is of the design as it opens
                    picture(test, version, solids(build(cad, files, work)[1]))
            except TimeoutError:
                emit(test, n, "hang", LIMIT, "no result within %d s" % LIMIT, {})
                return
            except Failed as e:
                emit(test, n, "error", time.time() - t0, str(e), {})
                return


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cad")
    ap.add_argument("tests", nargs="*")
    ap.add_argument("--kernel", required=True, help="the kernel's name in the header of its STEP files")
    ap.add_argument("--out")
    ap.add_argument("--keep", help="keep the design files and STEP exports here")
    o = ap.parse_args()
    version = "Claude 3D Builds " + o.kernel
    out = o.out or os.path.join(ROOT, "results", f"3dbuilds-{o.kernel}.jsonl")
    done = {}
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            for r in map(json.loads, f):
                done.setdefault(r["test"], []).append(r)
    todo = o.tests or list(TESTS)

    def emit(test, n, outcome, seconds, detail, more):
        done[test].append(dict({"stage": n, "outcome": outcome, "seconds": round(seconds, 3), "detail": detail,
                                "pipeline": "3dbuilds", "version": version, "test": test}, **more))
        print(f"  {test} stage {n}: {outcome} {seconds:.1f}s {detail[:400]}", flush=True)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            for t in TESTS:
                f.writelines(json.dumps(r) + "\n" for r in done.get(t, []))
    for t in todo:
        done[t] = []
        run(o.cad, t, emit, o.keep and os.path.abspath(o.keep), version)


if __name__ == "__main__":
    main()
