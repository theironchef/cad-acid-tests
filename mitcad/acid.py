"""Run the acid tests on MitCad, stage by stage, and check each stage against expected/values.py.

usage: python mitcad/acid.py <path to mitcad-cli> [acid-1 ...] [--limit 300] [--out results/x.jsonl]
                             [--version "MitCad 0.78.0"] [--render-only]

How MitCad is driven. `mitcad-cli run <script.json>` replays a script of native commands headlessly, but its
output is the finished report only: a script cannot ask a query (its expectations pass or fail, and stop the
script). The checks need queries (picks by point, probe overlaps, joint placements), so this harness drives the
headless MCP server that MitCad ships, `mitcad-cli mcp --workspace DIR`: one process per test, no UI. Its tools
`model_command` and `model_query` take the same native JSON commands, feature definitions and queries as `run`
(core/model-api/src/commands.md), and `model_export` writes the STL for the render. Every feature is MitCad's
own: primitives, sketches, extrude, loft, cut/join/intersect, fillet, chamfer, shell, draft, thread, split_body,
mirror, move, scale, circular and rectangular patterns, and for acid-11 components, revolute joints, a gear
motion link, drive_joint and the interference query. Nothing is imported: MitCad can open SolidCraft files, but
that would test its importer.

Per stage:
  bodies query          bodies, kind ("solid": a closed solid; "sheet": faces or open shells) and volumes;
  probe cubes           0.0002 mm boxes added as new bodies at each probe point; a probe counts as inside when
                        at least half its volume overlaps the result (the interference query with min_volume
                        1e-18), as in the SolidCraft harness: exact for a point 0.000005 mm or more from a
                        surface. The probes are then undone.
Picks (an edge or a face by a point on it, PLAN.md) are resolved here: the edges or faces query gives each
item's name and box; for the items whose box (grown by 0.001) holds the point, the measure query gives the
distance from the item to a probe cube at the point, and the nearest within 0.001 is the pick. A loop of a face
is the face's edges (by the face names in their names) joined end to end with the picked edge.

A stage that does not finish within --limit seconds (on top of twice the earlier stages' time) is a hang: the
MitCad process is killed and the test stops. A refused feature (an error, or MitCad's "unsupported: ...") is an
"error", which the site reports as refused, and the test stops.

MitCad's draft angle is measured from the pull direction (a drafted cone's side ends at the angle given, not
the angle added to its taper), so acid-7's absolute 18 degrees is passed as 18, as to SOLIDWORKS.

When a test passes every stage, its finished output is exported (model_export, STL) to meshes/ (gitignored)
and rendered by tools/render.py as docs/img/<test>-mitcad-<version>.png. --render-only makes only those renders
for the tests the results file records as passing every stage, and writes no results.
"""
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "expected"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, HERE)
import values  # noqa: E402
import render  # noqa: E402  (numpy is needed only to draw, and only once a test passes every stage)
from mcp_client import MCPError, MitCad  # noqa: E402

PROBE = 0.0002
PICK_TOL = 1e-3
DEG = math.pi / 180


class Refused(Exception):
    """MitCad refused a command or a feature failed: the stage is an "error"."""


class Hang(Exception):
    pass


def polar(r, deg, z):
    return [r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)), z]


def perp(n):
    """A unit vector square to n (the x axis of a fixed plane with normal n)."""
    a = [1, 0, 0] if abs(n[0]) < 0.9 else [0, 1, 0]
    d = sum(x * y for x, y in zip(a, n)) / sum(x * x for x in n)
    v = [a[i] - d * n[i] for i in range(3)]
    s = math.sqrt(sum(x * x for x in v))
    return [x / s for x in v]


def plane(origin, normal=(0, 0, 1), x_axis=None):
    return {"origin": list(origin), "normal": list(normal), "x_axis": list(x_axis or perp(normal))}


AXES = {"X": [1, 0, 0], "Y": [0, 1, 0], "Z": [0, 0, 1]}


# ------------------------------------------------------------------ the document, through the MCP server
class Doc:
    def __init__(self, mc, deadline):
        self.mc, self.deadline = mc, deadline
        self.D = self._tool("document_create")["document"]
        self.comp = None       # the component new features go into (None: the active one)
        self.n_probe = 0

    def _tool(self, name, **args):
        left = self.deadline() if self.deadline else None
        if left is not None and left <= 0:
            raise Hang()
        try:
            return self.mc.tool(name, timeout=left, **args)
        except queue.Empty:
            raise Hang()

    def cmd(self, c):
        try:
            r = self._tool("model_command", document=self.D, command=c, timeline="none")
        except MCPError as e:
            raise Refused(str(e))
        res = r.get("result")
        failed = r.get("failed_features") or []
        err = (res or {}).get("error") if isinstance(res, dict) else None
        if failed or err:
            f = failed[0] if failed else {}
            raise Refused(str(err or f.get("error") or json.dumps(f))[:600])
        return res

    def q(self, query):
        try:
            return self._tool("model_query", document=self.D, query=query)["result"]
        except MCPError as e:
            raise Refused("query %s: %s" % (query.get("query"), e))

    def add(self, d, **kw):
        c = {"cmd": "add_feature", "def": d}
        if self.comp:
            c["component"] = self.comp
        c.update(kw)
        return self.cmd(c)["uid"]

    def undo(self, n):
        for _ in range(n):
            self.cmd({"cmd": "undo"})

    # ---- primitives and operations, as a MitCad user makes them
    def _op(self, d, op, parts):
        d["operation"] = op
        if op != "new_body":
            d["participants"] = list(parts)
        return d

    def box(self, corner, size, op="new_body", parts=()):
        """A box from corner, size (dx, dy, dz) along +X, +Y, +Z."""
        d = {"type": "box", "plane": plane(corner, (0, 0, 1), (1, 0, 0)), "corner": [0, 0],
             "length": size[0], "width": size[1], "height": size[2]}
        return self.body_of(self.add(self._op(d, op, parts)), op, parts)

    def cyl(self, r, h, base, axis="Z", op="cut", parts=()):
        n = AXES[axis] if isinstance(axis, str) else list(axis)
        d = {"type": "cylinder", "plane": plane(base, n), "center": [0, 0], "diameter": 2 * r, "height": h}
        return self.body_of(self.add(self._op(d, op, parts)), op, parts)

    def cyl_feature(self, r, h, base, axis="Z", op="cut", parts=()):
        n = AXES[axis] if isinstance(axis, str) else list(axis)
        d = {"type": "cylinder", "plane": plane(base, n), "center": [0, 0], "diameter": 2 * r, "height": h}
        return self.add(self._op(d, op, parts))

    def sphere(self, r, center, op="new_body", parts=()):
        d = {"type": "sphere", "plane": plane(center), "center": [0, 0], "diameter": 2 * r}
        return self.body_of(self.add(self._op(d, op, parts)), op, parts)

    def torus(self, major, minor, op="new_body"):
        d = {"type": "torus", "plane": "xy", "center": [0, 0], "diameter": 2 * major, "section_diameter": 2 * minor,
             "position": "on_center"}
        return self.body_of(self.add(self._op(d, op, ())), op, ())

    def cone(self, r, r_top, h):
        d = {"type": "cone", "plane": "xy", "center": [0, 0], "radius": r, "top_radius": r_top, "height": h}
        return self.body_of(self.add(self._op(d, "new_body", ())), "new_body", ())

    def body_of(self, uid, op, parts):
        return uid + ".b0" if op == "new_body" else (parts[0] if parts else None)

    def bodies(self):
        return self.q({"query": "bodies", "properties": True})

    def uids(self):
        return [b["uid"] for b in self.q({"query": "bodies"})]

    def region(self, sketch):
        regs = self.q({"query": "profiles", "sketch": sketch})
        if len(regs) != 1:
            raise Refused("sketch %s has %d regions, expected 1" % (sketch, len(regs)))
        return regs[0]["region"]

    # ---- picks by a point on the edge or face
    def _probe_body(self, p, size=PROBE):
        h = size / 2
        uid = self.add({"type": "box", "plane": plane([p[0], p[1], p[2] - h], (0, 0, 1), (1, 0, 0)),
                        "corner": [-h, -h], "length": size, "width": size, "height": size, "operation": "new_body"})
        return uid + ".b0"

    def _near(self, kind, body, items, p):
        """The items (edges or faces) whose box holds p, with their distances to p, nearest first."""
        cands = []
        for it in items:
            bb = it.get("bbox")
            if bb and all(bb["min"][k] - PICK_TOL <= p[k] <= bb["max"][k] + PICK_TOL for k in range(3)):
                cands.append(it)
        if not cands:
            return []
        probe = self._probe_body(p)
        out = []
        try:
            for it in cands:
                name = it["name"] if kind == "edge" else it["names"][0]
                m = self.q({"query": "measure", "a": {"body": body, kind: name}, "b": {"body": probe}})
                out.append((m["between"]["distance"], it))
        finally:
            self.undo(1)
        out.sort(key=lambda t: t[0])
        return out

    def edges(self, body):
        return self.q({"query": "edges", "body": body, "geometry": True})

    def faces(self, body):
        return self.q({"query": "faces", "body": body, "geometry": True})

    def edge_at(self, body, p, items=None):
        near = self._near("edge", body, items if items is not None else self.edges(body), p)
        if not near or near[0][0] > PICK_TOL:
            raise Refused("no edge at %r" % (list(p),))
        return near[0][1]

    def face_at(self, body, p):
        near = self._near("face", body, self.faces(body), p)
        if not near or near[0][0] > PICK_TOL:
            raise Refused("no face at %r" % (list(p),))
        return near[0][1]

    def loop(self, body, face_pt, edge_pt):
        """The names of the edges of the face at face_pt's loop that passes through edge_pt."""
        face = self.face_at(body, face_pt)
        names = set(face["names"])
        allx = self.edges(body)
        on = [e for e in allx if names & set(edge_faces(e["name"]))]
        if not on:
            base = {n.split("#")[0] for n in names}
            on = [e for e in allx if base & {n.split("#")[0] for n in edge_faces(e["name"])}]
        first = self.edge_at(body, edge_pt, on)
        group, todo = {first["name"]}, [first]
        while todo:
            e = todo.pop()
            for f in on:
                if f["name"] not in group and touches(e, f):
                    group.add(f["name"])
                    todo.append(f)
        return sorted(group)


def edge_faces(name):
    """The two face names in an edge name E{<face>|<face>}#k."""
    m = re.match(r"E\{(.*)\}(#\d+)?$", name)
    s = m.group(1) if m else name
    parts, depth, cur = [], 0, ""
    for ch in s:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if ch == "|" and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts


def touches(a, b, tol=1e-6):
    pa = [a.get("start"), a.get("end")]
    pb = [b.get("start"), b.get("end")]
    return any(p and q and math.dist(p, q) <= tol * max(1.0, abs(p[0]) + abs(p[1]) + abs(p[2]))
               for p in pa for q in pb)


# ------------------------------------------------------------------ the tests: one function per stage
def fillet(d, body, edges, r, tangent_chain=True):
    return d.add({"type": "fillet", "body": body, "sets": [
        {"edges": edges, "size": {"type": "constant", "radius": r}, "tangent_chain": tangent_chain}]})


def shell(d, body, faces, t):
    return d.add({"type": "shell", "body": body, "faces": faces, "inside": t, "outside": 0})


def split(d, body, origin, normal, keep=None):
    """Split Body by a fixed plane: both pieces stay, or with keep only the piece that holds that point."""
    f = {"type": "split_body", "bodies": [body], "tool": {"origin": list(origin), "normal": list(normal)}}
    if keep:
        f["keep"] = [{"point": list(keep)}]
    return d.add(f)


def move(d, bodies, x=0, y=0, z=0):
    return d.add({"type": "move", "bodies": list(bodies), "copy": False,
                  "transform": {"type": "translate_xyz", "x": x, "y": y, "z": z}})


def face_name(d, body, p):
    return d.face_at(body, p)["names"][0]


def acid1(d, s):
    bx = math.sqrt(30 ** 2 - 0.95001 ** 2)

    def st1():
        s["Part"] = d.torus(30, 8)
        split(d, s["Part"], (0, 0, 0), (0, 0, 1), keep=(30, 0, 4))

    def st4():
        b = s["Part"]
        edges = d.loop(b, (0, -30, 0), (-38, 0, 0)) + d.loop(b, (0, -30, 0), (-22, 0, 0))
        fillet(d, b, edges, 0.8)

    return [
        st1,
        lambda: d.cyl(0.95, 1.9, [bx, 0.95001, -1.9], op="join", parts=[s["Part"]]),
        lambda: d.cyl(0.7, 4, [0, 38, -1], parts=[s["Part"]]),
        st4,
        lambda: shell(d, s["Part"], [face_name(d, s["Part"], (bx, 0.95001, -1.9))], 0.6),
        lambda: [d.cyl(0.5, 40, polar(30, 15 + 30 * k, -20), parts=[s["Part"]]) for k in range(12)],
        lambda: split(d, s["Part"], (0, 0, 4), (0, 0, 1)),
        lambda: move(d, d.uids(), x=10000),
    ]


def outline_sketch(d, name="Outline"):
    """acid-2's outline: the C2 periodic cubic, as its eight Bezier segments (PLAN.md, Splines), each a
    degree-3 sketch spline by its four control points, joined end to end at the given points."""
    segs = values.SPLINE.bezier()
    ents, n = [], 0
    knots = ["p%d" % (1 + 3 * i) for i in range(len(segs))]
    for i, seg in enumerate(segs):
        ents.append({"id": knots[i], "type": "point", "at": seg[0], "fixed": True})
    nid = 3 * len(segs) + 1
    for i, seg in enumerate(segs):
        a, b = "p%d" % nid, "p%d" % (nid + 1)
        ents.append({"id": a, "type": "point", "at": seg[1], "fixed": True})
        ents.append({"id": b, "type": "point", "at": seg[2], "fixed": True})
        ents.append({"id": "c%d" % (nid + 2), "type": "spline", "degree": 3,
                     "control": [knots[i], a, b, knots[(i + 1) % len(segs)]]})
        nid += 3
    return d.add({"type": "sketch", "plane": "xy", "entities": ents}, name=name)


def acid2(d, s, scale=None):
    def st1():
        sk = outline_sketch(d)
        uid = d.add({"type": "extrude", "profiles": [{"sketch": sk, "region": d.region(sk)}],
                     "extent": {"type": "distance", "distance": 25}, "operation": "new_body"})
        s["Part"] = uid + ".b0"

    def st2():
        b = s["Part"]
        fillet(d, b, d.loop(b, (0, 0, 25), (60, 0, 25)), 3)

    def st4():
        b = s["Part"]
        d.add({"type": "draft", "body": b, "faces": [face_name(d, b, (60, 0, 10))],
               "plane": {"body": b, "face": face_name(d, b, (0, 0, 0))}, "angle": -3 * DEG, "tangent_chain": True})

    def st7():
        before = set(d.uids())
        d.add({"type": "mirror", "objects": {"type": "bodies", "bodies": [s["Part"]]},
               "plane": {"origin": [80, 0, 0], "normal": [1, 0, 0]}, "combine": False})
        s["Mirror"] = [u for u in d.uids() if u not in before][0]

    def st8():
        bar = d.box([55, -5, 0], [50, 10, 5])
        d.add({"type": "combine", "target": s["Part"], "tools": [s["Mirror"], bar], "operation": "join"})

    return [
        st1, st2,
        lambda: [d.cyl(3, 10, [x, y, 25], op="join", parts=[s["Part"]]) for x in (-30, 30) for y in (-12, 12)],
        st4,
        lambda: shell(d, s["Part"], [face_name(d, s["Part"], (0, 0, 0))], 1.5),
        lambda: [d.cyl(2, 50, [x, y, -5], parts=[s["Part"]]) for x in (-30, 30) for y in (-12, 12)],
        st7, st8,
    ]


def acid3(d, s):
    def st3():
        d.cyl(4.917 / 2, 20, [40, 30, 10], parts=[s["Part"]])
        wall = face_name(d, s["Part"], (40 + 4.917 / 2, 30, 25))
        d.add({"type": "thread", "faces": [{"body": s["Part"], "face": wall}],
               "thread": {"designation": "M6x1", "class": "6H"}, "modeled": True, "length": 15,
               "location": "high_end"})

    def st7():
        b = s["Part"]
        fillet(d, b, d.loop(b, (10, 50, 30), (80, 30, 30)), 0.5)

    return [
        lambda: s.update(Part=d.box([0, 0, 0], [80, 60, 30])),
        lambda: [d.box([20 + 20 * i - 1.5, 20 + 20 * j - 1.5, 30], [3, 3, 2], "join", [s["Part"]])
                 for i in range(3) for j in range(2)],
        st3,
        lambda: [d.cyl(1.25, 12, [40 + 12 * math.cos(math.radians(45 * k)), 30 + 12 * math.sin(math.radians(45 * k)),
                                  20], parts=[s["Part"]]) for k in range(8)],
        lambda: d.cyl(1.5, 6, [1.50001, 0, 26], parts=[s["Part"]]),
        lambda: shell(d, s["Part"], [], 1.2),
        st7,
    ]


def acid4(d, s):
    mids = [[x, y, 0] for x in (-20, 20) for y in (-20, 20)] + [[x, 0, z] for x in (-20, 20) for z in (-20, 20)] \
        + [[0, y, z] for y in (-20, 20) for z in (-20, 20)]

    def st4():
        s["Cyl"] = d.cyl(5, 60, [26, 0, -30], op="new_body")
        d.cyl(5, 60, [35.99999, 0, -30], op="join", parts=[s["Cyl"]])

    def st6():
        b = s["Part"]
        ex = d.edges(b)
        fillet(d, b, [d.edge_at(b, p, ex)["name"] for p in mids], 2, tangent_chain=False)

    return [
        lambda: s.update(Part=d.box([-20, -20, -20], [40, 40, 40])),
        lambda: [d.cyl(9, 42, [-21, 0, 0], "X", parts=[s["Part"]]), d.cyl(9, 42, [0, -21, 0], "Y", parts=[s["Part"]]),
                 d.cyl(9, 42, [0, 0, -21], "Z", parts=[s["Part"]])],
        lambda: [d.cyl(4, 42, [-21, y, 0], "X", parts=[s["Part"]]) for y in (-10, 10)]
        + [d.cyl(4, 42, [x, -21, 1e-5], "Y", parts=[s["Part"]]) for x in (-10, 10)],
        st4,
        lambda: d.sphere(5, [26, 0, 34.99999], "join", [s["Cyl"]]),
        st6,
    ]


def acid5(d, s):
    def st2():
        b = s["Part"]
        ex = d.edges(b)
        fillet(d, b, [d.edge_at(b, [x, y, 1005], ex)["name"] for x in (1000, 1030) for y in (1000, 1020)], 1.3)

    def st3():
        b = s["Part"]
        fillet(d, b, d.loop(b, (1015, 1010, 1010), (1015, 1000, 1010)), 1.29)

    def st4():
        b = s["Part"]
        d.add({"type": "chamfer", "body": b, "sets": [
            {"edges": [d.edge_at(b, (1015, 1000, 1000))["name"]],
             "size": {"type": "equal_distance", "distance": 0.00002}, "tangent_chain": False}]})

    return [
        lambda: s.update(Part=d.box([1000, 1000, 1000], [30, 20, 10])),
        st2, st3, st4,
        lambda: fillet(d, s["Part"], [d.edge_at(s["Part"], (1000, 1010, 1000))["name"]], 0.000025,
                       tangent_chain=False),
        lambda: shell(d, s["Part"], [face_name(d, s["Part"], (1015, 1010, 1000))], 0.4),
    ]


def acid6(d, s):
    z0 = 499.99975

    def st1():
        s["Part"] = d.sphere(500, [0, 0, 0])
        split(d, s["Part"], (0, 0, z0), (0, 0, 1), keep=(0, 0, 0))

    def st3():
        s["Ring"] = d.torus(500, 0.5)
        split(d, s["Ring"], (0, 0, 0), (0, 0, 1), keep=(500, 0, 0.25))
        move(d, [s["Ring"]], z=600)

    def st5():
        n = s["Needle"] = d.cyl(0.5, 1000, [0, 0, -1600], op="new_body")
        d.add({"type": "draft", "body": n, "faces": [face_name(d, n, (0.5, 0, -1100))],
               "plane": {"body": n, "face": face_name(d, n, (0, 0, -1600))}, "angle": 0.02 * DEG})

    def st6():
        rod = d.cyl(0.4, 200, [0, 0, -600], op="new_body")
        d.add({"type": "combine", "target": s["Part"], "tools": [rod, s["Needle"]], "operation": "join"})

    return [
        st1,
        lambda: d.cyl(0.06, 0.12, [0, 0, z0], op="join", parts=[s["Part"]]),
        st3,
        lambda: shell(d, s["Ring"], [], 0.06),
        st5, st6,
    ]


def acid7(d, s):
    r_top = 100 - 200 * math.tan(math.radians(18))

    def st3():
        b = s["Part"]
        d.add({"type": "draft", "body": b, "faces": [face_name(d, b, (70, 0, 100))],
               "plane": {"body": b, "face": face_name(d, b, (0, 0, 0))}, "angle": 18 * DEG})

    def st4():
        b = s["Part"]
        fillet(d, b, d.loop(b, (0, 0, 200), polar(r_top, 30, 200)), 0.5)

    return [
        lambda: s.update(Part=d.cone(100, 40, 200)),
        lambda: [d.cyl(5, 51, polar(32, 60 * k, 150), parts=[s["Part"]]) for k in range(6)],
        st3, st4,
        lambda: d.cyl(60, 81, [0, 0, -1], parts=[s["Part"]]),
        lambda: shell(d, s["Part"], [face_name(d, s["Part"], (80, 0, 0))], 2),
    ]


def acid8(d, s):
    def st2():
        s["Hole"] = d.cyl_feature(3, 20, [50, 0, 20], [-1, 0, 0], parts=[s["Part"]])
        s["Ring"] = d.add({"type": "circular_pattern", "objects": {"type": "features", "features": [s["Hole"]]},
                           "axis": "z", "quantity": 24, "angle": 2 * math.pi})

    def st3():
        d.add({"type": "rectangular_pattern", "objects": {"type": "features", "features": [s["Hole"], s["Ring"]]},
               "direction1": {"axis": "z", "quantity": 5, "distance": 20}, "distance_type": "spacing"})

    def st7():
        up = max(d.bodies(), key=lambda b: b["bbox"]["max"][2])["uid"]
        d.add({"type": "mirror", "objects": {"type": "bodies", "bodies": [up]},
               "plane": {"origin": [0, 0, 140], "normal": [0, 0, 1]}, "combine": False})

    return [
        lambda: s.update(Part=d.cyl(50, 120, [0, 0, 0], op="new_body")),
        st2, st3,
        lambda: [d.cyl(2, 3, polar(30, 15 * k, 120), op="join", parts=[s["Part"]]) for k in range(7)],
        lambda: shell(d, s["Part"], [], 2),
        lambda: split(d, s["Part"], (0, 0, 61), (0, 0, 1)),
        st7,
    ]


def tower_edge_points():
    """Points on the edges where the sphere (r 55 at (0, 0, 50)) meets the four twisted faces: on each face,
    near both ends of its bottom and top edges, found by bisection along the ruling (as solidcraft/acid.py)."""
    def P(i, u, t):
        a0, a1 = values.tower_section(0)[i], values.tower_section(0)[(i + 1) % 4]
        b0, b1 = values.tower_section(100)[i], values.tower_section(100)[(i + 1) % 4]
        A = [a0[k] + u * (a1[k] - a0[k]) for k in range(2)]
        B = [b0[k] + u * (b1[k] - b0[k]) for k in range(2)]
        return [A[0] + t * (B[0] - A[0]), A[1] + t * (B[1] - A[1]), 100 * t]

    def dist(p):
        return math.sqrt(p[0] ** 2 + p[1] ** 2 + (p[2] - 50) ** 2) - 55

    pts = []
    for i in range(4):
        for u in (0.02, 0.98):
            for lo, hi in ((0.0, 0.5), (1.0, 0.5)):
                if dist(P(i, u, lo)) <= 0:
                    continue
                for _ in range(80):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if dist(P(i, u, mid)) > 0 else (lo, mid)
                pts.append(P(i, u, (lo + hi) / 2))
    return pts


def square_sketch(d, z, name):
    pts = values.tower_section(z)
    ents = [{"id": "p%d" % (i + 1), "type": "point", "at": [pts[i][0], pts[i][1]], "fixed": True} for i in range(4)]
    ents += [{"id": "c%d" % (i + 5), "type": "line", "start": "p%d" % (i + 1), "end": "p%d" % ((i + 1) % 4 + 1)}
             for i in range(4)]
    pl = "xy"
    if z:
        pl = d.add({"type": "construction_plane", "definition": {"type": "offset", "plane": "xy", "distance": z}})
    return d.add({"type": "sketch", "plane": pl, "entities": ents}, name=name)


def acid9(d, s):
    def st1():
        s0, s1 = square_sketch(d, 0, "S0"), square_sketch(d, 100, "S1")
        uid = d.add({"type": "loft", "sections": [{"type": "profile", "sketch": s0, "region": d.region(s0)},
                                                  {"type": "profile", "sketch": s1, "region": d.region(s1)}],
                     "ruled": True, "operation": "new_body"})
        s["Part"] = uid + ".b0"

    def st4():
        b = s["Part"]
        ex = d.edges(b)
        names = []
        for p in tower_edge_points():
            n = d.edge_at(b, p, ex)["name"]
            if n not in names:
                names.append(n)
        fillet(d, b, names, 1)

    return [
        st1,
        lambda: d.cyl(36.94 / 2, 102, [0, 0, -1], parts=[s["Part"]]),
        lambda: d.sphere(55, [0, 0, 50], "intersect", [s["Part"]]),
        st4,
        lambda: shell(d, s["Part"], [face_name(d, s["Part"], (0, 22, 100))], 1),
        lambda: split(d, s["Part"], (0, 0, 0), (1, -1, 0)),
    ]


def acid10(d, s):
    def st5():
        b = s["Part"]
        ex = d.edges(b)
        fillet(d, b, [d.edge_at(b, [x, y, 25], ex)["name"] for x in (0, 50) for y in (0, 50)], 5,
               tangent_chain=False)

    return [
        lambda: s.update(Part=d.box([0, 0, 0], [50, 50, 50])),
        lambda: d.cyl(10, 50, [0, 25, 59.99998], "X", op="join", parts=[s["Part"]]),
        lambda: d.sphere(15, [64.99998, 25, 25], "join", [s["Part"]]),
        lambda: d.box([20, -1, -1], [10, 1.00002, 52], "cut", [s["Part"]]),
        st5,
        lambda: move(d, d.uids(), 1000000, 1000000, 0),
    ]


def acid11(d, s):
    """The assembly: each part a component of the root, built in its own coordinates (which the occurrence places
    at identity), the base grounded, revolute joints about fixed axes through the pins, and a gear motion link."""
    steps = [10 * k for k in range(36)]

    def component(name):
        r = d.cmd({"cmd": "create_component", "name": name, "activate": False})
        s[name] = r["occurrence"]
        d.comp = r["component"]

    def revolute(name, occ, x):
        frame = {"origin": [x, 0, 30], "normal": [0, 0, 1], "x_axis": [1, 0, 0]}
        d.cmd({"cmd": "add_joint", "kind": "revolute", "name": name,
               "a": {"occurrence": s[occ], "geometry": frame}, "b": {"occurrence": s["Base"], "geometry": frame}})

    def st1():
        component("Base")
        b = d.box([-80, -50, 0], [160, 100, 10])
        d.cyl(3, 2, [-40, 0, 10], op="join", parts=[b])
        d.cyl(3, 2, [13.5, 0, 10], op="join", parts=[b])
        d.comp = None
        d.cmd({"cmd": "ground_occurrence", "occurrence": s["Base"], "grounded": True})

    def st2():
        component("Ring")
        r = {}
        for f in acid1(d, r)[:3]:
            f()
        move(d, [r["Part"]], -40, 0, 30)
        d.comp = None
        revolute("J1", "Ring", -40)

    def st3():
        component("Cam")
        c = {}
        for f in acid2(d, c)[:3]:
            f()
        d.add({"type": "scale", "bodies": [c["Part"]], "point": "origin", "scale": {"type": "uniform", "factor": 0.25}})
        d.cyl(1, 50, [0, 0, -10], parts=[c["Part"]])
        move(d, [c["Part"]], 13.5, 0, 30)
        d.comp = None
        revolute("J2", "Cam", 13.5)

    def st4():
        d.cmd({"cmd": "add_motion_link", "a": {"joint": "J1", "motion": "rz"}, "b": {"joint": "J2", "motion": "rz"},
               "coupling": {"type": "gear", "ra": 3, "rb": 1}, "offset": 0, "name": "Gear"})

    def angle_of(occ_name, tree=None):
        """The occurrence's turn about Z in the design (from its placement at the marker), in degrees."""
        def walk(nodes):
            for o in nodes:
                yield o
                yield from walk(o.get("children") or o.get("occurrences") or [])
        tree = tree or d.q({"query": "components"})
        for o in walk(tree.get("occurrences", [])):
            if o.get("uid") == s[occ_name]:
                t = o.get("world") or o["transform"]
                return math.degrees(math.atan2(t[1][0], t[0][0]))
        raise Refused("no occurrence %s in the components query" % occ_name)

    def st5():
        s["motion"] = []
        for a in steps:
            d.cmd({"cmd": "drive_joint", "joint": "J1", "values": {"rz": "%r deg" % a}})
            tree = d.q({"query": "components"})
            s["motion"].append((a, angle_of("Ring", tree), angle_of("Cam", tree)))

    def st6():
        s["interference"] = []
        for a in steps:
            d.cmd({"cmd": "drive_joint", "joint": "J1", "values": {"rz": "%r deg" % a}})
            s["interference"].append(d.q({"query": "interference"}))

    return [st1, st2, st3, st4, st5, st6]


BUILDERS = {"acid-1": acid1, "acid-2": acid2, "acid-3": acid3, "acid-4": acid4, "acid-5": acid5,
            "acid-6": acid6, "acid-7": acid7, "acid-8": acid8, "acid-9": acid9, "acid-10": acid10,
            "acid-11": acid11}


# ------------------------------------------------------------------ checking
def check_assembly(exp, s):
    bad = []
    if "motion" in exp:
        mo = exp["motion"]
        got = s.get("motion", [])
        if len(got) != len(mo["steps"]):
            bad.append("%d placements, expected %d" % (len(got), len(mo["steps"])))
        for a, r1, r2 in got:
            want = (mo["ratio"] * r1) % 360
            err = min(abs((r2 % 360) - want), 360 - abs((r2 % 360) - want))
            if abs(((r1 - a + 180) % 360) - 180) > mo["tol_deg"] or err > mo["tol_deg"]:
                bad.append("at %g: ring %.9f, cam %.9f, cam should be %.9f" % (a, r1, r2, want))
                break
    if exp.get("interference") == "none":
        reps = s.get("interference", [])
        if len(reps) != 36:
            bad.append("%d interference checks, expected 36" % len(reps))
        for k, r in enumerate(reps):
            if r.get("pairs"):
                bad.append("step %d: %s" % (k, json.dumps(r["pairs"])[:200]))
                break
    return bad


def measure(d, test, stage, prev_volume):
    exp = values.TESTS[test][stage]
    bodies = d.bodies()
    closed = all(b.get("kind") == "solid" for b in bodies)
    vol = sum(b.get("volume") or 0 for b in bodies)
    m = {"bodies": len(bodies), "volume_mm3": vol, "valid": bool(closed)}
    bad = []
    if not closed:
        bad.append("not a closed solid (%s)" % ", ".join(sorted({b.get("kind", "?") for b in bodies})))
    if "bodies" in exp and m["bodies"] != exp["bodies"]:
        bad.append("%d bodies, expected %d" % (m["bodies"], exp["bodies"]))
    v = exp.get("vol")
    if v:
        slack = values.DELTA_SLACK_REL * abs(prev_volume or 0)
        if v[0] == "exact" and abs(vol - v[1]) > values.EXACT_REL * max(1.0, abs(v[1])):
            bad.append("volume %.6f, expected %.6f" % (vol, v[1]))
        elif v[0] == "window" and not v[1] <= vol <= v[2]:
            bad.append("volume %.6f outside [%.6f, %.6f]" % (vol, v[1], v[2]))
        elif v[0] == "delta" and prev_volume is not None and not v[1] - slack <= vol - prev_volume <= v[2] + slack:
            bad.append("volume change %.6f outside [%.6f, %.6f]" % (vol - prev_volume, v[1], v[2]))
    for sv in exp.get("solid_vol", []):
        if not any(abs((b.get("volume") or 0) - sv) <= values.EXACT_REL * max(1.0, sv) for b in bodies):
            bad.append("no solid of volume %.6f" % sv)
    # probes: a cube at each point, its overlap with the result's bodies
    pts = [(kind, p) for kind in ("inside", "outside") for p in exp.get(kind, [])]
    if pts:
        real = [b["uid"] for b in bodies]
        probes = []
        try:
            for kind, p in pts:
                probes.append(d._probe_body(p))
            for (kind, p), pr in zip(pts, probes):
                r = d.q({"query": "interference", "bodies": real + [pr], "min_volume": 1e-18})
                over = sum(x.get("volume", 0) for x in r.get("pairs", []) if pr in (x["a"], x["b"])
                           and (x["a"] in real or x["b"] in real))
                if (over >= 0.5 * PROBE ** 3) != (kind == "inside"):
                    bad.append("%r should be %s" % (tuple(round(c, 6) for c in p), kind))
        finally:
            d.undo(len(probes))
    return m, bad


def selftest(cli):
    """The probe on points 0.000005 mm either side of a flat face and a curved one (a sphere's, at its equator and
    off its axis), near the origin and 1 km from it: True when every answer is right. Not at a sphere's pole: there
    MitCad 0.78.0's interference query finds no overlap at all for a cube that straddles the surface (a cube wholly
    inside is found), so a probe within 0.0002 mm of a pole would read as outside. No probe point of the tests is
    that near a pole."""
    ws = tempfile.mkdtemp(prefix="mitcad-ws-")
    mc = MitCad(cli, ws)
    ok = True
    try:
        d = Doc(mc, None)
        for off in (0, 1e6):
            d.box([off, 0, 0], [10, 10, 10])
            d.sphere(5, [off + 30, 0, 0])
            e = 5e-6
            pts = [("inside", (off + 10 - e, 5, 5)), ("outside", (off + 10 + e, 5, 5)),
                   ("inside", (off + 35 - e, 0, 0)), ("outside", (off + 35 + e, 0, 0)),
                   ("inside", (off + 30 + 3 * (1 - e / 5), 0, 4 * (1 - e / 5))),
                   ("outside", (off + 30 + 3 * (1 + e / 5), 0, 4 * (1 + e / 5)))]
            real = d.uids()
            for kind, p in pts:
                pr = d._probe_body(p)
                r = d.q({"query": "interference", "bodies": real + [pr], "min_volume": 1e-18})
                over = sum(x.get("volume", 0) for x in r.get("pairs", []) if pr in (x["a"], x["b"]))
                good = (over >= 0.5 * PROBE ** 3) == (kind == "inside")
                ok &= good
                print("selftest %s %r: overlap %.4f of the cube, %s" % (kind, p, over / PROBE ** 3,
                                                                     "right" if good else "WRONG"))
                d.undo(1)
            d.undo(2)
    finally:
        mc.close()
        shutil.rmtree(ws, ignore_errors=True)
    return ok


# ------------------------------------------------------------------ running
def version_of(cli):
    out = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=120).stdout.strip()
    return out.split()[-1]


def export_mesh(d, test, version, ws):
    mesh = os.path.join(render.MESHES, "%s-%s.stl" % (test, render.slug(version)))
    os.makedirs(render.MESHES, exist_ok=True)
    tmp = os.path.join(ws, "%s.stl" % test)
    for p in (mesh, tmp):
        if os.path.exists(p):
            os.remove(p)
    d.deadline = None
    d._tool("model_export", document=d.D, path=tmp, format="stl", refinement="high", overwrite=True)
    shutil.copyfile(tmp, mesh)
    return mesh


def run_test(cli, test, version, out, limit, render_it=True, write=True):
    ws = tempfile.mkdtemp(prefix="mitcad-ws-")
    mc = MitCad(cli, ws)
    clock = {"end": None}
    d = Doc(mc, lambda: None if clock["end"] is None else clock["end"] - time.time())
    s = {}
    stages = BUILDERS[test](d, s)
    prev_v, spent, passed = None, 0.0, 0
    try:
        for n, build in enumerate(stages, 1):
            rec = {"pipeline": "mitcad", "version": version, "test": test, "stage": n}
            t0 = time.time()
            clock["end"] = t0 + limit + spent * 2 + 60
            try:
                build()
                secs = time.time() - t0
                if secs > limit + spent * 2:
                    raise Hang()
                exp = values.TESTS[test][n]
                m, bad = measure(d, test, n, prev_v)
                if "motion" in exp or "interference" in exp:
                    bad += check_assembly(exp, s)
                rec.update(outcome="pass" if not bad else "fail", seconds=round(secs, 3), measured=m,
                           detail="; ".join(bad))
                prev_v = m["volume_mm3"]
                spent += secs
            except Hang:
                rec.update(outcome="hang", seconds=limit, detail="no result within %d s" % limit)
            except (Refused, MCPError) as e:
                # MitCad gives up an operation after 300 s of its own ("the geometry kernel did not finish
                # within 300 s"): that is a timeout, not a refusal
                late = "did not finish within" in str(e)
                rec.update(outcome="hang" if late else "error", seconds=round(time.time() - t0, 3),
                           detail=str(e)[:600])
            if write:
                with open(out, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
            print(test, n, rec["outcome"], rec.get("seconds"), (rec.get("detail") or "")[:200], flush=True)
            passed += rec["outcome"] == "pass"
            if rec["outcome"] in ("error", "hang"):
                break
        if render_it and passed == len(stages):
            try:
                mesh = export_mesh(d, test, version, ws)
                render.render_completion(test, version, [mesh])
            except (Refused, MCPError, OSError) as e:
                print("%s: the finished output was not exported (%s)" % (test, e), flush=True)
    finally:
        if clock["end"] is not None and clock["end"] - time.time() <= 0:
            mc.kill()
        else:
            mc.close()
        shutil.rmtree(ws, ignore_errors=True)
    return passed == len(stages)


def main(argv):
    cli, args = argv[0], argv[1:]
    if "--selftest" in args:
        sys.exit(0 if selftest(cli) else 1)
    limit, out, label, only = 300, None, None, "--render-only" in args
    if only:
        args.remove("--render-only")
    for flag in ("--version", "--limit", "--out"):
        if flag in args:
            i = args.index(flag)
            val = args[i + 1]
            del args[i:i + 2]
            if flag == "--version":
                label = val
            elif flag == "--limit":
                limit = int(val)
            else:
                out = val
    ver = version_of(cli)
    version = label or "MitCad " + ver
    out = os.path.abspath(out or os.path.join(ROOT, "results", "mitcad-%s.jsonl" % ver))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    for t in args or list(BUILDERS):
        if only:
            if not render.full_pass(out, t, version, len(values.TESTS[t])):
                print("%s: %s does not record every stage passing for %s; nothing to render" % (t, out, version))
                continue
            run_test(cli, t, version, out, limit, render_it=True, write=False)
        else:
            run_test(cli, t, version, out, limit)
    print("results:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
