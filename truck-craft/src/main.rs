//! The acid tests built with truck-craft 0.1.1 from crates.io, stage by stage.
//!
//! usage: acid-truck-craft <input.json>
//!
//! The input (written by `truck-craft/acid.py` from `expected/values.py`) names the test and
//! gives each stage's probe points, acid-2's outline Bezier segments, and acid-9's edge picks.
//! One JSON line is printed per stage with what the runner measured. A stage the kernel or this
//! runner cannot build ends the run with an `ok: false` line.
use std::f64::consts::PI;
use std::io::Write as _;
use std::time::Instant;

use serde_json::{Value, json};
use truck_craft::fillet::{FilletOptions, FilletProfile, fillet_edges_generic};
use truck_craft::meshing::prelude::*;
use truck_craft::modeling::*;
use truck_craft::solid;
use truck_craft::topology::shell::ShellCondition;

type R<T> = std::result::Result<T, String>;
type Solid = truck_craft::modeling::Solid;

const DEG: f64 = PI / 180.0;

fn check_len(what: &str, x: f64) -> R<f64> {
    if x.is_finite() && x > 0.0 {
        Ok(x)
    } else {
        Err(format!("{what} must be finite and positive"))
    }
}

fn perpendicular(axis: Vector3) -> Vector3 {
    let candidate = if axis.z.abs() < 0.9 {
        Vector3::unit_z()
    } else {
        Vector3::unit_x()
    };
    axis.cross(candidate).normalize()
}

fn block(min: [f64; 3], size: [f64; 3]) -> R<Solid> {
    for side in size {
        check_len("block size", side)?;
    }
    let bbox = BoundingBox::from_iter([
        Point3::new(min[0], min[1], min[2]),
        Point3::new(min[0] + size[0], min[1] + size[1], min[2] + size[2]),
    ]);
    Ok(primitive::cuboid(bbox))
}

fn block_center(c: [f64; 3], size: [f64; 3]) -> R<Solid> {
    block(
        [
            c[0] - size[0] / 2.0,
            c[1] - size[1] / 2.0,
            c[2] - size[2] / 2.0,
        ],
        size,
    )
}

fn cylinder(base: [f64; 3], dir: [f64; 3], r: f64, h: f64) -> R<Solid> {
    check_len("cylinder radius", r)?;
    check_len("cylinder height", h)?;
    let axis = Vector3::new(dir[0], dir[1], dir[2]);
    if axis.magnitude2() == 0.0 {
        return Err("zero cylinder axis".into());
    }
    let axis = axis.normalize();
    let o = Point3::new(base[0], base[1], base[2]);
    let start = o + perpendicular(axis) * r;
    let wire: Wire = primitive::circle(start, o, axis, 2);
    let face: Face =
        builder::try_attach_plane(&[wire]).map_err(|e| format!("cylinder base: {e}"))?;
    Ok(builder::extrude(&face, axis * h))
}

fn zcyl(base: [f64; 3], r: f64, h: f64) -> R<Solid> {
    cylinder(base, [0.0, 0.0, 1.0], r, h)
}

fn sphere(c: [f64; 3], r: f64) -> R<Solid> {
    check_len("sphere radius", r)?;
    let o = Point3::new(c[0], c[1], c[2]);
    let v = builder::vertex(Point3::new(c[0], c[1] + r, c[2]));
    let wire: Wire = builder::revolve(
        &v,
        o,
        Vector3::unit_x(),
        builder::SweepAngle::Partial(Rad(PI)),
        3,
    );
    let shell: Shell =
        builder::revolve_wire(&wire, o, Vector3::unit_y(), builder::SweepAngle::Closed, 4);
    Ok(Solid::new(vec![shell]))
}

fn cone_z(cx: f64, cy: f64, z0: f64, r0: f64, r1: f64, h: f64) -> R<Solid> {
    check_len("cone height", h)?;
    let p = |x: f64, z: f64| Point3::new(cx + x, cy, z0 + z);
    let a = builder::vertex(p(r0, 0.0));
    let b = builder::vertex(p(r1, h));
    let c = builder::vertex(p(0.0, h));
    let d = builder::vertex(p(0.0, 0.0));
    let wire: Wire = Wire::from(vec![
        builder::line(&a, &b),
        builder::line(&b, &c),
        builder::line(&c, &d),
        builder::line(&d, &a),
    ]);
    let shell: Shell = builder::revolve_wire(
        &wire,
        Point3::new(cx, cy, z0),
        Vector3::unit_z(),
        builder::SweepAngle::Closed,
        4,
    );
    let mut solid = Solid::new(vec![shell]);
    // The revolved profile orientation from this wire is inside-out; flip it to outward.
    solid.not();
    Ok(solid)
}

/// Keep z <= z0 or z >= z0 from a solid, using the kernel's explicit half-space clipper.
fn clip_z(s: &Solid, z0: f64, keep_positive_z: bool, tol: f64) -> R<Solid> {
    let m = Matrix4::from_translation(Vector3::new(0.0, 0.0, -z0));
    solid::clip_half_space_z(s, m, keep_positive_z, tol)
        .map_err(|e| format!("clip half-space z={z0}: {e}"))
}

fn tol_for(a: &Solid, b: Option<&Solid>) -> f64 {
    let mut min = [f64::INFINITY; 3];
    let mut max = [f64::NEG_INFINITY; 3];
    let iter = a
        .vertex_iter()
        .chain(b.into_iter().flat_map(|s| s.vertex_iter()));
    for p in iter.map(|v| v.point()) {
        min[0] = min[0].min(p.x);
        min[1] = min[1].min(p.y);
        min[2] = min[2].min(p.z);
        max[0] = max[0].max(p.x);
        max[1] = max[1].max(p.y);
        max[2] = max[2].max(p.z);
    }
    let diag =
        ((max[0] - min[0]).powi(2) + (max[1] - min[1]).powi(2) + (max[2] - min[2]).powi(2)).sqrt();
    (diag * 1.0e-5).clamp(1.0e-6, 0.05)
}

fn join(a: &Solid, b: &Solid) -> R<Solid> {
    solid::or(a, b, tol_for(a, Some(b))).map_err(|e| format!("union: {e}"))
}

fn cut(a: &Solid, b: &Solid) -> R<Solid> {
    solid::difference(a, b, tol_for(a, Some(b))).map_err(|e| format!("difference: {e}"))
}

fn translate(s: &Solid, by: [f64; 3]) -> Solid {
    builder::translated(s, Vector3::new(by[0], by[1], by[2]))
}

fn mirror_z(s: &Solid, z_plane: f64) -> Solid {
    let flipped = builder::scaled(s, Point3::new(0.0, 0.0, 0.0), Vector3::new(1.0, 1.0, -1.0));
    translate(&flipped, [0.0, 0.0, 2.0 * z_plane])
}

/// A half torus with z >= 0: a radial half-disc revolved a full turn about z.
fn half_torus_z(c: [f64; 3], major: f64, minor: f64) -> R<Solid> {
    check_len("half torus major", major)?;
    check_len("half torus minor", minor)?;
    let v0 = builder::vertex(Point3::new(c[0] + major + minor, c[1], c[2]));
    let v1 = builder::vertex(Point3::new(c[0] + major - minor, c[1], c[2]));
    let arc = builder::circle_arc(&v0, &v1, Point3::new(c[0] + major, c[1], c[2] + minor));
    let base = builder::line(&v1, &v0);
    let wire: Wire = Wire::from(vec![arc, base]);
    let face: Face =
        builder::try_attach_plane(&[wire]).map_err(|e| format!("half torus profile: {e}"))?;
    let mut solid: Solid = builder::revolve(
        &face,
        Point3::new(c[0], c[1], c[2]),
        Vector3::unit_z(),
        builder::SweepAngle::Closed,
        4,
    );
    solid.not();
    Ok(solid)
}

fn sample_edge(edge: &Edge) -> Vec<Point3> {
    let curve = edge.curve();
    let (t0, t1) = curve.range_tuple();
    (0..=8)
        .map(|i| curve.subs(t0 + (t1 - t0) * i as f64 / 8.0))
        .collect()
}

fn point_seg_dist(p: Point3, a: Point3, b: Point3) -> f64 {
    let ab = b - a;
    let denom = ab.dot(ab);
    let t = if denom > 0.0 {
        ((p - a).dot(ab) / denom).clamp(0.0, 1.0)
    } else {
        0.0
    };
    let q = a + ab * t;
    (p - q).magnitude()
}

fn unique_edges_for_points(solid: &Solid, pts: &[[f64; 3]], pick: f64) -> Vec<Edge> {
    let mut seen = std::collections::HashSet::new();
    let mut out = Vec::new();
    for edge in solid.edge_iter() {
        if !seen.insert(edge.id()) {
            continue;
        }
        let samples = sample_edge(&edge);
        let hit = pts.iter().any(|p| {
            let p = Point3::new(p[0], p[1], p[2]);
            samples
                .windows(2)
                .any(|w| point_seg_dist(p, w[0], w[1]) <= pick)
        });
        if hit {
            out.push(edge);
        }
    }
    out
}

fn unique_edges_in_plane(solid: &Solid, axis: usize, value: f64, tol: f64) -> Vec<Edge> {
    let mut seen = std::collections::HashSet::new();
    let mut out = Vec::new();
    for edge in solid.edge_iter() {
        if !seen.insert(edge.id()) {
            continue;
        }
        let samples = sample_edge(&edge);
        let coord = |p: Point3| match axis {
            0 => p.x,
            1 => p.y,
            _ => p.z,
        };
        if samples.iter().all(|&p| (coord(p) - value).abs() <= tol) {
            out.push(edge);
        }
    }
    out
}

fn blend_selected(solid: &Solid, edges: Vec<Edge>, size: f64, profile: FilletProfile) -> R<Solid> {
    if edges.is_empty() {
        return Err("no matching edges for blend".into());
    }
    let mut shells = solid.clone().into_boundaries();
    if shells.len() != 1 {
        return Err(format!("blend expected one shell, found {}", shells.len()));
    }
    let options = FilletOptions::constant(size).with_profile(profile);
    fillet_edges_generic(&mut shells[0], &edges, Some(&options))
        .map_err(|e| format!("blend ({size}): {e}"))?;
    Solid::try_new(shells).map_err(|e| format!("blend output solid: {e}"))
}

fn round_points(solid: &Solid, pts: &[[f64; 3]], radius: f64, pick: f64) -> R<Solid> {
    let edges = unique_edges_for_points(solid, pts, pick);
    blend_selected(solid, edges, radius, FilletProfile::Round)
}

fn round_plane(solid: &Solid, axis: usize, value: f64, radius: f64, tol: f64) -> R<Solid> {
    let edges = unique_edges_in_plane(solid, axis, value, tol);
    blend_selected(solid, edges, radius, FilletProfile::Round)
}

fn chamfer_points(solid: &Solid, pts: &[[f64; 3]], dist: f64, pick: f64) -> R<Solid> {
    let edges = unique_edges_for_points(solid, pts, pick);
    blend_selected(solid, edges, dist, FilletProfile::Chamfer)
}

fn face_in_plane(solid: &Solid, axis: usize, value: f64, tol: f64) -> R<FaceId> {
    let shell = solid
        .boundaries()
        .first()
        .ok_or_else(|| "solid has no shell".to_owned())?;
    for face in shell.face_iter() {
        let pts: Vec<Point3> = face.vertex_iter().map(|v| v.point()).collect();
        if !pts.is_empty()
            && pts.iter().all(|p| {
                let c = match axis {
                    0 => p.x,
                    1 => p.y,
                    _ => p.z,
                };
                (c - value).abs() <= tol
            })
        {
            return Ok(face.id());
        }
    }
    Err(format!("no face lies in coordinate {value} on axis {axis}"))
}

fn shell_open(solid: &Solid, axis: usize, value: f64, thickness: f64) -> R<Solid> {
    let tol = 1.0e-5 * bbox_diag(solid);
    let face = face_in_plane(solid, axis, value, tol.max(1.0e-6))?;
    truck_craft::shell_solid(solid, &[face], thickness).map_err(|e| format!("shell: {e}"))
}

// ------------------------------------------------------------------ model and input
struct Model {
    parts: Vec<(String, Solid)>,
}

impl Model {
    fn new() -> Self {
        Model { parts: Vec::new() }
    }
    fn add(&mut self, name: &str, b: Solid) {
        self.parts.push((name.to_owned(), b));
    }
    fn take(&mut self, name: &str) -> R<(usize, Solid)> {
        let i = self
            .parts
            .iter()
            .position(|(n, _)| n == name)
            .ok_or_else(|| format!("no body called {name}"))?;
        Ok((i, self.parts.remove(i).1))
    }
    fn put(&mut self, at: usize, name: &str, b: Solid) {
        self.parts
            .insert(at.min(self.parts.len()), (name.to_owned(), b));
    }
    fn get(&self, name: &str) -> R<&Solid> {
        self.parts
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, b)| b)
            .ok_or_else(|| format!("no body called {name}"))
    }
    fn transform_one(&mut self, name: &str, f: impl FnOnce(&Solid) -> Solid) -> R<()> {
        let (i, b) = self.take(name)?;
        let b = f(&b);
        self.put(i, name, b);
        Ok(())
    }
}

fn polar(r: f64, deg: f64, z: f64) -> [f64; 3] {
    [r * (deg * DEG).cos(), r * (deg * DEG).sin(), z]
}

struct Input {
    test: String,
    probes: Vec<Vec<[f64; 3]>>,
    spline: Vec<[[f64; 2]; 4]>,
}

fn p3(v: &Value) -> [f64; 3] {
    let f = |i: usize| v.get(i).and_then(Value::as_f64).unwrap_or(f64::NAN);
    [f(0), f(1), f(2)]
}

fn p2(v: &Value) -> [f64; 2] {
    let f = |i: usize| v.get(i).and_then(Value::as_f64).unwrap_or(f64::NAN);
    [f(0), f(1)]
}

fn read_input(path: &str) -> R<Input> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    let v: Value = serde_json::from_str(&text).map_err(|e| format!("{path}: {e}"))?;
    let arr = |k: &str| {
        v.get(k)
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default()
    };
    let probes = arr("probes")
        .iter()
        .map(|s| {
            s.as_array()
                .map(|a| a.iter().map(p3).collect())
                .unwrap_or_default()
        })
        .collect();
    let spline = arr("spline")
        .iter()
        .map(|seg| {
            let mut out = [[0.0; 2]; 4];
            if let Some(a) = seg.as_array() {
                for (j, o) in out.iter_mut().enumerate() {
                    if let Some(p) = a.get(j) {
                        *o = p2(p);
                    }
                }
            }
            out
        })
        .collect();
    Ok(Input {
        test: v
            .get("test")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        probes,
        spline,
    })
}

// ------------------------------------------------------------------ measurement
fn bbox_extents(solid: &Solid) -> [f64; 3] {
    let mut min = [f64::INFINITY; 3];
    let mut max = [f64::NEG_INFINITY; 3];
    for p in solid.vertex_iter().map(|v| v.point()) {
        min[0] = min[0].min(p.x);
        min[1] = min[1].min(p.y);
        min[2] = min[2].min(p.z);
        max[0] = max[0].max(p.x);
        max[1] = max[1].max(p.y);
        max[2] = max[2].max(p.z);
    }
    [max[0] - min[0], max[1] - min[1], max[2] - min[2]]
}

fn bbox_diag(solid: &Solid) -> f64 {
    let e = bbox_extents(solid);
    (e[0] * e[0] + e[1] * e[1] + e[2] * e[2]).sqrt()
}

fn stage_tol(test: &str) -> f64 {
    match test {
        "acid-1" => 2.0e-5,
        "acid-2" => 5.0e-4,
        "acid-3" => 1.0e-4,
        "acid-4" => 1.0e-4,
        "acid-5" => 5.0e-5,
        "acid-6" => 5.0e-4,
        "acid-7" => 1.0e-4,
        "acid-8" => 3.0e-4,
        "acid-9" => 1.0e-4,
        "acid-10" => 1.0e-4,
        "acid-11" => 1.0e-4,
        _ => 1.0e-4,
    }
}

struct MeshData {
    positions: Vec<Point3>,
    tris: Vec<[usize; 3]>,
    volume: f64,
}

fn mesh_of(solid: &Solid, tol: f64) -> R<MeshData> {
    let mesh = solid.triangulation(tol).to_polygon();
    let positions = mesh.positions().to_vec();
    let mut tris = Vec::new();
    let mut volume = 0.0;
    for tri in mesh.faces().triangle_iter() {
        let ids = [tri[0].pos, tri[1].pos, tri[2].pos];
        let [a, b, c] = ids.map(|i| positions[i]);
        volume += a.to_vec().dot((b - a).cross(c - a)) / 6.0;
        tris.push(ids);
    }
    Ok(MeshData {
        positions,
        tris,
        volume: volume.abs(),
    })
}

fn point_inside(m: &MeshData, p: [f64; 3]) -> bool {
    let p = Point3::new(p[0], p[1], p[2]);
    let mut sum = 0.0f64;
    for tri in &m.tris {
        let a = m.positions[tri[0]] - p;
        let b = m.positions[tri[1]] - p;
        let c = m.positions[tri[2]] - p;
        let la = a.magnitude();
        let lb = b.magnitude();
        let lc = c.magnitude();
        if la == 0.0 || lb == 0.0 || lc == 0.0 {
            return true;
        }
        let num = a.dot(b.cross(c));
        let den = la * lb * lc + a.dot(b) * lc + b.dot(c) * la + c.dot(a) * lb;
        sum += 2.0 * num.atan2(den);
    }
    sum.abs() > 2.0 * PI
}

fn measure(m: &Model, probes: &[[f64; 3]], tol: f64) -> Value {
    let mut bodies = 0usize;
    let mut closed = true;
    let mut valid = true;
    let mut volume = 0.0;
    let mut volumes = Vec::new();
    let mut notes = Vec::new();
    let mut meshes = Vec::new();
    for (name, b) in &m.parts {
        bodies += 1;
        let is_closed = !b.is_empty()
            && b.boundaries()
                .iter()
                .all(|s| s.shell_condition() == ShellCondition::Closed);
        if !is_closed {
            closed = false;
            notes.push(format!("{name}: not a closed solid"));
        }
        if !b.is_geometric_consistent() {
            valid = false;
            notes.push(format!("{name}: is_geometric_consistent failed"));
        }
        match mesh_of(b, tol) {
            Ok(mesh) => {
                volume += mesh.volume;
                volumes.push(mesh.volume);
                meshes.push(mesh);
            }
            Err(e) => {
                notes.push(format!("{name}: tessellation failed: {e}"));
                volumes.push(f64::NAN);
                meshes.push(MeshData {
                    positions: Vec::new(),
                    tris: Vec::new(),
                    volume: f64::NAN,
                });
            }
        }
    }
    let classes: Vec<String> = probes
        .iter()
        .map(|p| {
            if meshes.iter().any(|mesh| point_inside(mesh, *p)) {
                "inside".to_owned()
            } else {
                "outside".to_owned()
            }
        })
        .collect();
    json!({
        "bodies": bodies,
        "closed": closed,
        "check_valid": valid,
        "volume_mm3": volume,
        "solid_volumes": volumes,
        "names": m.parts.iter().map(|(n, _)| n.clone()).collect::<Vec<_>>(),
        "probes": classes,
        "notes": notes,
    })
}

// ------------------------------------------------------------------ tests
type Stage<'a> = Box<dyn Fn(&mut Model) -> R<Option<String>> + 'a>;

fn st<'a>(f: impl Fn(&mut Model) -> R<Option<String>> + 'a) -> Stage<'a> {
    Box::new(f)
}

fn acid1<'a>() -> Vec<Stage<'a>> {
    let bxp = (30.0f64 * 30.0 - 0.95001 * 0.95001).sqrt();
    vec![
        st(|m| {
            m.add("Part", half_torus_z([0.0; 3], 30.0, 8.0)?);
            Ok(None)
        }),
        st(move |m| {
            let boss = cylinder([bxp, 0.95001, 0.0], [0.0, 0.0, -1.0], 0.95, 1.9)?;
            let part = m.get("Part")?;
            let joined = join(part, &boss)?;
            m.transform_one("Part", |_| joined.clone())?;
            Ok(None)
        }),
        st(|m| {
            let notch = zcyl([0.0, 38.0, -1.0], 0.7, 4.0)?;
            let part = m.get("Part")?;
            let cutted = cut(part, &notch)?;
            m.transform_one("Part", |_| cutted.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let rounded = round_points(
                part,
                &[[-38.0, 0.0, 0.0], [0.0, 37.3, 0.0], [-22.0, 0.0, 0.0]],
                0.8,
                0.05,
            )?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(move |m| {
            let part = m.get("Part")?;
            let tol = 1.0e-5 * bbox_diag(part);
            let face = face_in_plane(part, 0, bxp, tol * 2.0 + 1e-2)?;
            let shelled =
                truck_craft::shell_solid(part, &[face], 0.6).map_err(|e| format!("shell: {e}"))?;
            m.transform_one("Part", |_| shelled.clone())?;
            Ok(None)
        }),
        st(|m| {
            for k in 0..12 {
                let hole = zcyl(polar(30.0, 15.0 + 30.0 * k as f64, -20.0), 0.5, 40.0)?;
                let part = m.get("Part")?;
                let cutted = cut(part, &hole)?;
                m.transform_one("Part", |_| cutted.clone())?;
            }
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let tol = 1.0e-5 * bbox_diag(part);
            let upper = clip_z(part, 4.0, true, tol)?;
            let lower = clip_z(part, 4.0, false, tol)?;
            m.transform_one("Part", |_| lower.clone())?;
            m.add("Part upper", upper);
            Ok(None)
        }),
        st(|m| {
            for (_, b) in &mut m.parts {
                *b = translate(b, [10000.0, 0.0, 0.0]);
            }
            Ok(None)
        }),
    ]
}

fn outline_solid(segments: &[[[f64; 2]; 4]], height: f64) -> R<Solid> {
    if segments.len() < 3 {
        return Err("acid-2 outline missing".into());
    }
    let verts: Vec<Vertex> = segments
        .iter()
        .map(|s| builder::vertex(Point3::new(s[0][0], s[0][1], 0.0)))
        .collect();
    let mut edges = Vec::new();
    for (i, seg) in segments.iter().enumerate() {
        let v0 = &verts[i];
        let v1 = &verts[(i + 1) % segments.len()];
        let p1 = Point3::new(seg[1][0], seg[1][1], 0.0);
        let p2 = Point3::new(seg[2][0], seg[2][1], 0.0);
        edges.push(builder::bezier(v0, v1, vec![p1, p2]));
    }
    let wire: Wire = Wire::from(edges);
    profile::solid_from_planar_profile(vec![wire], Vector3::new(0.0, 0.0, height))
        .map_err(|e| format!("acid-2 extrusion: {e}"))
}

fn acid2<'a>(inp: &'a Input) -> Vec<Stage<'a>> {
    let bosses = [[-30.0, -12.0], [30.0, -12.0], [-30.0, 12.0], [30.0, 12.0]];
    vec![
        st(move |m| {
            m.add("Part", outline_solid(&inp.spline, 25.0)?);
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let rounded = round_plane(part, 2, 25.0, 3.0, 1.0e-4)?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(move |m| {
            for [x, y] in bosses {
                let boss = zcyl([x, y, 25.0], 3.0, 10.0)?;
                let part = m.get("Part")?;
                let joined = join(part, &boss)?;
                m.transform_one("Part", |_| joined.clone())?;
            }
            Ok(None)
        }),
        st(|_m| Err("truck-craft 0.1.1 runner has no face-draft operation".into())),
        st(|_m| Err("shell stage not reached".into())),
        st(|_m| Err("hole stage not reached".into())),
        st(|_m| Err("mirror stage not reached".into())),
        st(|_m| Err("bar stage not reached".into())),
    ]
}

fn acid3<'a>() -> Vec<Stage<'a>> {
    vec![
        st(|m| {
            m.add("Part", block([0.0; 3], [80.0, 60.0, 30.0])?);
            Ok(None)
        }),
        st(|m| {
            for i in 0..3 {
                for j in 0..2 {
                    let c = [20.0 + 20.0 * i as f64, 20.0 + 20.0 * j as f64, 31.0];
                    let pad = block_center(c, [3.0, 3.0, 2.0])?;
                    let part = m.get("Part")?;
                    let joined = join(part, &pad)?;
                    m.transform_one("Part", |_| joined.clone())?;
                }
            }
            Ok(None)
        }),
        st(|_m| Err("modeled M6x1 helical thread sweep is not implemented by this runner".into())),
        st(|_m| Err("hole pattern stage not reached".into())),
        st(|_m| Err("notch stage not reached".into())),
        st(|_m| Err("shell stage not reached".into())),
        st(|_m| Err("round stage not reached".into())),
    ]
}

fn acid4<'a>() -> Vec<Stage<'a>> {
    let mids = {
        let mut v = Vec::new();
        for a in [-20.0, 20.0] {
            for b in [-20.0, 20.0] {
                v.push([a, b, 0.0]);
                v.push([a, 0.0, b]);
                v.push([0.0, a, b]);
            }
        }
        v
    };
    vec![
        st(|m| {
            m.add("Part", block([-20.0; 3], [40.0; 3])?);
            Ok(None)
        }),
        st(|m| {
            for (base, dir) in [
                ([-21.0, 0.0, 0.0], [1.0, 0.0, 0.0]),
                ([0.0, -21.0, 0.0], [0.0, 1.0, 0.0]),
                ([0.0, 0.0, -21.0], [0.0, 0.0, 1.0]),
            ] {
                let tool = cylinder(base, dir, 9.0, 42.0)?;
                let part = m.get("Part")?;
                let c = cut(part, &tool)?;
                m.transform_one("Part", |_| c.clone())?;
            }
            Ok(None)
        }),
        st(|m| {
            for yy in [-10.0, 10.0] {
                let tool = cylinder([-21.0, yy, 0.0], [1.0, 0.0, 0.0], 4.0, 42.0)?;
                let part = m.get("Part")?;
                let c = cut(part, &tool)?;
                m.transform_one("Part", |_| c.clone())?;
            }
            for xx in [-10.0, 10.0] {
                let tool = cylinder([xx, -21.0, 1.0e-5], [0.0, 1.0, 0.0], 4.0, 42.0)?;
                let part = m.get("Part")?;
                let c = cut(part, &tool)?;
                m.transform_one("Part", |_| c.clone())?;
            }
            Ok(None)
        }),
        st(|m| {
            let a = zcyl([26.0, 0.0, -30.0], 5.0, 60.0)?;
            let b = zcyl([35.99999, 0.0, -30.0], 5.0, 60.0)?;
            m.add("Cyl", join(&a, &b)?);
            Ok(None)
        }),
        st(|m| {
            let ball = sphere([26.0, 0.0, 34.99999], 5.0)?;
            let cyl = m.get("Cyl")?;
            let joined = join(cyl, &ball)?;
            m.transform_one("Cyl", |_| joined.clone())?;
            Ok(None)
        }),
        st(move |m| {
            let part = m.get("Part")?;
            let rounded = round_points(part, &mids, 2.0, 0.05)?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
    ]
}

fn acid5<'a>() -> Vec<Stage<'a>> {
    let vertical = [
        [1000.0, 1000.0, 1005.0],
        [1030.0, 1000.0, 1005.0],
        [1000.0, 1020.0, 1005.0],
        [1030.0, 1020.0, 1005.0],
    ];
    vec![
        st(|m| {
            m.add("Part", block([1000.0; 3], [30.0, 20.0, 10.0])?);
            Ok(None)
        }),
        st(move |m| {
            let part = m.get("Part")?;
            let rounded = round_points(part, &vertical, 1.3, 0.5)?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let rounded = round_plane(part, 2, 1010.0, 1.29, 0.2)?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let c = chamfer_points(part, &[[1015.0, 1000.0, 1000.0]], 0.00002, 0.05)?;
            m.transform_one("Part", |_| c.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let r = round_points(part, &[[1000.0, 1010.0, 1000.0]], 0.000025, 0.05)?;
            m.transform_one("Part", |_| r.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let s = shell_open(part, 2, 1000.0, 0.4)?;
            m.transform_one("Part", |_| s.clone())?;
            Ok(None)
        }),
    ]
}

fn acid6<'a>() -> Vec<Stage<'a>> {
    let z0 = 499.99975;
    let r_top = 0.5 - 1000.0 * (0.02 * DEG).tan();
    vec![
        st(move |m| {
            let ball = sphere([0.0; 3], 500.0)?;
            let part = clip_z(&ball, z0, false, 1.0e-5)?;
            m.add("Part", part);
            Ok(None)
        }),
        st(move |m| {
            let pin = zcyl([0.0, 0.0, z0], 0.06, 0.12)?;
            let part = m.get("Part")?;
            let j = join(part, &pin)?;
            m.transform_one("Part", |_| j.clone())?;
            Ok(None)
        }),
        st(move |m| {
            let ring = half_torus_z([0.0; 3], 500.0, 0.5)?;
            m.add("Ring", translate(&ring, [0.0, 0.0, 600.0]));
            Ok(None)
        }),
        st(|_m| {
            Err("closed-void shell is not supported by truck-craft 0.1.1 runner (shell_solid requires an open face)".into())
        }),
        st(move |m| {
            let needle = cone_z(0.0, 0.0, -1600.0, 0.5, r_top, 1000.0)?;
            m.add("Needle", needle);
            Ok(None)
        }),
        st(|m| {
            let rod = zcyl([0.0, 0.0, -600.0], 0.4, 200.0)?;
            let part = m.get("Part")?;
            let j = join(part, &rod)?;
            m.transform_one("Part", |_| j.clone())?;
            let (_, needle) = m.take("Needle")?;
            let part = m.get("Part")?;
            let j = join(part, &needle)?;
            m.transform_one("Part", |_| j.clone())?;
            Ok(None)
        }),
    ]
}

fn acid7<'a>() -> Vec<Stage<'a>> {
    let r18_top = 100.0 - 200.0 * (18.0 * DEG).tan();
    let original = 100.0 - 200.0 * (60.0 / 200.0); // 40
    vec![
        st(move |m| {
            m.add("Part", cone_z(0.0, 0.0, 0.0, 100.0, original, 200.0)?);
            Ok(None)
        }),
        st(|m| {
            for k in 0..6 {
                let hole = zcyl(polar(32.0, 60.0 * k as f64, 150.0), 5.0, 51.0)?;
                let part = m.get("Part")?;
                let c = cut(part, &hole)?;
                m.transform_one("Part", |_| c.clone())?;
            }
            Ok(None)
        }),
        st(move |m| {
            // Drafting the conical side to 18 degrees from the neutral bottom plane is the
            // frustum with bottom radius 100 and top radius 100 - 200 tan(18 deg). The six
            // holes are cut again from that drafted solid.
            let drafted = cone_z(0.0, 0.0, 0.0, 100.0, r18_top, 200.0)?;
            let mut solid = drafted;
            for k in 0..6 {
                let hole = zcyl(polar(32.0, 60.0 * k as f64, 150.0), 5.0, 51.0)?;
                solid = cut(&solid, &hole)?;
            }
            m.transform_one("Part", |_| solid.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let rim = 100.0 - 200.0 * (18.0 * DEG).tan();
            let rounded = round_plane(part, 2, 200.0, 0.5, 0.2)?;
            let _ = rim;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(|m| {
            let pocket = zcyl([0.0, 0.0, -1.0], 60.0, 81.0)?;
            let part = m.get("Part")?;
            let c = cut(part, &pocket)?;
            m.transform_one("Part", |_| c.clone())?;
            Ok(None)
        }),
        st(|m| {
            let part = m.get("Part")?;
            let s = shell_open(part, 2, 0.0, 2.0)?;
            m.transform_one("Part", |_| s.clone())?;
            Ok(None)
        }),
    ]
}

fn hole_ring(z: f64) -> R<Vec<Solid>> {
    (0..24)
        .map(|k| {
            let a = 15.0 * k as f64 * DEG;
            cylinder(
                [50.0 * a.cos(), 50.0 * a.sin(), z],
                [-a.cos(), -a.sin(), 0.0],
                3.0,
                20.0,
            )
        })
        .collect()
}

fn acid8<'a>() -> Vec<Stage<'a>> {
    vec![
        st(|m| {
            m.add("Part", zcyl([0.0; 3], 50.0, 120.0)?);
            Ok(None)
        }),
        st(|m| {
            for tool in hole_ring(20.0)? {
                let part = m.get("Part")?;
                let c = cut(part, &tool)?;
                m.transform_one("Part", |_| c.clone())?;
            }
            Ok(None)
        }),
        st(|m| {
            for k in 1..5 {
                for tool in hole_ring(20.0 + 20.0 * k as f64)? {
                    let part = m.get("Part")?;
                    let c = cut(part, &tool)?;
                    m.transform_one("Part", |_| c.clone())?;
                }
            }
            Ok(None)
        }),
        st(|m| {
            for k in 0..7 {
                let boss = zcyl(polar(30.0, 15.0 * k as f64, 120.0), 2.0, 3.0)?;
                let part = m.get("Part")?;
                let j = join(part, &boss)?;
                m.transform_one("Part", |_| j.clone())?;
            }
            Ok(None)
        }),
        st(|_m| {
            Err("closed-void shell is not supported by truck-craft 0.1.1 runner (shell_solid requires an open face)".into())
        }),
        st(|m| {
            let part = m.get("Part")?;
            let tol = 1.0e-5 * bbox_diag(part);
            let above = clip_z(part, 61.0, true, tol)?;
            let below = clip_z(part, 61.0, false, tol)?;
            m.transform_one("Part", |_| below.clone())?;
            m.add("Part upper", above);
            Ok(None)
        }),
        st(|m| {
            let upper = m.get("Part upper")?.clone();
            m.add("Part mirrored", mirror_z(&upper, 140.0));
            Ok(None)
        }),
    ]
}

fn acid9<'a>() -> Vec<Stage<'a>> {
    vec![
        st(|_m| {
            Err(
                "ruled loft between two rotated square wires is not implemented by this runner"
                    .into(),
            )
        }),
        st(|_m| Err("bore stage not reached".into())),
        st(|_m| Err("sphere intersection stage not reached".into())),
        st(|_m| Err("round stage not reached".into())),
        st(|_m| Err("shell stage not reached".into())),
        st(|_m| Err("split stage not reached".into())),
    ]
}

fn acid10<'a>() -> Vec<Stage<'a>> {
    let vertical = [
        [0.0, 0.0, 25.0],
        [50.0, 0.0, 25.0],
        [0.0, 50.0, 25.0],
        [50.0, 50.0, 25.0],
    ];
    vec![
        st(|m| {
            m.add("Part", block([0.0; 3], [50.0; 3])?);
            Ok(None)
        }),
        st(|m| {
            let tool = cylinder([0.0, 25.0, 59.99998], [1.0, 0.0, 0.0], 10.0, 50.0)?;
            let part = m.get("Part")?;
            let j = join(part, &tool)?;
            m.transform_one("Part", |_| j.clone())?;
            Ok(None)
        }),
        st(|m| {
            let tool = sphere([64.99998, 25.0, 25.0], 15.0)?;
            let part = m.get("Part")?;
            let j = join(part, &tool)?;
            m.transform_one("Part", |_| j.clone())?;
            Ok(None)
        }),
        st(|m| {
            let tool = block([20.0, -1.0, -1.0], [10.0, 1.00002, 52.0])?;
            let part = m.get("Part")?;
            let c = cut(part, &tool)?;
            m.transform_one("Part", |_| c.clone())?;
            Ok(None)
        }),
        st(move |m| {
            let part = m.get("Part")?;
            let rounded = round_points(part, &vertical, 5.0, 0.5)?;
            m.transform_one("Part", |_| rounded.clone())?;
            Ok(None)
        }),
        st(|m| {
            for (_, b) in &mut m.parts {
                *b = translate(b, [1.0e6, 1.0e6, 0.0]);
            }
            Ok(None)
        }),
    ]
}

fn acid1_part(n: usize) -> R<Solid> {
    let mut m = Model::new();
    for (i, s) in acid1().iter().enumerate() {
        if i >= n {
            break;
        }
        s(&mut m)?;
    }
    Ok(m.take("Part")?.1)
}

fn acid11<'a>(_inp: &'a Input) -> Vec<Stage<'a>> {
    vec![
        st(|m| {
            let mut base = block([-80.0, -50.0, 0.0], [160.0, 100.0, 10.0])?;
            for x in [-40.0, 13.5] {
                let pin = zcyl([x, 0.0, 10.0], 3.0, 2.0)?;
                base = join(&base, &pin)?;
            }
            m.add("Base", base);
            Ok(None)
        }),
        st(|m| {
            let ring = acid1_part(3)?;
            m.add("Ring", translate(&ring, [-40.0, 0.0, 30.0]));
            Ok(Some(
                "placed by its move; the revolute joint is the app's assembly, not run".to_owned(),
            ))
        }),
        st(|_m| {
            Err("acid-11 cam requires acid-2 stage 3, which this runner does not reach".into())
        }),
    ]
}

fn stages_for<'a>(inp: &'a Input) -> R<Vec<Stage<'a>>> {
    Ok(match inp.test.as_str() {
        "acid-1" => acid1(),
        "acid-2" => acid2(inp),
        "acid-3" => acid3(),
        "acid-4" => acid4(),
        "acid-5" => acid5(),
        "acid-6" => acid6(),
        "acid-7" => acid7(),
        "acid-8" => acid8(),
        "acid-9" => acid9(),
        "acid-10" => acid10(),
        "acid-11" => acid11(inp),
        t => return Err(format!("unknown test {t}")),
    })
}

fn emit(v: &Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{v}");
    let _ = out.flush();
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(String::as_str) == Some("--version") {
        println!("truck-craft 0.1.1 (crates.io, acid-truck-craft runner)");
        return;
    }
    let Some(path) = args.get(1) else {
        eprintln!("usage: acid-truck-craft <input.json>");
        std::process::exit(2);
    };
    let inp = match read_input(path) {
        Ok(i) => i,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let stages = match stages_for(&inp) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let mut m = Model::new();
    let n_built = stages.len();
    for (i, stage) in stages.iter().enumerate() {
        let n = i + 1;
        let t0 = Instant::now();
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| stage(&mut m)));
        let secs = t0.elapsed().as_secs_f64();
        match r {
            Ok(Ok(note)) => {
                let t1 = Instant::now();
                let probes = inp.probes.get(i).map_or(&[][..], Vec::as_slice);
                let meas = measure(&m, probes, stage_tol(&inp.test));
                emit(&json!({"stage": n, "ok": true, "seconds": secs,
                             "measure_seconds": t1.elapsed().as_secs_f64(),
                             "measured": meas, "note": note}));
            }
            Ok(Err(e)) => {
                emit(&json!({"stage": n, "ok": false, "seconds": secs, "error": e}));
                return;
            }
            Err(_) => {
                emit(&json!({"stage": n, "ok": false, "seconds": secs,
                             "error": "truck-craft panicked while building this stage"}));
                return;
            }
        }
    }
    if inp.test == "acid-11" {
        for (offset, why) in [
            (
                1usize,
                "the gear is an assembly constraint; this runner has no assembly solver",
            ),
            (
                2usize,
                "the driven motion is the app's assembly solver; this runner has none",
            ),
            (3usize, "interference check not implemented by this runner"),
        ] {
            emit(&json!({"stage": n_built + offset, "not_run": why}));
        }
    }
}
