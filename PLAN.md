# How the tests are built and checked

[TESTS.md](TESTS.md) is the reference: every dimension and every stage, in words. This file describes how a program is run against it. Building a test by hand in another program means following TESTS.md and checking against the same values.

## Conventions

- **Units and frame.** Lengths are in mm, angles in degrees, Z is up and the model is right-handed.
- **Picks.** An edge or face is picked by a point that lies on it, never by a program's own id, so every program, or a person, resolves the same pick.
- **Draft angles.** A draft angle is measured from the pull direction, as CAD programs define it. A harness translates that into the program's own sign convention. SolidCraft and Fusion add the angle to a cone's existing taper, so acid-7's absolute 18° is passed to them as 18° − 16.70°. SOLIDWORKS and MitCad set the angle from the pull direction, so they are given 18°. The geometry asked for is the same in every program.
- **Splines.** acid-2's outline is the C2 periodic cubic through its points, parameterised by chord length. A program whose own periodic interpolation is a different curve builds it from the Bézier segments that `python expected/values.py --poles` prints.

## What each stage is checked against

The values are in [`expected/values.py`](expected/values.py). It is plain Python, and every number in it is worked out from the dimensions. Nothing comes from running a CAD program.

1. **It builds:** no error, and done within 300 s.
2. **Valid:** every body is a closed solid.
3. **Bodies:** the stated number.
4. **Probe points:** listed points that must be inside, or outside, the result. They catch a feature that silently goes missing, which volume alone often cannot.
5. **Volume, where one is given:**
   - **Exact:** to 1e-5 relative. It is a closed form or a high-order quadrature of the exact shape. For example, acid-9's sphere stage integrates the square cross-section intersected with the sphere's circle, height by height.
   - **Window:** a bound worked out from the shape without its smallest details, such as a round that has no closed form. The width covers what was left out: 0.05% to 2%.
   - **Change from the previous stage:** with slack of 1e-6 × the part's volume, for the program's own numerical integration.
   - **As before:** a split, a move or a mirror changes no volume, so the total must match the stage before (twice it, where a mirror doubles the body) to 2e-5 relative. That is two measurements of one shape, each to 1e-5.
   - **Spline solids:** a ±0.5% window at first, and 15% or more on the changes. Programs integrate B-spline volumes coarsely; FreeCAD 1.1.4's is 0.15% low on acid-2's outline.
   - **The thread:** the bore and at least 95% of the basic M6 × 1 groove, up to the larger groove of a tolerance class such as Fusion's 6H.
6. **New faces, in acid-5's stages 4 and 5 only.** A 0.00002 bevel takes 5e-9 of the volume, too little to measure or probe, so the faces it adds are counted: one, and at most one more at each end. A bevel run round the whole bottom loop adds eight.

The integrals too heavy for `values.py` to repeat on every import are worked out in [`expected/quadrature.py`](expected/quadrature.py), again from the dimensions alone. It needs numpy, and `python expected/quadrature.py` checks every number held in `values.py` against it. The volume and face rules are one pair of functions in `values.py` that every harness calls.

**The checks were tightened on December 23, 2026.** Before that, a missing thread, a bevel or round that did nothing, a square pin, a mirrored body in the wrong place and a shell wall of the wrong thickness could pass, and a split could fail on a program's own measuring noise. Each program's current release was run again under these checks, except any the scoreboard marks with a star. Results of older releases were made under the earlier ones.

## How each program is run

| Program | Harness | Probes |
|---|---|---|
| Claude 3D Builds | `threedbuilds/acid.py`, which writes the whole design up to each stage in Partdown and builds it from nothing with the artifact type's own command (`cli.mjs`). Validity, total volume and acid-11's collision check are the program's; bodies, single volumes and angles are read from its STEP export with Open CASCADE. acid-2's outline gets 64 points along the exact curve, because the language takes only points | Open CASCADE's solid classifier at the point, on the STEP export |
| FreeCAD | `freecad/acid.py`, inside `freecadcmd`, using only the core Part and PartDesign modules, plus the built-in Assembly workbench for acid-11; `tools/run_freecad.py` runs one process per test and enforces the time limit | `Solid.isInside` at the point |
| Fusion | `fusion/acid.py`, run inside Fusion through its local MCP server's script execution (the public Fusion API). Primitives are exact bodies in a base feature; every other step is a timeline feature (Combine, Fillet, Chamfer, Shell, Draft, Thread, Split Body, Mirror, Move, Scale, Extrude, Revolve, Loft), and acid-11 uses components, revolute joints, a motion link and Interference. Half tori are a half disc revolved. `tools/run_fusion.py` runs each stage as one script, checks it here, and exports each test as `fusion/models/<test>.f3d` on the local machine | `BRepBody.pointContainment`; a point it calls "on" (within Fusion's tolerance of a face) is decided by the 0.0002 mm cube, as for SolidCraft |
| MitCad | `mitcad/acid.py`, which starts `mitcad-cli mcp --workspace` (MitCad's headless server, no UI) once per test and sends it MitCad's native JSON commands and queries: primitives, sketches, extrude, loft, booleans, fillet, chamfer, shell, draft, thread, split, mirror, move, scale and patterns, and for acid-11 components, revolute joints, a gear motion link, Drive Joint and the interference query. `mitcad-cli run` replays such scripts too, but returns no query answers, which the picks and probes need. Picks by point are resolved with the edges, faces and measure queries | a 0.0002 mm cube at the point counts as inside when at least half of it overlaps the result (the interference query), as for SolidCraft. `acid.py --selftest` checks it on points 0.000005 mm either side of flat and curved faces |
| SolidCraft | `solidcraft/acid.py`, which runs `solidcraft-cli run` with the script up to each stage | a 0.0002 mm cube at the point counts as inside when at least half of it overlaps the result (`inspect.clearance`), which is exact for a point 0.000005 mm or more from a surface. Where SolidCraft refuses the cube itself (it refuses a 0.0002 or 0.002 mm box centred 1e6 mm from the origin), that stage uses the smallest of 0.002 and 0.02 mm it builds there, recorded as `probe_mm` |
| SOLIDWORKS | `solidworks/acid.py`, a separate Python process (pywin32) that drives the running SOLIDWORKS through its COM API with core part features, and for acid-11 an assembly with concentric, distance and gear mates, driven by an angle mate stepped through the API and checked with the core Interference Detection; `tools/run_solidworks.py` runs one process per test, enforces the time limit and restarts SOLIDWORKS after a hang | a 0.0002 mm cube at the point, intersected with a copy of each body (`IBody2.Operations2`), decides when no surface crosses it; otherwise the nearest face does: the point is inside when it lies against the face's outward normal at its closest point (`IFace2.GetClosestPointOn`), which is exact at any distance; at an edge, the cube's overlap of at least half decides. `acid.py --selftest` checks it on points 0.000005 mm either side of flat and curved faces |

A stage that cannot be built stops the test: later stages build on it. A stage that builds but fails a check is recorded, and the test goes on, but the score counts only the stages before the first failure.

## Scoring and the site

`python tools/site.py` reads `results/*.jsonl` and writes [SCOREBOARD.md](SCOREBOARD.md) and the site in `docs/`, which is published with GitHub Pages.

The site's pictures are made separately, and graded on nothing. `python tools/reference.py` sketches each test's final stage from TESTS.md as an implicit solid in numpy, with no CAD kernel, and checks the sketch's sampled volume against `expected/values.py`. Each harness, once a test passes every stage, exports the finished output as STL to `meshes/` (gitignored) and renders it with `tools/render.py`, the sketches' renderer, as `docs/img/<test>-<program version>.png`. The site shows a test's sketch beside the renders, and in the results table puts the sketch under the test's name and each render in its full-pass cell.
