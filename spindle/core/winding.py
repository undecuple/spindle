"""Opt-in face-winding repair from manifold neighbours and per-vertex normals (adapted from rc-blender).

Some formats store triangle strips or lists whose winding alternates or is inconsistent. orient() makes each
connected island consistent across shared edges, then picks the island's facing by a vote of the source vertex
normals. It re-winds geometry, so keep it off in fidelity paths that must reproduce the source exactly.
"""
import math


def _unit(vector):
    length = math.sqrt(sum(x * x for x in vector))
    return tuple(x / length for x in vector) if length else (0.0, 0.0, 0.0)


def _face_normal(positions, face):
    # Newell's method: works for triangles and planar polygons alike.
    nx = ny = nz = 0.0
    for i, a in enumerate(face):
        x0, y0, z0 = positions[a]
        x1, y1, z1 = positions[face[(i + 1) % len(face)]]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return _unit((nx, ny, nz))


def _agreement(positions, normals, face):
    n = _face_normal(positions, face)
    return sum(n[0] * normals[i][0] + n[1] * normals[i][1] + n[2] * normals[i][2] for i in face)


def _edges(face):
    return [(face[i], face[(i + 1) % len(face)]) for i in range(len(face))]


def _flip(face):
    """Reverse a polygon's winding while keeping its first vertex: (a, b, c) -> (a, c, b)."""
    return (face[0], *reversed(face[1:]))


def orient(positions, faces, normals=None):
    """Return (faces, flipped) with consistent winding per island. Polygon order and indices stay stable.

    positions: [(x, y, z)]; faces: [(i, j, k, ...)]; normals: per-vertex [(x, y, z)] or None. Zero or missing
    normals give no evidence, and an island without evidence keeps its first face's winding."""
    normals = [_unit(n) for n in normals] if normals else [(0.0, 0.0, 0.0)] * len(positions)
    faces = [tuple(f) for f in faces]
    edges = {}
    for i, face in enumerate(faces):
        for x, y in _edges(face):
            edges.setdefault((min(x, y), max(x, y)), []).append((i, x < y))
    links = [[] for _ in faces]
    for group in edges.values():
        if len(group) != 2:
            continue  # boundary or non-manifold edges carry no constraint
        (a, x), (b, y) = group
        if a == b:
            continue
        # Two faces using the same directed edge need opposite flip decisions.
        links[a].append((b, x == y))
        links[b].append((a, x == y))
    flips = [None] * len(faces)
    for seed in range(len(faces)):
        if flips[seed] is not None:
            continue
        flips[seed] = False
        component = [seed]
        vote = 0.0
        for i in component:
            vote += (-1 if flips[i] else 1) * _agreement(positions, normals, faces[i])
            for j, opposite in links[i]:
                if flips[j] is None:
                    flips[j] = flips[i] ^ opposite
                    component.append(j)
        if vote < 0:
            for i in component:
                flips[i] = not flips[i]
    result = [_flip(f) if flip else f for f, flip in zip(faces, flips)]
    return result, sum(flips)


def edge_conflicts(faces):
    """Count manifold edges that both of their faces use in the same direction (0 for consistent winding)."""
    seen = {}
    for face in faces:
        for x, y in _edges(tuple(face)):
            seen.setdefault((min(x, y), max(x, y)), []).append(x < y)
    return sum(1 for uses in seen.values() if len(uses) == 2 and uses[0] == uses[1])
