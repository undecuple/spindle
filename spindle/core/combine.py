"""Combine finished scene exports (OBJ, GLB, glTF) into one new .blend with every texture packed.

    blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P spindle/core/combine.py -- \\
        OUT.blend SCENE.glb [MORE.gltf PART.obj ...]

Each source goes into its own collection, named after the file. The run refuses:
- an output that already exists, or one that isn't a .blend;
- a source that isn't an OBJ, GLB or glTF;
- a glTF or GLB holding more than one scene (export each scene separately);
- an OBJ whose mtllib line names a missing material library;
- a source that imports no polygon mesh;
- a texture that can't be packed.

The output is saved under a temporary name and linked into place only when complete, so a failed run leaves
nothing. It must run in a background Blender process of its own: it starts from empty factory settings. Use it to
gather a port's converted scenes for inspection, or to hand a level and its props to an artist as one file.
"""
import argparse
import json
import os
import struct
import sys
import tempfile

SUFFIXES = {".obj", ".glb", ".gltf"}


def check_source(path):
    """Refuse sources Blender would import wrongly or partly. Raises ValueError."""
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in SUFFIXES or not os.path.isfile(path):
        raise ValueError(f"{path}: expected an existing OBJ, GLB or glTF file")
    if suffix == ".obj":
        folder = os.path.dirname(path)
        with open(path, encoding="utf-8-sig") as stream:
            for line in stream:
                fields = line.partition("#")[0].strip().split(None, 1)
                if fields and fields[0] == "mtllib":
                    if len(fields) != 2 or not os.path.isfile(os.path.join(folder, fields[1])):
                        raise ValueError(f"{path}: each mtllib line must name one existing material library")
        return
    with open(path, "rb") as stream:
        if suffix == ".glb":
            head = stream.read(20)
            if len(head) < 20:
                raise ValueError(f"{path}: invalid GLB header")
            magic, version, size, length, tag = struct.unpack("<4sIII4s", head)
            if (magic, version, size, tag) != (b"glTF", 2, os.path.getsize(path), b"JSON") or length > size - 20:
                raise ValueError(f"{path}: invalid GLB header")
            doc = json.loads(stream.read(length))
        else:
            doc = json.load(stream)
    if not isinstance(doc, dict) or len(doc.get("scenes", [])) > 1:
        raise ValueError(f"{path}: holds more than one scene; export each scene separately")


def combine(sources, output):
    """Import every source into its own collection of a fresh file, pack the textures and save to output."""
    import bpy

    if not bpy.app.background:
        raise RuntimeError("combine runs in a separate background Blender process")
    if not output.endswith(".blend") or os.path.lexists(output):
        raise ValueError(f"{output}: choose an unused .blend path")
    for path in sources:
        check_source(path)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    report = []
    for path in sources:
        before = set(bpy.data.objects)
        if path.lower().endswith(".obj"):
            result = bpy.ops.wm.obj_import(filepath=path)
        else:
            result = bpy.ops.import_scene.gltf(filepath=path)
        added = set(bpy.data.objects) - before
        meshes = [o for o in added if o.type == "MESH" and o.data.polygons]
        if result != {"FINISHED"} or not meshes:
            raise ValueError(f"{path}: no polygon meshes imported")
        group = bpy.data.collections.new(os.path.splitext(os.path.basename(path))[0])
        bpy.context.scene.collection.children.link(group)
        for obj in added:
            for old in list(obj.users_collection):
                old.objects.unlink(obj)
            group.objects.link(obj)
        faces = sum(len(o.data.polygons) for o in meshes)
        report.append((os.path.basename(path), len(meshes), faces))
        print(f"combine: {os.path.basename(path)}: {len(meshes)} mesh objects, {faces} faces")
    bpy.ops.file.pack_all()
    for image in bpy.data.images:
        if image.source == "FILE" and image.users and not image.packed_file:
            raise ValueError(f"texture {image.name} could not be packed")
    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(output) or ".") as tmp:
        stage = os.path.join(tmp, "scene.blend")
        if bpy.ops.wm.save_as_mainfile(filepath=stage, relative_remap=False) != {"FINISHED"}:
            raise RuntimeError("Blender could not save the file")
        os.link(stage, output)
    return report


def main(argv):
    parser = argparse.ArgumentParser(prog="combine.py", description=__doc__.splitlines()[0])
    parser.add_argument("output")
    parser.add_argument("sources", nargs="+")
    args = parser.parse_args(argv)
    try:
        combine([os.path.abspath(p) for p in args.sources], os.path.abspath(args.output))
    except ValueError as error:
        print(f"combine: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    code = main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if code:
        sys.exit(code)
