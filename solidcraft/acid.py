"""Run the acid tests on a solidcraft-cli build, stage by stage, and check each stage against expected/values.py.

usage: python solidcraft/acid.py <path to solidcraft-cli> [acid-1 ...] [--limit 300] [--out results/x.jsonl]
                                [--version "SolidCraft 0.50.0 nightly 2026-11-26"] [--render-only]
                                [--pipeline solidcraft-scx]

Each stage is checked by running the script up to and including that stage, then:
  inspect.measure       bodies, closed flags and volumes;
  tiny probe cubes      0.0002 mm: a probe counts as inside when at least half its volume overlaps the
                        result (inspect.clearance, with its minimum overlap set to 1e-18 mm^3). For a point
                        0.000005 mm from a surface, the overlap is 47.5% or 52.5%, so the answer is exact.
Older releases (0.30.1) refuse a box as small as 0.0002 mm ("cannot attach a plane to a wire that is not
on one plane"): the probe is then the smallest of 0.002 and 0.02 mm that the release builds, recorded as
probe_mm with each result. The half-overlap test stays exact in principle at any size (on a flat face the
overlap is 0.5 + d/h for a point d inside); it leans more on the kernel's volume for points very near a face.
SolidCraft also refuses the cube far from the origin (0.53.0 to 0.55.0 refuse a 0.0002 or 0.002 mm box centred
1e6 mm out: "profile has no area"). A stage whose run stops at one of its own probe cubes that way is run again
with the next size up, 0.002 then 0.02 mm, and records the size it used as probe_mm.
A stage that does not finish within --limit seconds (on top of the earlier stages' time) is a hang.

When a test passes every stage, its finished output is exported (file.export, STL) to meshes/ (gitignored) and
rendered by tools/render.py as docs/img/<test>-<version>.png, which the site shows beside the test's sketch.
--render-only makes only those renders, for the tests the results file (--out) records as passing every stage
for this version, and writes no results. --version sets the version label (a nightly's, say).
--pipeline names the program the results belong to, for a SolidCraft build that has its own row on the
scoreboard, such as Solidcraft SCX (SolidCraft on the scx kernel, from github.com/brett19/solidcraft).

SolidCraft's draft angle is signed (positive tilts the face inward) and relative to the face's own taper
on a cone, so the absolute angles in TESTS.md are converted here; the geometry asked for is the same.
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "expected"))
import values  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))
import render  # noqa: E402  (numpy is needed only to draw, and only once a test passes every stage)

PROBE = 0.0002
SKIP_PROBES = {}
PIPELINE = "solidcraft"


def C(command, **params):
    return {"command": command, "params": params}


def cyl(r, h, base, axis=None, op="cut", targets=("Part",), name=None, body_name=None):
    p = dict(radius=r, height=h, base=list(base), operation=op)
    if axis is not None:
        p["axis"] = axis
    if op != "new":
        p["targets"] = list(targets)
    if name:
        p["name"] = name
    if body_name:
        p["body_name"] = body_name
    return C("solid.cylinder", **p)


def box(l, w, h, corner=None, center=None, op="new", targets=("Part",), body_name=None):
    p = dict(length=l, width=w, height=h, operation=op)
    if corner is not None:
        p["corner"] = list(corner)
    if center is not None:
        p["center"] = list(center)
    if op != "new":
        p["targets"] = list(targets)
    if body_name:
        p["body_name"] = body_name
    return C("solid.box", **p)


def polar(r, deg, z):
    return [r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)), z]


# ------------------------------------------------------------------ the tests: one list of commands per stage
def acid1():
    bx = math.sqrt(30 ** 2 - 0.95001 ** 2)
    return [
        [C("solid.torus", major=30, minor=8, operation="new", body_name="Part"),
         box(200, 200, 100, corner=[-100, -100, -100], op="cut")],
        [cyl(0.95, 1.9, [bx, 0.95001, -1.9], op="join")],
        [cyl(0.7, 4, [0, 38, -1])],
        [C("solid.fillet", edges=[[-38, 0, 0], [0, 37.3, 0], [-22, 0, 0]], radius=0.8, body="Part")],
        [C("solid.shell", faces=[[bx, 0.95001, -1.9]], thickness=0.6, direction="inside", body="Part")],
        [cyl(0.5, 40, polar(30, 15 + 30 * k, -20)) for k in range(12)],
        [C("solid.split_body", body="Part", plane={"origin": [0, 0, 4], "normal": [0, 0, 1]})],
        [C("solid.move", bodies=["Part", "Part (1)"], translate=[10000, 0, 0])],
    ]


def acid2():
    return [
        [C("sketch.create", plane="XY", name="Outline"),
         C("sketch.spline.fit_point", points=[list(p) for p in values.SPLINE_PTS], periodic=True),
         C("sketch.finish"),
         C("solid.extrude", sketch="Outline", distance=25, operation="new", body_name="Part")],
        [C("solid.fillet", edges=[[60, 0, 25]], radius=3, body="Part")],
        [cyl(3, 10, [x, y, 25], op="join") for x in (-30, 30) for y in (-12, 12)],
        [C("solid.draft", faces=[[60, 0, 10]], angle=-3, neutral="XY", body="Part")],
        [C("solid.shell", faces=[[0, 0, 0]], thickness=1.5, direction="inside", body="Part")],
        [cyl(2, 50, [x, y, -5]) for x in (-30, 30) for y in (-12, 12)],
        [C("solid.mirror", bodies=["Part"], plane={"origin": [80, 0, 0], "normal": [1, 0, 0]})],
        # "@mirrored" is the copy stage 7's mirror made, named as the mirror's own result names it (SolidCraft
        # calls it "Part (2)"), not a name assumed here
        [box(50, 10, 5, corner=[55, -5, 0], body_name="Bar"),
         C("solid.combine", target="Part", tools=["@mirrored", "Bar"], operation="join")],
    ]


def acid3():
    top = [[40, 0, 30], [80, 30, 30], [40, 60, 30], [0, 30, 30], [1.50001, 1.5, 30], [0.000005, 0, 30]]
    return [
        [box(80, 60, 30, corner=[0, 0, 0], body_name="Part")],
        [box(3, 3, 2, center=[20 + 20 * i, 20 + 20 * j, 31], op="join") for i in range(3) for j in range(2)],
        [cyl(4.917 / 2, 20, [40, 30, 10]),
         C("solid.thread", face=[40 + 4.917 / 2, 30, 25], designation="M6x1", modeled=True, length=15)],
        [cyl(1.25, 12, [40 + 12 * math.cos(math.radians(45 * k)), 30 + 12 * math.sin(math.radians(45 * k)), 20])
         for k in range(8)],
        [cyl(1.5, 6, [1.50001, 0, 26])],
        [C("solid.shell", faces=[], thickness=1.2, direction="inside", body="Part")],
        [C("solid.fillet", edges=top, radius=0.5, body="Part")],
    ]


def acid4():
    mids = [[x, y, 0] for x in (-20, 20) for y in (-20, 20)] + [[x, 0, z] for x in (-20, 20) for z in (-20, 20)] \
        + [[0, y, z] for y in (-20, 20) for z in (-20, 20)]
    return [
        [box(40, 40, 40, center=[0, 0, 0], body_name="Part")],
        [cyl(9, 42, [-21, 0, 0], "X"), cyl(9, 42, [0, -21, 0], "Y"), cyl(9, 42, [0, 0, -21], "Z")],
        [cyl(4, 42, [-21, y, 0], "X") for y in (-10, 10)] + [cyl(4, 42, [x, -21, 1e-5], "Y") for x in (-10, 10)],
        [cyl(5, 60, [26, 0, -30], op="new", body_name="Cyl"), cyl(5, 60, [35.99999, 0, -30], op="join", targets=["Cyl"])],
        [C("solid.sphere", radius=5, center=[26, 0, 34.99999], operation="join", targets=["Cyl"])],
        [C("solid.fillet", edges=mids, radius=2, body="Part", tangent_chain=False)],
    ]


def acid5():
    return [
        [box(30, 20, 10, corner=[1000, 1000, 1000], body_name="Part")],
        [C("solid.fillet", edges=[[x, y, 1005] for x in (1000, 1030) for y in (1000, 1020)], radius=1.3, body="Part")],
        [C("solid.fillet", edges=[[1015, 1000, 1010]], radius=1.29, body="Part")],
        [C("solid.chamfer", edges=[[1015, 1000, 1000]], distance=0.00002, tangent_chain=False, body="Part")],
        [C("solid.fillet", edges=[[1000, 1010, 1000]], radius=0.000025, tangent_chain=False, body="Part")],
        [C("solid.shell", faces=[[1015, 1010, 1000]], thickness=0.4, direction="inside", body="Part")],
    ]


def acid6():
    z0 = 499.99975
    return [
        [C("solid.sphere", radius=500, operation="new", body_name="Part"),
         box(2000, 2000, 1000, corner=[-1000, -1000, z0], op="cut")],
        [cyl(0.06, 0.12, [0, 0, z0], op="join")],
        [C("solid.torus", major=500, minor=0.5, operation="new", body_name="Ring"),
         box(2000, 2000, 10, corner=[-1000, -1000, -10], op="cut", targets=["Ring"]),
         C("solid.move", bodies=["Ring"], translate=[0, 0, 600])],
        [C("solid.shell", faces=[], thickness=0.06, direction="inside", body="Ring")],
        [cyl(0.5, 1000, [0, 0, -1600], op="new", body_name="Needle"),
         C("solid.draft", faces=[[0.5, 0, -1100]], angle=0.02, neutral={"origin": [0, 0, -1600], "normal": [0, 0, 1]},
           body="Needle")],
        [cyl(0.4, 200, [0, 0, -600], op="new", body_name="Rod"),
         C("solid.combine", target="Part", tools=["Rod", "Needle"], operation="join")],
    ]


def acid7():
    taper = math.degrees(math.atan(60 / 200))  # the cone's own taper, 16.6992 degrees
    r_top = 100 - 200 * math.tan(math.radians(18))
    rim = [polar(r_top, 30 + 60 * k, 200) for k in range(6)] + [polar(27, 60 * k, 200) for k in range(6)]
    return [
        [C("solid.cone", radius=100, top_radius=40, height=200, operation="new", body_name="Part")],
        [cyl(5, 51, polar(32, 60 * k, 150)) for k in range(6)],
        [C("solid.draft", faces=[[70, 0, 100]], angle=18 - taper, neutral="XY", body="Part")],
        [C("solid.fillet", edges=rim, radius=0.5, body="Part")],
        [cyl(60, 81, [0, 0, -1])],
        [C("solid.shell", faces=[[80, 0, 0]], thickness=2, direction="inside", body="Part")],
    ]


def acid8():
    return [
        [cyl(50, 120, [0, 0, 0], op="new", body_name="Part")],
        [cyl(3, 20, [50, 0, 20], [-1, 0, 0], name="Hole1"),
         C("solid.pattern.circular", features=["Hole1"], axis="Z", count=24, name="Ring1")],
        # A pattern of a pattern copies the inner pattern's copies, not its source, in SolidCraft as
        # in Fusion (a rectangular pattern of Ring1 alone leaves each new ring without its first
        # hole: 92 holes, not 96), so the ring is the hole and its pattern together.
        [C("solid.pattern.rectangular", features=["Hole1", "Ring1"], dir1=[0, 0, 1], count1=5, spacing1=20)],
        [cyl(2, 3, polar(30, 15 * k, 120), op="join") for k in range(7)],
        [C("solid.shell", faces=[], thickness=2, direction="inside", body="Part")],
        [C("solid.split_body", body="Part", plane={"origin": [0, 0, 61], "normal": [0, 0, 1]})],
        [C("solid.mirror", bodies=["@upper"], plane={"origin": [0, 0, 140], "normal": [0, 0, 1]})],
    ]


def _tower_edge_points():
    """Points on the edges where the sphere (r 55 at (0, 0, 50)) meets the four twisted faces: on each
    face, near both ends of its bottom and top edges, found by bisection along the ruling."""
    def P(i, u, t):
        a0, a1 = values.tower_section(0)[i], values.tower_section(0)[(i + 1) % 4]
        b0, b1 = values.tower_section(100)[i], values.tower_section(100)[(i + 1) % 4]
        A = [a0[k] + u * (a1[k] - a0[k]) for k in range(2)]
        B = [b0[k] + u * (b1[k] - b0[k]) for k in range(2)]
        return [A[0] + t * (B[0] - A[0]), A[1] + t * (B[1] - A[1]), 100 * t]

    def d(p):
        return math.sqrt(p[0] ** 2 + p[1] ** 2 + (p[2] - 50) ** 2) - 55

    pts = []
    for i in range(4):
        for u in (0.02, 0.98):
            for lo, hi in ((0.0, 0.5), (1.0, 0.5)):
                if d(P(i, u, lo)) <= 0:
                    continue  # the sphere does not reach this end
                for _ in range(80):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if d(P(i, u, mid)) > 0 else (lo, mid)
                pts.append([round(c, 9) for c in P(i, u, (lo + hi) / 2)])
    return pts


def acid9():
    sq = lambda z: [[round(x, 12), round(y, 12)] for x, y in values.tower_section(z)]
    return [
        [C("sketch.create", plane="XY", name="S0"), C("sketch.line", points=sq(0), closed=True), C("sketch.finish"),
         C("sketch.create", plane={"origin": [0, 0, 100], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}, name="S1"),
         C("sketch.line", points=sq(100), closed=True), C("sketch.finish"),
         C("solid.loft", sections=[{"sketch": "S0"}, {"sketch": "S1"}], operation="new", body_name="Part")],
        [cyl(36.94 / 2, 102, [0, 0, -1])],
        [C("solid.sphere", radius=55, center=[0, 0, 50], operation="intersect", targets=["Part"])],
        [C("solid.fillet", edges=_tower_edge_points(), radius=1, body="Part")],
        [C("solid.shell", faces=[[0, 22, 100]], thickness=1, direction="inside", body="Part")],
        [C("solid.split_body", body="Part", plane={"origin": [0, 0, 0], "normal": [1, -1, 0]})],
    ]


def acid10():
    return [
        [box(50, 50, 50, corner=[0, 0, 0], body_name="Part")],
        [cyl(10, 50, [0, 25, 59.99998], "X", op="join")],
        [C("solid.sphere", radius=15, center=[64.99998, 25, 25], operation="join", targets=["Part"])],
        [box(10, 1.00002, 52, corner=[20, -1, -1], op="cut")],
        [C("solid.fillet", edges=[[x, y, 25] for x in (0, 50) for y in (0, 50)], radius=5, tangent_chain=False,
           body="Part")],
        [C("solid.move", bodies=["Part"], translate=[1000000, 1000000, 0])],
    ]


def renamed(stages, name):
    """Earlier stages' commands with the body called Part renamed, for reuse as an assembly part."""
    def fix(v):
        if v == "Part":
            return name
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v
    return [fix(c) for st in stages for c in st]


def acid11():
    part = lambda n: [C("component.create", name=n, parent="root", activate=False),
                      C("component.move_bodies", bodies=[n], component=n)]
    revolute = lambda name, b, x: C("joint.create", type="revolute", name=name, flip=True,
                                    a={"occurrence": "Base", "point": [x, 0, 30], "z": [0, 0, 1]},
                                    b={"occurrence": b, "point": [x, 0, 30], "z": [0, 0, 1]}, quiet=True)
    steps = [10 * k for k in range(36)]
    return [
        [box(160, 100, 10, corner=[-80, -50, 0], body_name="Base"),
         cyl(3, 2, [-40, 0, 10], op="join", targets=["Base"]), cyl(3, 2, [13.5, 0, 10], op="join", targets=["Base"])]
        + part("Base") + [C("occurrence.ground", occurrence="Base:1", grounded=True)],
        renamed(acid1()[:3], "Ring") + [C("solid.move", bodies=["Ring"], translate=[-40, 0, 30])] + part("Ring")
        + [revolute("J1", "Ring", -40)],
        renamed(acid2()[:3], "Cam") + [C("solid.scale", bodies=["Cam"], factor=0.25, origin=[0, 0, 0]),
                                       cyl(1, 50, [0, 0, -10], targets=["Cam"]),
                                       C("solid.move", bodies=["Cam"], translate=[13.5, 0, 30])] + part("Cam")
        + [revolute("J2", "Cam", 13.5)],
        [C("joint.gear", a="J1", b="J2", ra=3, rb=1)],
        sum(([C("joint.drive", joint="J1", value=a, quiet=True), C("joint.list")] for a in steps), []),
        sum(([C("joint.drive", joint="J1", value=a, quiet=True), C("inspect.interference")] for a in steps), []),
    ]


BUILDERS = {"acid-1": acid1, "acid-2": acid2, "acid-3": acid3, "acid-4": acid4, "acid-5": acid5,
            "acid-6": acid6, "acid-7": acid7, "acid-8": acid8, "acid-9": acid9, "acid-10": acid10,
            "acid-11": acid11}


def joint_value(listing, name):
    for j in listing.get("joints", listing if isinstance(listing, list) else []):
        if j.get("name") == name:
            vals = j.get("values") or []
            return vals[0].get("value") if vals and isinstance(vals[0], dict) else (vals[0] if vals else j.get("value"))
    return None


def check_assembly(exp, res, stage_from):
    """acid-11's motion and interference stages, from the replies of the stage's own commands."""
    bad = []
    rs = [r for r in res[stage_from:] if isinstance(r, dict)]
    if "motion" in exp:
        mo = exp["motion"]
        listings = [r for r in rs if "joints" in r]
        if len(listings) != len(mo["steps"]):
            bad.append("%d joint listings, expected %d" % (len(listings), len(mo["steps"])))
        for a, lst in zip(mo["steps"], listings):
            r1, r2 = joint_value(lst, "J1"), joint_value(lst, "J2")
            if r1 is None or r2 is None:
                bad.append("no joint values at %g" % a)
                break
            want = (mo["ratio"] * r1) % 360
            err = min(abs((r2 % 360) - want), 360 - abs((r2 % 360) - want))
            if abs(((r1 - a + 180) % 360) - 180) > mo["tol_deg"] or err > mo["tol_deg"]:
                bad.append("at %g: ring %.9f, cam %.9f, cam should be %.9f" % (a, r1, r2, want))
                break
    if exp.get("interference") == "none":
        reps = [r for r in rs if "interferences" in r]
        if len(reps) != 36:
            bad.append("%d interference checks, expected 36" % len(reps))
        for k, r in enumerate(reps):
            if r.get("count") or r.get("unchecked"):
                bad.append("step %d: %s" % (k, json.dumps(r.get("interferences") or r.get("unchecked"))[:200]))
                break
    return bad


# ------------------------------------------------------------------ running and checking
def run_cli(cli, cmds, timeout, tmp, extra=()):
    path, out = os.path.join(tmp, "s.json"), os.path.join(tmp, "s.out.json")
    if os.path.exists(out):
        os.remove(out)
    json.dump({"commands": cmds}, open(path, "w", encoding="utf-8"))
    t0 = time.time()
    try:
        p = subprocess.run([cli, "run", path, "--param-check", "strict", "--results", "--json-out", out] + list(extra),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "timeout", time.time() - t0
    if p.returncode != 0:
        msg = next((l for l in (p.stderr + p.stdout).splitlines() if l.startswith("error")), p.stderr.strip()[-300:])
        return None, msg.strip()[:400], time.time() - t0
    return json.load(open(out, encoding="utf-8")), None, time.time() - t0


def resolve_upper(cmds_so_far, cli, tmp):
    """acid-8 stage 7 mirrors the upper of the two bodies the split made: find its name."""
    res, err, _ = run_cli(cli, cmds_so_far + [C("inspect.measure")], 600, tmp)
    if err:
        return None
    bodies = res[-1]["bodies"]
    return max(bodies, key=lambda b: b["bbox"]["max"][2])["name"]


def face_count(bodies):
    """The faces of all the bodies inspect.measure lists, or None for a release that does not count them."""
    counts = [b.get("faces") for b in bodies]
    return sum(counts) if counts and all(isinstance(c, int) for c in counts) else None


def check(test, stage, res, n_cmds, prev_volume, cli_stage_ms, probe=None, prev_faces=None):
    probe = probe or PROBE
    exp = values.TESTS[test][stage]
    meas = res[n_cmds]  # the inspect.measure right after the stage
    bodies = [b for b in meas["bodies"] if not b["name"].startswith("probe_")]
    closed = all(b.get("closed") for b in bodies)
    vol = sum(b.get("volume_mm3") or 0 for b in bodies)
    m = {"bodies": len(bodies), "volume_mm3": vol, "valid": bool(closed), "faces": face_count(bodies)}
    bad = []
    if not closed:
        bad.append("not a closed solid")
    if "bodies" in exp and m["bodies"] != exp["bodies"]:
        bad.append("%d bodies, expected %d" % (m["bodies"], exp["bodies"]))
    bad += values.volume_problems(exp, vol, prev_volume, [b.get("volume_mm3") for b in bodies])
    bad += values.face_problems(exp, m["faces"], prev_faces)
    inter = res[-1]
    over = {}
    for i in inter.get("overlaps", []):
        for a, b in ((i["a"], i["b"]), (i["b"], i["a"])):
            if a.startswith("probe_") and not b.startswith("probe_"):
                over[a] = over.get(a, 0) + i.get("volume_mm3", 0)
    skipped = []
    for kind, pts in (("inside", exp.get("inside", [])), ("outside", exp.get("outside", []))):
        for j, p in enumerate(pts):
            key = tuple(round(c, 6) for c in p)
            if key in {tuple(round(c, 6) for c in q) for q in SKIP_PROBES.get(test, ())}:
                skipped.append(key)
                continue
            is_in = over.get("probe_%s_%d" % (kind, j), 0) >= 0.5 * probe ** 3
            if is_in != (kind == "inside"):
                bad.append("%r should be %s" % (key, kind))
    return m, bad, skipped


def probes_for(test, stage, size=None):
    size = size or PROBE
    exp = values.TESTS[test][stage]
    cmds = []
    for kind in ("inside", "outside"):
        for j, p in enumerate(exp.get(kind, [])):
            cmds.append(box(size, size, size, center=list(p), body_name="probe_%s_%d" % (kind, j)))
    names = [c["params"]["body_name"] for c in cmds]
    return cmds + ([C("inspect.clearance", against=names, min_volume=1e-18)] if names else [C("inspect.measure")])


def probe_refused(err, n_model):
    """Whether the run stopped at one of the stage's own probe cubes, after the model's commands and the measure,
    because SolidCraft refused the cube itself."""
    m = re.match(r"error: step (\d+) \(solid\.box\): invalid input: profile has no area", err or "")
    return bool(m) and int(m.group(1)) > n_model + 1


def probe_size(cli, tmp):
    """The smallest probe cube this release builds."""
    global PROBE
    for size in (0.0002, 0.002, 0.02):
        _, err, _ = run_cli(cli, [box(1, 1, 1, corner=[0, 0, 0], body_name="Part"),
                                  box(size, size, size, center=[0.5, 0.5, 0.5], body_name="probe"),
                                  C("inspect.clearance", against=["probe"], min_volume=1e-18)], 120, tmp)
        if not err:
            PROBE = size
            return size
    raise RuntimeError("this release builds no probe cube up to 0.02 mm")


def resolve_created(cmds_so_far, cli, tmp, command):
    """acid-2 stage 8 joins the copy that stage 7's mirror made: the body the last `command` step created, as that
    step's own result (created_bodies) names it."""
    res, err, _ = run_cli(cli, cmds_so_far, 600, tmp)
    if err:
        return None
    for c, r in reversed(list(zip(cmds_so_far, res))):
        if c["command"] == command and isinstance(r, dict) and r.get("created_bodies"):
            return r["created_bodies"][0]
    return None


def with_resolved(stage_cmds, so_far, cli, tmp):
    """The stage's commands with "@upper" and "@mirrored" replaced by the names the CLI gave those bodies."""
    if any(c["params"].get("bodies") == ["@upper"] for c in stage_cmds):
        up = resolve_upper(so_far, cli, tmp)
        stage_cmds = [dict(c, params=dict(c["params"], bodies=[up])) if c["params"].get("bodies") == ["@upper"]
                      else c for c in stage_cmds]
    if any("@mirrored" in (c["params"].get("tools") or []) for c in stage_cmds):
        mir = resolve_created(so_far, cli, tmp, "solid.mirror")
        stage_cmds = [dict(c, params=dict(c["params"], tools=[mir if t == "@mirrored" else t for t in c["params"]["tools"]]))
                      if "@mirrored" in (c["params"].get("tools") or []) else c for c in stage_cmds]
    return stage_cmds


# How finely a finished output is meshed for its picture. "fine" allows a chord of 5e-5 of the body's size: 0.05 mm on
# acid-6's Ø1000 sphere, which leaves its Ø0.12 pin four-sided, and so does "finest" (measured on 0.70.0). acid-6 takes
# the smallest chord the command accepts instead, without shaping the triangles, which spends its points elsewhere.
MESH = {"acid-6": dict(chord=0.001, curved_faces="chord")}


def render_finished(cli, test, version, cmds, limit, tmp):
    """Export the finished output of a test that passed every stage, and render it for the site."""
    mesh = os.path.join(render.MESHES, "%s-%s.stl" % (test, render.slug(version)))
    os.makedirs(render.MESHES, exist_ok=True)
    if os.path.exists(mesh):
        os.remove(mesh)
    # file.export rather than run --out: its reply names any body it could not mesh
    for how in ([MESH[test]] if test in MESH else []) + [dict(quality="fine")]:  # an older release may not take MESH's
        res, err, _ = run_cli(cli, cmds + [C("file.export", path=mesh, **how)], limit * 4 + 600, tmp)
        if not err and os.path.exists(mesh):
            break
        print("%s: no mesh with %s (%s)" % (test, how, err or "no file"), flush=True)
    if err or not os.path.exists(mesh):
        print("%s: the finished output was not exported (%s)" % (test, err or "no file"), flush=True)
        return None
    if res and isinstance(res[-1], dict) and res[-1].get("skipped"):
        print("%s: bodies left out of the mesh: %s" % (test, res[-1]["skipped"]), flush=True)
    return render.render_completion(test, version, [mesh])


def render_only(cli, test, version, out, limit, tmp):
    if not render.full_pass(out, test, version, len(values.TESTS[test])):
        print("%s: %s does not record every stage passing for %s; nothing to render" % (test, out, version))
        return
    so_far = []
    for stage_cmds in BUILDERS[test]():
        so_far = so_far + with_resolved(stage_cmds, so_far, cli, tmp)
    render_finished(cli, test, version, so_far, limit, tmp)


def run_test(cli, test, version, out, limit, tmp):
    stages = BUILDERS[test]()
    so_far, prev_v, prev_f, spent, passed = [], None, None, 0.0, 0
    for n, stage_cmds in enumerate(stages, 1):
        stage_cmds = with_resolved(stage_cmds, so_far, cli, tmp)
        cmds = so_far + stage_cmds
        size = PROBE
        while True:
            res, err, secs = run_cli(cli, cmds + [C("inspect.measure")] + probes_for(test, n, size),
                                     limit + spent * 2 + 60, tmp)
            bigger = [s for s in (0.002, 0.02) if s > size]
            if not (bigger and probe_refused(err, len(cmds))):
                break
            size = bigger[0]
        rec = {"pipeline": PIPELINE, "version": version, "test": test, "stage": n}
        if size != 0.0002:
            rec["probe_mm"] = size
        if err == "timeout":
            rec.update(outcome="hang", seconds=limit, detail="no result within %d s" % limit)
        elif err:
            rec.update(outcome="error", seconds=round(secs, 3), detail=err)
        else:
            stage_ms = sum(r.get("ms", 0) or 0 for r in res[len(so_far):len(cmds)] if isinstance(r, dict))
            m, bad, skipped = check(test, n, res, len(cmds), prev_v, stage_ms, size, prev_f)
            exp = values.TESTS[test][n]
            if "motion" in exp or "interference" in exp:
                bad += check_assembly(exp, res[:len(cmds)], len(so_far))
            rec.update(outcome="pass" if not bad else "fail", seconds=round(stage_ms / 1000, 3), measured=m,
                       detail="; ".join(bad))
            if skipped:
                rec["probes_skipped"] = [list(k) for k in skipped]
            prev_v, prev_f = m["volume_mm3"], m["faces"]
            spent += stage_ms / 1000
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print(test, n, rec["outcome"], rec.get("seconds"), (rec.get("detail") or "")[:160], flush=True)
        passed += rec["outcome"] == "pass"
        if rec["outcome"] in ("error", "hang"):
            break
        so_far = cmds
    if passed == len(stages):
        render_finished(cli, test, version, so_far, limit, tmp)


def main(argv):
    global PIPELINE
    cli, args = argv[0], argv[1:]
    limit, out, label, only = 300, None, None, "--render-only" in args
    if only:
        args.remove("--render-only")
    if "--pipeline" in args:
        i = args.index("--pipeline")
        PIPELINE = args[i + 1]
        del args[i:i + 2]
    if "--version" in args:
        i = args.index("--version")
        label = args[i + 1]
        del args[i:i + 2]
    if "--limit" in args:
        i = args.index("--limit")
        limit = int(args[i + 1])
        del args[i:i + 2]
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i:i + 2]
    ver = subprocess.run([cli, "--version"], capture_output=True, text=True).stdout.strip().split()[-1]
    version = label or "SolidCraft " + ver
    out = os.path.abspath(out or os.path.join(ROOT, "results", "solidcraft-%s.jsonl" % ver))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        if only:
            for t in args or list(BUILDERS):
                render_only(cli, t, version, out, limit, tmp)
            return
        print("probe cube: %g mm" % probe_size(cli, tmp), flush=True)
        for t in args or list(BUILDERS):
            run_test(cli, t, version, out, limit, tmp)
    print("results:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
