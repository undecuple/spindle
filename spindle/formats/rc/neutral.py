"""Helpers that turn R&C source records into the neutral scene (core/schema.py). No Blender, standard library only.

Conventions shared by every R&C reader (see docs/formats-rc.md):
- Positions, normals and matrices keep source units; units.scale carries metres per unit (0.9144 for the two yard
  profiles). units.up is the source's up axis.
- UV v is flipped to the schema's v-up (v' = 1 - v); the raw v is 1 - v'. The root object records this.
- Faces keep the source winding and order. Duplicate triangles stay. Degenerate triangles (a repeated vertex) cannot be
  schema faces, so they go to the mesh's properties with their source position.
- Values the schema cannot hold go, as raw values, into the properties of the mesh, material or object they belong to.
  A mesh with no schema faces has no properties of its own: its values go to the root object as mesh.<name>.<key>.
"""
import math

from ...core.schema import SCHEMA, VERSION


def new_scene(name, up, scale):
    return {"schema": SCHEMA, "version": VERSION, "name": name, "units": {"up": up, "scale": scale},
            "textures": [], "materials": [], "meshes": [], "skeletons": [], "animations": [], "objects": []}


def floats(values):
    """Space-separated text that round-trips each 32-bit float exactly (properties hold no lists)."""
    return " ".join(format(float(x), ".9g") for x in values)


def hexbytes(data):
    return bytes(data).hex()


class MeshBuilder:
    """Collects one mesh. Triangles keep source order and winding; degenerate ones are set aside, never dropped."""

    def __init__(self, name):
        self.name = name
        self.positions, self.normals, self.uvs, self.colors = [], [], [], []
        self.faces, self.face_materials = [], []
        self.degenerate = []   # (a, b, c, material, source position text)
        self.joints, self.weights = [], []

    def vertex(self, position, uv=None, normal=None, color=None, joints=None, weights=None):
        self.positions.append([float(x) for x in position])
        if uv is not None:
            self.uvs.append([float(uv[0]), 1.0 - float(uv[1])])   # source v points down
        if normal is not None:
            self.normals.append([float(x) for x in normal])
        if color is not None:
            self.colors.append([float(x) for x in color])
        if joints is not None:
            self.joints.append(list(joints))
            self.weights.append([float(w) for w in weights])
        return len(self.positions) - 1

    def triangle(self, a, b, c, material, where=""):
        if a == b or b == c or a == c:
            self.degenerate.append((a, b, c, material, where))
        else:
            self.faces.append([a, b, c])
            self.face_materials.append(material)

    def build(self, skeleton=None):
        """Return the schema mesh, or None when no face survives (all degenerate or none)."""
        if not self.faces:
            return None
        count = len(self.positions)
        # exact: the game may draw a triangle twice (for example under two batches' materials); keep every face.
        mesh = {"name": self.name, "positions": self.positions, "faces": self.faces,
                "face_materials": self.face_materials, "exact": True}
        for key, values in (("normals", self.normals), ("colors", self.colors)):
            if values:
                if len(values) != count:
                    raise ValueError(f"{self.name}: {key} count differs from the vertex count")
                mesh[key] = values
        if self.colors:
            mesh["color_space"] = "linear"   # R&C colours are bytes / 255 (or computed light) used as is, not sRGB
        if self.uvs:
            if len(self.uvs) != count:
                raise ValueError(f"{self.name}: uv count differs from the vertex count")
            mesh["uvs"] = [self.uvs]
        if skeleton is not None:
            # R&C weights are byte / 255 as stored: raw, so the core keeps them as they are (normalize false).
            mesh["skin"] = {"skeleton": skeleton, "joints": self.joints, "weights": self.weights, "normalize": False}
        return mesh

    def degenerate_text(self):
        """'a b c material where;...' for the mesh's properties (TODO(schema): degenerate faces)."""
        return ";".join(f"{a} {b} {c} {m} {w}".strip() for a, b, c, m, w in self.degenerate)


def mesh_properties(root, name, built, props):
    """Give a built mesh its properties; with no schema mesh (built is None), record them and no_faces on the root."""
    if built is not None:
        built["properties"] = dict(props)
        return
    for key, value in props.items():
        root["properties"][f"mesh.{name}.{key}"] = value
    root["properties"][f"mesh.{name}.no_faces"] = True


def transpose(m):
    return [[m[c][r] for c in range(4)] for r in range(4)]


def rows_from_row_vector(raw):
    """16 floats stored as four row vectors (p' = p R) to a schema row-major column-vector matrix."""
    return transpose([list(raw[i:i + 4]) for i in range(0, 16, 4)])


def affine(m):
    """Copy of a 4x4 with the bottom row forced to (0, 0, 0, 1)."""
    return [list(m[0]), list(m[1]), list(m[2]), [0.0, 0.0, 0.0, 1.0]]


def det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def invert_affine(m):
    """Inverse of an affine 4x4 (bottom row 0 0 0 1). Raises ValueError when singular."""
    d = det3(m)
    if abs(d) < 1e-12:
        raise ValueError("Singular matrix")
    a = [[m[r][c] for c in range(3)] for r in range(3)]
    inv = [[(a[(c + 1) % 3][(r + 1) % 3] * a[(c + 2) % 3][(r + 2) % 3]
             - a[(c + 1) % 3][(r + 2) % 3] * a[(c + 2) % 3][(r + 1) % 3]) / d for c in range(3)] for r in range(3)]
    t = [m[r][3] for r in range(3)]
    out = [[inv[r][0], inv[r][1], inv[r][2], -sum(inv[r][k] * t[k] for k in range(3))] for r in range(3)]
    return out + [[0.0, 0.0, 0.0, 1.0]]


def matmul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def quaternion(r):
    """Unit quaternion (w, x, y, z) of a 3x3 rotation (rows), Shepperd's method."""
    trace = r[0][0] + r[1][1] + r[2][2]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = (0.25 * s, (r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s)
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        q = ((r[2][1] - r[1][2]) / s, 0.25 * s, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s)
    elif r[1][1] > r[2][2]:
        s = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        q = ((r[0][2] - r[2][0]) / s, (r[0][1] + r[1][0]) / s, 0.25 * s, (r[1][2] + r[2][1]) / s)
    else:
        s = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
        q = ((r[1][0] - r[0][1]) / s, (r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, 0.25 * s)
    n = math.sqrt(sum(x * x for x in q)) or 1.0
    q = [x / n for x in q]
    return q if q[0] >= 0 else [-x for x in q]


def rotation_matrix(q):
    w, x, y, z = q
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def decompose(m):
    """Translation, rotation (w, x, y, z) and scale of an affine 4x4, like Blender's matrix_world setter.

    Returns (translation, rotation, scale, exact): exact is False when the 3x3 has shear or a zero axis, which TRS
    cannot hold; callers keep the source matrix in properties either way.
    """
    translation = [m[0][3], m[1][3], m[2][3]]
    columns = [[m[r][c] for r in range(3)] for c in range(3)]
    scale = [math.sqrt(sum(x * x for x in col)) for col in columns]
    if det3(m) < 0:
        scale = [-s for s in scale]
    if any(abs(s) < 1e-12 for s in scale):
        return translation, [1.0, 0.0, 0.0, 0.0], scale, False
    r = [[columns[c][row] / scale[c] for c in range(3)] for row in range(3)]
    q = quaternion(r)
    back = rotation_matrix(q)
    exact = all(abs(back[i][j] - r[i][j]) <= 1e-5 for i in range(3) for j in range(3))
    return translation, q, scale, exact


def place(obj, matrix):
    """Set an object's translation, rotation and scale from an affine 4x4; record whether TRS holds it exactly."""
    t, q, s, exact = decompose(matrix)
    obj["translation"], obj["rotation"], obj["scale"] = t, q, s
    if not exact:
        obj.setdefault("properties", {})["rc_matrix_not_trs"] = True
    return obj


def skeleton(name, bones):
    """A schema skeleton from source bones [(name, parent source index or None, 4x4 rest matrix)].

    The schema needs parents before children; source order is kept when it already holds, otherwise bones are moved
    (names keep the source index). Returns (skeleton, position of each source bone in the skeleton).
    """
    count = len(bones)
    for j, (_, parent, _) in enumerate(bones):
        if parent is not None and not 0 <= parent < count:
            raise ValueError(f"{name}: bone {j} has parent {parent} outside {count} bones")
    order, placed = [], [None] * count
    pending = list(range(count))
    while pending:
        progress = []
        for j in pending:
            parent = bones[j][1]
            if parent is None or placed[parent] is not None:
                placed[j] = len(order)
                order.append(j)
            else:
                progress.append(j)
        if len(progress) == len(pending):
            raise ValueError(f"{name}: bone parents form a cycle")
        pending = progress
    result = [{"name": bones[j][0], "parent": None if bones[j][1] is None else placed[bones[j][1]],
               "matrix": [list(row) for row in bones[j][2]], "length": 0.05} for j in order]
    return {"name": name, "bones": result}, placed
