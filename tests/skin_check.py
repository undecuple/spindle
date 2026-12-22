"""A two-joint skin, checked against an independent scalar reference: through the glTF export and through Godot's
import (standard library only).

The rig is synthetic and fixed: a parent joint, "upper", translated away from the origin, and a child, "lower",
rotated 90 degrees about Z, with vertices weighted wholly to each joint and one at 50/50. One clip, "bend", keys a
bind pose, a midpoint pose and an endpoint pose on both joints. Positions are in the scene's own axes (Y-up), which
the glTF export keeps, so the reference and the export are compared without any conversion.

Two independent descriptions of the same skin meet here:
- the scalar reference (reference_positions): the rig as rigid transforms, a rotation quaternion and a translation,
  composed and applied with plain vector math. It reads only the rig below, never the code under test;
- a view of the skin as something else stored it: gltf_view() reads an exported glTF (joints, inverseBindMatrices,
  JOINTS_0 and WEIGHTS_0, the node tree, the clip's keys) with 4x4 matrices; godot_view() reads what
  tests/godot_check.gd reports about Godot's import (Skeleton3D rests and parents, Skin binds, the mesh arrays and
  the posed vertex positions Godot's skeleton gives).

check(view) runs the guards in three stages and stops at the first stage that fails, so nothing animates a skin
whose structure or bind is wrong, and a pose that happens to look right can never pass a failed invariant:
1. structure: binding (the skin's joints are the rig's bones, under the skinned mesh's own armature, at the rig's
   rest origins), parent-order (each joint's parent is the rig's parent and comes earlier in the joint list),
   joint-range (every joint index names a joint), weight-sum (every vertex's weights are non-negative and sum to 1),
   palette (each vertex is a rig vertex and its weights name the rig's bones in the rig's proportions);
2. bind: inverse-bind (in the mesh's space, each joint's rest transform times its inverse bind matrix is the
   identity);
3. pose: the posed vertex positions at each sampled pose match the scalar reference.

Poses are sampled at the clip's own keys, never between them and never through an importer's baked clip (Godot's
default import bakes clips at 30 Hz, which is a separate matter): this check makes no claim about clips beyond the
three sampled poses.

TOLERANCE, the largest absolute error allowed in a matrix element or a coordinate, is experimental. Godot stores
skin weights as 16-bit fractions, so its view also allows WEIGHT_STEP per influence in weights and their sums, and
that much of each posed position's length.
"""
import json
import math
import struct

TOLERANCE = 1e-5     # experimental: largest absolute error in a matrix element, a coordinate or a weight
WEIGHT_STEP = 1 / 65535  # Godot keeps skin weights as 16-bit fractions
KEY_TIME = 1e-4      # seconds: a sampled pose must sit on a key this close (glTF keeps times as 32-bit floats)

MESH = "strip"
ARMATURE = "rig"
CLIP = "bend"
FPS = 30
STAGES = (("structure", ("binding", "parent-order", "joint-range", "weight-sum", "palette")),
          ("bind", ("inverse-bind",)),
          ("pose", ("pose",)))


# The scalar reference: rigid transforms as (rotation quaternion (w, x, y, z), translation).

def q_axis(axis, degrees):
    h = math.radians(degrees) / 2
    return (math.cos(h),) + tuple(a * math.sin(h) for a in axis)


def q_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


def q_conj(q):
    return (q[0], -q[1], -q[2], -q[3])


def q_rotate(q, v):
    """v rotated by the unit quaternion q: v + 2w(u x v) + 2u x (u x v), u = (x, y, z)."""
    w, u = q[0], q[1:]

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    c = cross(u, v)
    cc = cross(u, c)
    return tuple(v[i] + 2 * w * c[i] + 2 * cc[i] for i in range(3))


def rt_compose(a, b):
    """a after b: x -> a(b(x))."""
    return (q_mul(a[0], b[0]), tuple(a[1][i] + q_rotate(a[0], b[1])[i] for i in range(3)))


def rt_inverse(a):
    q = q_conj(a[0])
    return (q, tuple(-x for x in q_rotate(q, a[1])))


def rt_apply(a, v):
    r = q_rotate(a[0], v)
    return tuple(r[i] + a[1][i] for i in range(3))


IDENTITY_Q = (1.0, 0.0, 0.0, 0.0)
X, Z = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)

# The rig: each bone's rest in armature space (source axes), its parent and its vertices.
BONES = [
    {"name": "upper", "parent": None, "rest": (IDENTITY_Q, (1.0, 0.5, -0.25))},
    {"name": "lower", "parent": 0, "rest": (q_axis(Z, 90), (1.0, 1.5, -0.25))},
]
VERTICES = [  # (position, {bone: weight})
    ((0.9, 0.6, -0.35), {"upper": 1.0}),
    ((1.1, 0.6, -0.15), {"upper": 1.0}),
    ((1.1, 0.9, -0.35), {"upper": 1.0}),
    ((0.9, 1.5, -0.15), {"upper": 0.5, "lower": 0.5}),
    ((0.5, 1.6, -0.35), {"lower": 1.0}),
    ((0.5, 1.4, -0.15), {"lower": 1.0}),
    ((0.2, 1.6, -0.15), {"lower": 1.0}),
]
FACES = [[0, 1, 2], [1, 3, 2], [2, 3, 4], [3, 5, 4], [4, 5, 6]]
# The sampled poses: a key frame of the clip and each bone's rotation in its own rest frame. The midpoint is the
# clip's middle key, deliberately not halfway between the others.
POSES = [
    ("bind", 0, {"upper": IDENTITY_Q, "lower": IDENTITY_Q}),
    ("mid", 15, {"upper": q_axis(X, 25), "lower": q_axis(Z, 40)}),
    ("end", 30, {"upper": q_axis(X, 60), "lower": q_axis(Z, 90)}),
]
POSE_TIMES = {name: frame / FPS for name, frame, _ in POSES}


def rt_matrix(rt):
    """A rigid transform as a row-major 4x4 matrix, the scene format's bone matrix."""
    w, x, y, z = rt[0]
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
         [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
         [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]]
    return [r[0] + [rt[1][0]], r[1] + [rt[1][1]], r[2] + [rt[1][2]], [0.0, 0.0, 0.0, 1.0]]


def scene():
    """The rig as a neutral scene (schema "spindle/scene" v1), Y-up."""
    names = [b["name"] for b in BONES]
    return {
        "schema": "spindle/scene", "version": 1, "name": "two-joint skin", "units": {"up": "Y", "scale": 1.0},
        "skeletons": [{"name": "pair", "bones": [
            {"name": b["name"], "parent": b["parent"], "matrix": rt_matrix(b["rest"]), "length": 0.5} for b in BONES]}],
        "meshes": [{"name": MESH, "positions": [list(p) for p, _ in VERTICES], "faces": FACES,
                    "skin": {"skeleton": 0, "joints": [[names.index(n) for n in w] for _, w in VERTICES],
                             "weights": [list(w.values()) for _, w in VERTICES]}}],
        "animations": [{"name": CLIP, "skeleton": 0, "fps": FPS, "tracks": [
            {"bone": n, "frames": [f for _, f, _ in POSES], "rotation": [list(p[n]) for _, _, p in POSES]}
            for n in names]}],
        "objects": [{"name": ARMATURE, "skeleton": 0}, {"name": MESH, "mesh": 0, "armature": 0}],
    }


def posed_bones(pose):
    """Each bone's posed transform in armature space: parent's posed transform, then the bone's rest relative to its
    parent, then the pose rotation in the bone's own frame."""
    out = []
    for b in BONES:
        rotation = (pose[b["name"]], (0.0, 0.0, 0.0))
        if b["parent"] is None:
            out.append(rt_compose(b["rest"], rotation))
        else:
            local = rt_compose(rt_inverse(BONES[b["parent"]]["rest"]), b["rest"])
            out.append(rt_compose(out[b["parent"]], rt_compose(local, rotation)))
    return out


def reference_positions(pose_name):
    """The expected posed position of every rig vertex: the weighted sum of each bone's posed transform after its
    inverse rest (linear blend skinning), from the rig alone."""
    pose = next(p for name, _, p in POSES if name == pose_name)
    posed = posed_bones(pose)
    skins = [rt_compose(posed[i], rt_inverse(b["rest"])) for i, b in enumerate(BONES)]
    names = [b["name"] for b in BONES]
    out = []
    for position, weights in VERTICES:
        total = sum(weights.values())
        acc = [0.0, 0.0, 0.0]
        for name, w in weights.items():
            p = rt_apply(skins[names.index(name)], position)
            for i in range(3):
                acc[i] += w / total * p[i]
        out.append(tuple(acc))
    return out


# 4x4 matrices for the views (row-major lists of rows).

def mat_mul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def mat_inverse(m):
    """Gauss-Jordan with partial pivoting; ValueError for a singular matrix."""
    a = [list(map(float, row)) + [1.0 if r == c else 0.0 for c in range(4)] for r, row in enumerate(m)]
    for c in range(4):
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            raise ValueError("singular matrix")
        a[c], a[p] = a[p], a[c]
        a[c] = [x / a[c][c] for x in a[c]]
        for r in range(4):
            if r != c and a[r][c]:
                f = a[r][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c])]
    return [row[4:] for row in a]


def mat_apply(m, v):
    return tuple(m[r][0] * v[0] + m[r][1] * v[1] + m[r][2] * v[2] + m[r][3] for r in range(3))


def identity_error(m):
    return max(abs(m[r][c] - (1.0 if r == c else 0.0)) for r in range(4) for c in range(4))


def column_major(values):
    return [[values[c * 4 + r] for c in range(4)] for r in range(4)]


def rows_3x4(values):
    """12 numbers, three rows of a 3x4 affine matrix (as tests/godot_check.gd prints them), as a 4x4."""
    return [list(values[0:4]), list(values[4:8]), list(values[8:12]), [0.0, 0.0, 0.0, 1.0]]


def trs(translation=(0, 0, 0), rotation=(0, 0, 0, 1), scale=(1, 1, 1)):
    """A glTF TRS (rotation as x, y, z, w) as a 4x4."""
    x, y, z, w = rotation
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
         [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
         [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]]
    return [[r[i][0] * scale[0], r[i][1] * scale[1], r[i][2] * scale[2], translation[i]] for i in range(3)] + \
        [[0.0, 0.0, 0.0, 1.0]]


class ViewError(ValueError):
    """The skin can't be read at all (no skinned mesh node, a missing accessor)."""


class PoseError(ValueError):
    """A pose can't be evaluated (no key at the pose's time, a joint index with no joint)."""


def key_value(times, values, seconds, interpolation="LINEAR"):
    """A channel's value at a sampled pose: its key at that time, or a value held between two equal keys (an
    unkeyed channel the exporter keyed only at the clip's ends). Never an interpolated value: anything else is a
    PoseError."""
    if interpolation == "CUBICSPLINE":
        values = values[1::3]
    for t, value in zip(times, values):
        if abs(t - seconds) <= KEY_TIME:
            return list(value)
    for k in range(len(times) - 1):
        if times[k] < seconds < times[k + 1] and list(values[k]) == list(values[k + 1]):
            return list(values[k])
    raise PoseError(f"no key at {seconds:g} s")


# The glTF view.

def _accessor(doc, binary, index):
    import glb
    try:
        return glb.accessor(doc, binary, index)
    except (KeyError, IndexError, struct.error) as error:
        raise ViewError(f"accessor {index} can't be read ({error})")


def gltf_view(doc, binary, mesh=MESH, clip=CLIP):
    """The skin of the node named mesh in an exported glTF (JSON document and binary chunk), for check()."""
    nodes = doc.get("nodes", [])
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    found = [i for i, n in enumerate(nodes) if n.get("name") == mesh and "skin" in n and "mesh" in n]
    if len(found) != 1:
        raise ViewError(f"expected one skinned mesh node {mesh!r}, found {len(found)}")
    m = found[0]
    skin = doc["skins"][nodes[m]["skin"]]
    joints = list(skin["joints"])
    if "inverseBindMatrices" in skin:
        ibms = [column_major(v) for v in _accessor(doc, binary, skin["inverseBindMatrices"])]
    else:
        ibms = [trs() for _ in joints]
    if len(ibms) != len(joints):
        raise ViewError(f"{len(ibms)} inverse bind matrices for {len(joints)} joints")

    def local(i, keyed=None):
        node = nodes[i]
        if "matrix" in node:
            return column_major(node["matrix"])
        values = {k: node.get(k, d) for k, d in (("translation", (0, 0, 0)), ("rotation", (0, 0, 0, 1)),
                                                 ("scale", (1, 1, 1)))}
        values.update((keyed or {}).get(i, {}))
        return trs(values["translation"], values["rotation"], values["scale"])

    def world(i, keyed=None):
        m4 = local(i, keyed)
        while i in parent:
            i = parent[i]
            m4 = mat_mul(local(i, keyed), m4)
        return m4

    def ancestors(i):
        out = []
        while i in parent:
            i = parent[i]
            out.append(i)
        return out

    armature = parent.get(m)  # the skinned mesh's own armature: the node it is parented to
    inv_mesh = mat_inverse(world(m))
    view_joints = []
    for k, j in enumerate(joints):
        p = parent.get(j)
        rest = world(j)
        view_joints.append({
            "name": nodes[j].get("name"),
            "parent": joints.index(p) if p in joints else None,
            "parent_name": nodes[p].get("name") if p is not None and p in joints else None,
            "under": armature is not None and armature in ancestors(j),
            "origin": (rest[0][3], rest[1][3], rest[2][3]),
            "rest_bind": mat_mul(inv_mesh, mat_mul(rest, ibms[k])),
        })
    vertices = []
    for primitive in doc["meshes"][nodes[m]["mesh"]]["primitives"]:
        attributes = primitive.get("attributes", {})
        if "POSITION" not in attributes:
            raise ViewError("a primitive has no POSITION")
        positions = _accessor(doc, binary, attributes["POSITION"])
        sets = [(_accessor(doc, binary, attributes[f"JOINTS_{s}"]), _accessor(doc, binary, attributes[f"WEIGHTS_{s}"]))
                for s in range(8) if f"JOINTS_{s}" in attributes and f"WEIGHTS_{s}" in attributes]
        if not sets:
            raise ViewError("a primitive has no JOINTS_0 and WEIGHTS_0")
        for v, position in enumerate(positions):
            vertices.append({"position": tuple(position),
                             "joints": [j for js, _ in sets for j in js[v]],
                             "weights": [w for _, ws in sets for w in ws[v]]})

    animations = [a for a in doc.get("animations", []) if a.get("name") == clip]

    def keyed_at(seconds):
        """Each animated node's values at the key at this time; a channel with no key there is a PoseError."""
        if len(animations) != 1:
            raise PoseError(f"expected one clip {clip!r}, found {len(animations)}")
        anim, keyed = animations[0], {}
        for channel in anim.get("channels", []):
            target = channel.get("target", {})
            path = target.get("path")
            if path not in ("translation", "rotation", "scale") or "node" not in target:
                continue
            sampler = anim["samplers"][channel["sampler"]]
            times = [t[0] for t in _accessor(doc, binary, sampler["input"])]
            values = _accessor(doc, binary, sampler["output"])
            try:
                value = key_value(times, values, seconds, sampler.get("interpolation", "LINEAR"))
            except PoseError as error:
                raise PoseError(f"node {nodes[target['node']].get('name')!r} {path}: {error}")
            keyed.setdefault(target["node"], {})[path] = value
        return keyed

    def pose(name):
        keyed = keyed_at(POSE_TIMES[name])
        palette = [mat_mul(world(j, keyed), ibms[k]) for k, j in enumerate(joints)]
        out = []
        for v, vertex in enumerate(vertices):
            acc = [0.0, 0.0, 0.0]
            for j, w in zip(vertex["joints"], vertex["weights"]):
                if not w:
                    continue
                if not 0 <= j < len(palette):
                    raise PoseError(f"vertex {v} names joint {j}; the skin has {len(palette)}")
                p = mat_apply(palette[j], vertex["position"])
                for i in range(3):
                    acc[i] += w * p[i]
            out.append(tuple(acc))
        return out

    return {"source": "glTF", "joints": view_joints, "vertices": vertices, "pose": pose, "step": 0.0}


def gltf_poses(doc, binary, clip=CLIP):
    """Each sampled pose as the joints' local values at the clip's key (name -> [tx, ty, tz, qx, qy, qz, qw, sx, sy,
    sz]), for posing Godot's skeleton directly (tests/godot_check.gd), never through its baked clip."""
    nodes = doc.get("nodes", [])
    joint_nodes = sorted({j for s in doc.get("skins", []) for j in s["joints"]})
    anims = [a for a in doc.get("animations", []) if a.get("name") == clip]
    if len(anims) != 1:
        raise PoseError(f"expected one clip {clip!r}, found {len(anims)}")
    out = {}
    for name, seconds in POSE_TIMES.items():
        pose = {}
        for j in joint_nodes:
            pose[j] = {k: list(nodes[j].get(k, d)) for k, d in (("translation", (0, 0, 0)),
                                                                 ("rotation", (0, 0, 0, 1)), ("scale", (1, 1, 1)))}
        for channel in anims[0].get("channels", []):
            target = channel.get("target", {})
            if target.get("node") not in pose or target.get("path") not in ("translation", "rotation", "scale"):
                continue
            sampler = anims[0]["samplers"][channel["sampler"]]
            times = [t[0] for t in _accessor(doc, binary, sampler["input"])]
            values = _accessor(doc, binary, sampler["output"])
            try:
                value = key_value(times, values, seconds, sampler.get("interpolation", "LINEAR"))
            except PoseError as error:
                raise PoseError(f"node {nodes[target['node']].get('name')!r} {target['path']}: {error}")
            pose[target["node"]][target["path"]] = value
        out[name] = {nodes[j].get("name"): v["translation"] + v["rotation"] + v["scale"] for j, v in pose.items()}
    return out


# The Godot view.

def godot_view(facts):
    """The skin as Godot imported it, from one skinned MeshInstance3D's "skin_check" facts (tests/godot_check.gd):
    the Skin's binds (bone and bind pose), the Skeleton3D's bones, parents and global rests, the mesh's vertex,
    bone and weight arrays, and the positions Godot's skeleton gave each sampled pose."""
    try:
        bones, parents, rests = facts["bones"], facts["parents"], [rows_3x4(r) for r in facts["global_rests"]]
        binds = facts["binds"]
        mesh_to_skeleton = rows_3x4(facts["mesh_to_skeleton"])
        skeleton_to_root = rows_3x4(facts["skeleton_to_root"])
        flat_v, flat_j, flat_w, n = facts["vertices"], facts["joints"], facts["weights"], facts["influences"]
    except (KeyError, TypeError, IndexError) as error:
        raise ViewError(f"Godot's skin facts are incomplete ({error})")
    bind_of = {b["bone"]: k for k, b in enumerate(binds)}
    inv_mesh = mat_inverse(mesh_to_skeleton)
    joints = []
    for b in binds:
        bone = b["bone"]
        own = 0 <= bone < len(bones)
        pb = parents[bone] if own else -1
        rest = mat_mul(skeleton_to_root, rests[bone]) if own else trs()
        joints.append({
            "name": b["name"] or (bones[bone] if own else None),
            "parent": bind_of.get(pb) if pb >= 0 else None,
            "parent_name": bones[pb] if pb >= 0 and pb in bind_of else None,
            "under": own and (not b["name"] or bones[bone] == b["name"]),
            "origin": (rest[0][3], rest[1][3], rest[2][3]),
            "rest_bind": mat_mul(inv_mesh, mat_mul(rests[bone], rows_3x4(b["pose"]))) if own else trs(),
        })
    vertices = [{"position": tuple(flat_v[3 * v:3 * v + 3]), "joints": list(flat_j[n * v:n * v + n]),
                 "weights": list(flat_w[n * v:n * v + n])} for v in range(len(flat_v) // 3)]
    posed = facts.get("posed", {})

    def pose(name):
        values = posed.get(name)
        if not isinstance(values, list):
            raise PoseError(f"Godot gave no positions for {name!r}: {values}")
        return [mat_apply(skeleton_to_root, values[3 * v:3 * v + 3]) for v in range(len(values) // 3)]

    return {"source": "Godot", "joints": joints, "vertices": vertices, "pose": pose, "step": WEIGHT_STEP}


# The guards. Each takes the view and its vertices' rig vertex (or None) and returns its problems.

def _close(a, b, tol):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def match_vertices(view):
    """Each view vertex's rig vertex: the one at the same bind position, or None."""
    out = []
    for vertex in view["vertices"]:
        hits = [i for i, (p, _) in enumerate(VERTICES) if _close(vertex["position"], p, TOLERANCE)]
        out.append(hits[0] if len(hits) == 1 else None)
    return out


def guard_binding(view, matched):
    problems = []
    names = [j["name"] for j in view["joints"]]
    want = [b["name"] for b in BONES]
    if sorted(names) != sorted(want):
        problems.append(f"the skin's joints are {names}, not the rig's bones {want}")
    for j in view["joints"]:
        if not j["under"]:
            problems.append(f"joint {j['name']!r} is not in the skinned mesh's own skeleton")
        bone = next((b for b in BONES if b["name"] == j["name"]), None)
        if bone and not _close(j["origin"], bone["rest"][1], TOLERANCE):
            problems.append(f"joint {j['name']!r} rests at {_fmt(j['origin'])}, the rig's bone at "
                            f"{_fmt(bone['rest'][1])}")
    return problems


def guard_parent_order(view, matched):
    problems = []
    for k, j in enumerate(view["joints"]):
        bone = next((b for b in BONES if b["name"] == j["name"]), None)
        want = BONES[bone["parent"]]["name"] if bone and bone["parent"] is not None else None
        if bone and j["parent_name"] != want:
            problems.append(f"joint {j['name']!r} has parent {j['parent_name']!r}, the rig's is {want!r}")
        if j["parent"] is not None and j["parent"] >= k:
            problems.append(f"joint {k} ({j['name']!r}) comes before its parent, joint {j['parent']}")
    return problems


def guard_joint_range(view, matched):
    count = len(view["joints"])
    return [f"vertex {v} names joint {j}; the skin has {count}" for v, vertex in enumerate(view["vertices"])
            for j in vertex["joints"] if not 0 <= j < count]


def guard_weight_sum(view, matched):
    problems = []
    for v, vertex in enumerate(view["vertices"]):
        ws = vertex["weights"]
        if any(w < 0 for w in ws):
            problems.append(f"vertex {v} has a negative weight {ws}")
        elif abs(sum(ws) - 1) > TOLERANCE + len(ws) * view["step"]:
            problems.append(f"vertex {v}'s weights sum to {sum(ws):.7f}, not 1")
    return problems


def guard_palette(view, matched):
    """Which joints each vertex's weights name and in what proportion. A joint index out of range or weights that
    sum to nothing are left to joint-range and weight-sum."""
    problems = []
    names = [j["name"] for j in view["joints"]]
    for v, vertex in enumerate(view["vertices"]):
        if matched[v] is None:
            problems.append(f"vertex {v} at {_fmt(vertex['position'])} is not a rig vertex")
            continue
        total = sum(vertex["weights"])
        if total <= 0 or any(not 0 <= j < len(names) for j, w in zip(vertex["joints"], vertex["weights"]) if w):
            continue
        got = {}
        for j, w in zip(vertex["joints"], vertex["weights"]):
            if w:
                got[names[j]] = got.get(names[j], 0) + w / total
        want = VERTICES[matched[v]][1]
        tol = TOLERANCE + len(vertex["weights"]) * view["step"]
        if set(got) != set(want) or any(abs(got[n] - want[n]) > tol for n in want):
            problems.append(f"vertex {v} (rig vertex {matched[v]}) is weighted {_weights(got)}, the rig's is "
                            f"{_weights(want)}")
    return problems


def guard_inverse_bind(view, matched):
    problems = []
    for k, j in enumerate(view["joints"]):
        error = identity_error(j["rest_bind"])
        view["bind_error"] = max(view.get("bind_error", 0.0), error)
        if error > TOLERANCE:
            problems.append(f"joint {k} ({j['name']!r}): rest x inverse bind is {error:.3g} from the identity")
    return problems


def guard_pose(view, matched):
    problems = []
    for name, _, _ in POSES:
        try:
            posed = view["pose"](name)
        except PoseError as error:
            problems.append(f"{name}: {error}")
            continue
        want = reference_positions(name)
        worst = 0.0
        for v, p in enumerate(posed):
            if matched[v] is None:
                continue
            tol = TOLERANCE + len(view["vertices"][v]["weights"]) * view["step"] * math.sqrt(sum(x * x for x in p))
            error = max(abs(a - b) for a, b in zip(p, want[matched[v]]))
            worst = max(worst, error)
            if error > tol:
                problems.append(f"{name}: vertex {v} is at {_fmt(p)}, the reference has "
                                f"{_fmt(want[matched[v]])}")
        view.setdefault("pose_error", {})[name] = worst
    return problems


GUARDS = {"binding": guard_binding, "parent-order": guard_parent_order, "joint-range": guard_joint_range,
          "weight-sum": guard_weight_sum, "palette": guard_palette, "inverse-bind": guard_inverse_bind,
          "pose": guard_pose}


def _fmt(v):
    return "(" + ", ".join(f"{x:.6f}" for x in v) + ")"


def _weights(w):
    return "{" + ", ".join(f"{k}: {v:.6f}" for k, v in sorted(w.items())) + "}"


def check(view):
    """Run the guards stage by stage. Returns {"ok", "stages": {stage: "pass" | "fail" | "not evaluated"},
    "failed": {guard: [problems]}, "bind_error": largest identity error, "pose_error": {pose: largest coordinate
    error}}. A stage runs only when every earlier one passed; ok is true only when all three passed."""
    matched = match_vertices(view)
    result = {"ok": False, "stages": {}, "failed": {}, "pose_error": {}}
    failed = False
    for stage, guards in STAGES:
        if failed:
            result["stages"][stage] = "not evaluated"
            continue
        for guard in guards:
            problems = GUARDS[guard](view, matched)
            if problems:
                result["failed"][guard] = problems
        failed = bool(result["failed"])
        result["stages"][stage] = "fail" if failed else "pass"
    result["ok"] = not failed
    result["pose_error"] = dict(view.get("pose_error", {}))
    if "bind_error" in view:
        result["bind_error"] = view["bind_error"]
    result["step"] = view["step"]
    return result


def report(result, label):
    """Lines for a log: one per stage and per problem."""
    lines = [f"{label}: {'PASS' if result['ok'] else 'FAIL'} (" +
             ", ".join(f"{s} {v}" for s, v in result["stages"].items()) + ")"]
    for guard, problems in result["failed"].items():
        lines += [f"{label}: {guard}: {p}" for p in problems[:5]]
    if "bind_error" in result:
        lines.append(f"{label}: rest x inverse bind: largest element error {result['bind_error']:.3g} "
                     f"(tolerance {TOLERANCE:g})")
    allowance = f"tolerance {TOLERANCE:g}"
    if result.get("step"):
        allowance += f" plus {result['step']:.3g} per influence times the position's length, for 16-bit weights"
    for pose, error in result["pose_error"].items():
        lines.append(f"{label}: pose {pose}: largest coordinate error {error:.3g} ({allowance})")
    return lines


# A reference glTF written straight from the rig, for the tests that need no Blender, and the controls: copies of an
# exported glTF with one known fault each.

def reference_gltf():
    """The rig as a glTF document and binary chunk, written from the reference transforms: nodes rig > upper >
    lower and rig > strip, one skin, one clip with the three poses as keys."""
    blob = bytearray()
    accessors, views = [], []

    def add(values, fmt, kind, component):
        while len(blob) % 4:
            blob.append(0)
        start = len(blob)
        for row in values:
            blob.extend(struct.pack("<" + fmt * len(row), *row))
        views.append({"buffer": 0, "byteOffset": start, "byteLength": len(blob) - start})
        accessors.append({"bufferView": len(views) - 1, "componentType": component, "count": len(values),
                          "type": kind})
        return len(accessors) - 1

    def gl_rotation(q):
        return [q[1], q[2], q[3], q[0]]

    def local_rest(b):
        bone = BONES[b]
        return bone["rest"] if bone["parent"] is None else rt_compose(rt_inverse(BONES[bone["parent"]]["rest"]),
                                                                      bone["rest"])
    names = [b["name"] for b in BONES]
    nodes = [{"name": ARMATURE, "children": [1, 3]}]
    for b in range(len(BONES)):
        rest = local_rest(b)
        node = {"name": names[b], "translation": list(rest[1]), "rotation": gl_rotation(rest[0])}
        if b + 1 < len(BONES):
            node["children"] = [2 + b]
        nodes.insert(1 + b, node)
    nodes.append({"name": MESH, "mesh": 0, "skin": 0})
    joints = [1, 2]
    ibm = [sum((list(col) for col in zip(*rt_matrix(rt_inverse(b["rest"])))), []) for b in BONES]
    positions = add([p for p, _ in VERTICES], "f", "VEC3", 5126)
    accessors[positions].update(min=[min(p[i] for p, _ in VERTICES) for i in range(3)],
                                max=[max(p[i] for p, _ in VERTICES) for i in range(3)])
    rows_j, rows_w = [], []
    for _, weights in VERTICES:
        js = [names.index(n) for n in weights] + [0] * (4 - len(weights))
        ws = list(weights.values()) + [0.0] * (4 - len(weights))
        rows_j.append(js)
        rows_w.append(ws)
    attrs = {"POSITION": positions, "JOINTS_0": add(rows_j, "B", "VEC4", 5121),
             "WEIGHTS_0": add(rows_w, "f", "VEC4", 5126)}
    indices = add([[i] for f in FACES for i in f], "H", "SCALAR", 5123)
    skin = {"joints": joints, "inverseBindMatrices": add(ibm, "f", "MAT4", 5126)}
    times = add([[f / FPS] for _, f, _ in POSES], "f", "SCALAR", 5126)
    accessors[times].update(min=[0.0], max=[POSES[-1][1] / FPS])
    samplers, channels = [], []
    for b, name in enumerate(names):
        rest = local_rest(b)
        keys = [gl_rotation(rt_compose(rest, (pose[name], (0, 0, 0)))[0]) for _, _, pose in POSES]
        samplers.append({"input": times, "output": add(keys, "f", "VEC4", 5126), "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": joints[b], "path": "rotation"}})
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes,
           "meshes": [{"name": MESH, "primitives": [{"attributes": attrs, "indices": indices}]}],
           "skins": [skin], "animations": [{"name": CLIP, "samplers": samplers, "channels": channels}],
           "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    return doc, bytes(blob)


def _copy(doc, binary):
    return json.loads(json.dumps(doc)), bytearray(binary)


def _rows(doc, index):
    import glb
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    fmt = glb.COMPONENTS[acc["componentType"]][0]
    width = glb.WIDTH[acc["type"]]
    item = struct.calcsize("<" + fmt)
    stride = view.get("byteStride", item * width)
    base = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    return fmt, width, [base + i * stride for i in range(acc["count"])]


def _rewrite(doc, binary, index, change):
    """Rewrite accessor index in place, row by row: change(row number, values) -> new values."""
    fmt, width, offsets = _rows(doc, index)
    for r, offset in enumerate(offsets):
        values = list(struct.unpack_from(f"<{width}{fmt}", binary, offset))
        struct.pack_into(f"<{width}{fmt}", binary, offset, *change(r, values))


def _skin_parts(doc):
    node = next(n for n in doc["nodes"] if n.get("name") == MESH and "skin" in n)
    primitive = doc["meshes"][node["mesh"]]["primitives"][0]
    return doc["skins"][node["skin"]], primitive["attributes"]


def control_palette_swapped(doc, binary):
    """JOINTS_0 indices 0 and 1 swapped in every vertex: each weight now names the other joint."""
    doc, binary = _copy(doc, binary)
    _, attrs = _skin_parts(doc)
    _rewrite(doc, binary, attrs["JOINTS_0"], lambda r, js: [{0: 1, 1: 0}.get(j, j) for j in js])
    return doc, bytes(binary)


def control_matrix_transposed(doc, binary):
    """The second joint's inverse bind matrix transposed (rows written as columns)."""
    doc, binary = _copy(doc, binary)
    skin, _ = _skin_parts(doc)
    _rewrite(doc, binary, skin["inverseBindMatrices"],
             lambda r, m: [m[(i % 4) * 4 + i // 4] for i in range(16)] if r == 1 else m)
    return doc, bytes(binary)


def control_joint_index_invalid(doc, binary):
    """The first vertex's weighted joint index points past the end of the skin's joints."""
    doc, binary = _copy(doc, binary)
    skin, attrs = _skin_parts(doc)
    weights = _accessor(doc, bytes(binary), attrs["WEIGHTS_0"])
    slot = max(range(4), key=lambda s: weights[0][s])
    bad = len(skin["joints"]) + 5
    _rewrite(doc, binary, attrs["JOINTS_0"], lambda r, js: [bad if r == 0 and s == slot else j
                                                           for s, j in enumerate(js)])
    return doc, bytes(binary)


def control_weights_zero(doc, binary):
    """Every weight of the first vertex set to zero."""
    doc, binary = _copy(doc, binary)
    _, attrs = _skin_parts(doc)
    _rewrite(doc, binary, attrs["WEIGHTS_0"], lambda r, ws: [0.0] * len(ws) if r == 0 else ws)
    return doc, bytes(binary)


def control_wrong_skeleton(doc, binary):
    """A second, valid-looking skeleton: a copy of the joints (same names, same tree, its root moved half a unit
    along X) under a second armature node with the same name, and the skin bound to it with inverse bind matrices
    that fit it. Each joint's rest times its inverse bind is still the identity; only the binding is wrong."""
    doc, binary = _copy(doc, binary)
    skin, _ = _skin_parts(doc)
    nodes = doc["nodes"]
    old = list(skin["joints"])
    base = len(nodes)
    remap = {j: base + 1 + k for k, j in enumerate(old)}
    decoy_root = {"name": ARMATURE, "children": []}
    copies = []
    for j in old:
        node = json.loads(json.dumps(nodes[j]))
        node["children"] = [remap[c] for c in node.get("children", []) if c in remap]
        if not node["children"]:
            node.pop("children")
        copies.append(node)
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    for k, j in enumerate(old):
        if parent.get(j) not in remap:
            decoy_root["children"].append(remap[j])
            t = copies[k].get("translation", [0, 0, 0])
            copies[k]["translation"] = [t[0] + 0.5, t[1], t[2]]
    nodes.append(decoy_root)
    nodes.extend(copies)
    doc["scenes"][doc.get("scene", 0)]["nodes"].append(base)
    skin["joints"] = [remap[j] for j in old]
    # An inverse bind that fits the moved root: every joint's rest moved +0.5 along X, so its inverse gains -0.5
    # along X in armature space: inverse(T @ R) = inverse(R) @ T(-0.5), which adds -0.5 * (column 0 of the
    # rotation part) to the translation.
    _rewrite(doc, binary, skin["inverseBindMatrices"],
             lambda r, m: m[:12] + [m[12] - 0.5 * m[0], m[13] - 0.5 * m[1], m[14] - 0.5 * m[2], m[15]])
    return doc, bytes(binary)


def control_joints_reordered(doc, binary):
    """The skin's joint list reversed, with JOINTS_0 and the inverse bind matrices reordered to match: every pose
    still comes out right, but a child now comes before its parent."""
    doc, binary = _copy(doc, binary)
    skin, attrs = _skin_parts(doc)
    n = len(skin["joints"])
    skin["joints"] = skin["joints"][::-1]
    _rewrite(doc, binary, attrs["JOINTS_0"], lambda r, js: [n - 1 - j for j in js])
    ibms = _accessor(doc, bytes(binary), skin["inverseBindMatrices"])
    _rewrite(doc, binary, skin["inverseBindMatrices"], lambda r, m: list(ibms[n - 1 - r]))
    return doc, bytes(binary)


def control_weights_halved(doc, binary):
    """The first vertex's weights halved: the right joints in the right proportion, but summing to 0.5."""
    doc, binary = _copy(doc, binary)
    _, attrs = _skin_parts(doc)
    _rewrite(doc, binary, attrs["WEIGHTS_0"], lambda r, ws: [w / 2 for w in ws] if r == 0 else ws)
    return doc, bytes(binary)


# Each control and the one guard that must reject it, in the structure or bind stage, before any pose is evaluated.
CONTROLS = {
    "palette-swapped": (control_palette_swapped, "palette"),
    "matrix-transposed": (control_matrix_transposed, "inverse-bind"),
    "joint-index-invalid": (control_joint_index_invalid, "joint-range"),
    "weights-zero": (control_weights_zero, "weight-sum"),
    "weights-halved": (control_weights_halved, "weight-sum"),
    "wrong-skeleton": (control_wrong_skeleton, "binding"),
    "joints-reordered": (control_joints_reordered, "parent-order"),
}
