"""Run the acid tests with truck-craft 0.1.1 from crates.io, stage by stage, and check each stage
against expected/values.py.

usage: python truck-craft/acid.py [acid-1 ...] [--limit 300] [--out results/x.jsonl] [--bin path]

The Rust binary in this folder (acid-truck-craft, built here with cargo unless --bin is given)
builds each test with truck-craft's public crates.io 0.1.1 API. The geometry is built from
TESTS.md, not from the expected values. After every stage it prints what it measured: body count,
closed-solid status, truck-craft's geometric consistency check, mesh volume, and probe classes.
This script compares those numbers with values.py (same tolerances as solidcraft/acid.py) and
writes one JSON line per stage in the CLI harness's schema.
"""
import datetime
import importlib.util
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "expected"))
import values  # noqa: E402

TESTS = list(values.TESTS)
PROBE_METHOD = "truck-craft triangulated point-in-solid (solid-angle winding test)"


def cli_harness():
    """solidcraft/acid.py, for acid-9's fillet edge picks (the same points the CLI is given)."""
    spec = importlib.util.spec_from_file_location("solidcraft_acid", os.path.join(ROOT, "solidcraft", "acid.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build():
    target = os.environ.get("CARGO_TARGET_DIR") or os.path.join(HERE, "target")
    t0 = time.time()
    subprocess.run(["cargo", "build", "--release"], cwd=HERE, check=True)
    exe = os.path.join(target, "release", "acid-truck-craft" + (".exe" if os.name == "nt" else ""))
    print("built %s in %.0f s" % (exe, time.time() - t0), flush=True)
    return exe


def input_for(test, harness):
    stages = values.TESTS[test]
    probes = [list(stages[n].get("inside", [])) + list(stages[n].get("outside", [])) for n in sorted(stages)]
    inp = {"test": test, "probes": [[list(p) for p in s] for s in probes]}
    if test in ("acid-2", "acid-11"):
        inp["spline"] = values.SPLINE.bezier()
        inp["spline_h"] = values.SPLINE.h
    if test == "acid-9":
        inp["tower_edges"] = harness._tower_edge_points()
    return inp


def check(test, stage, meas, prev_volume):
    """The CLI harness's checks (solidcraft/acid.py), on the runner's measurements."""
    exp = values.TESTS[test][stage]
    vol = meas["volume_mm3"]
    m = {"bodies": meas["bodies"], "volume_mm3": vol, "valid": bool(meas["closed"] and meas["check_valid"]),
         "closed": meas["closed"], "kernel_check": meas["check_valid"]}
    bad = []
    if not meas["closed"]:
        bad.append("not a closed solid")
    if not meas["check_valid"]:
        bad.append("fails truck-craft's geometric consistency check")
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
        if not any(abs(b - sv) <= values.EXACT_REL * max(1.0, sv) for b in meas["solid_volumes"] if b == b):
            bad.append("no solid of volume %.6f" % sv)
    pts = [("inside", p) for p in exp.get("inside", [])] + [("outside", p) for p in exp.get("outside", [])]
    for (kind, p), got in zip(pts, meas["probes"]):
        if got != kind:
            key = tuple(round(c, 6) for c in p)
            bad.append("%r should be %s (runner puts it %s)" % (key, kind, got))
    notes = [n for n in meas.get("notes", []) if "not a closed solid" not in n]
    if notes and bad:
        bad.append("runner: " + "; ".join(notes)[:400])
    return m, bad


def reader(stream, q):
    for line in stream:
        q.put(line)
    q.put(None)


def run_test(exe, test, version, out, limit, harness, tmp):
    path = os.path.join(tmp, test + ".json")
    json.dump(input_for(test, harness), open(path, "w", encoding="utf-8"))
    errf = open(os.path.join(tmp, test + ".err"), "w+", encoding="utf-8", errors="replace")
    p = subprocess.Popen([exe, path], stdout=subprocess.PIPE, stderr=errf, text=True, encoding="utf-8",
                         errors="replace")
    q = queue.Queue()
    threading.Thread(target=reader, args=(p.stdout, q), daemon=True).start()
    prev_v = None
    n_stages = len(values.TESTS[test])
    for n in range(1, n_stages + 1):
        rec = {"pipeline": "truck-craft", "version": version, "test": test, "stage": n}
        t0 = time.time()
        try:
            line = q.get(timeout=limit)
        except queue.Empty:
            line = "TIMEOUT"
        if line == "TIMEOUT":
            p.kill()
            rec.update(outcome="hang", seconds=limit, detail="no result within %d s" % limit)
        elif line is None:
            p.wait()
            errf.seek(0)
            tail = errf.read().strip().splitlines()[-3:]
            rec.update(outcome="error", seconds=round(time.time() - t0, 3),
                       detail="the kernel process ended (exit %s): %s" % (p.returncode, " | ".join(tail))[:400])
        else:
            r = json.loads(line)
            if "not_run" in r:
                rec.update(outcome="not run", seconds=0, detail=r["not_run"])
            elif not r["ok"]:
                rec.update(outcome="error", seconds=round(r.get("seconds", 0), 3),
                           detail="error: " + r["error"][:600])
            elif "interference" in r:
                bad = ["; ".join(r["interference"])] if r["interference"] else []
                rec.update(outcome="pass" if not bad else "fail", seconds=round(r["seconds"], 3),
                           detail="; ".join(bad), note=r.get("note"))
            else:
                m, bad = check(test, n, r["measured"], prev_v)
                rec.update(outcome="pass" if not bad else "fail", seconds=round(r["seconds"], 3), measured=m,
                           detail="; ".join(bad))
                rec["measure_seconds"] = round(r.get("measure_seconds", 0), 3)
                if r.get("note"):
                    rec["note"] = r["note"]
                prev_v = m["volume_mm3"]
        rec["probe_method"] = PROBE_METHOD
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print(test, n, rec["outcome"], rec.get("seconds"), (rec.get("detail") or "")[:180], flush=True)
        if rec["outcome"] in ("error", "hang"):
            break
    if p.poll() is None:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    errf.close()


def main(argv):
    args = list(argv)
    opt = {}
    for k in ("--limit", "--out", "--bin", "--date"):
        if k in args:
            i = args.index(k)
            opt[k] = args[i + 1]
            del args[i:i + 2]
    limit = int(opt.get("--limit", 300))
    version = "truck-craft 0.1.1 (crates.io, stage-faithful)"
    exe = opt.get("--bin") or build()
    out = os.path.abspath(opt.get("--out") or os.path.join(ROOT, "results", "truck-craft-0.1.1.jsonl"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    harness = cli_harness()
    print(version, "->", out, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for t in args or TESTS:
            run_test(exe, t, version, out, limit, harness, tmp)
    print("results:", out)


if __name__ == "__main__":
    main(sys.argv[1:])
