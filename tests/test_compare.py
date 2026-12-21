"""Pure-Python tests of the asset change report (spindle/core/compare.py) on synthetic outputs it writes itself:
glTF binaries, a separate .gltf, neutral scene files, DDS and PNG textures and opaque sidecars. No Blender needed."""
import contextlib
import copy
import io
import json
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fixture  # noqa: E402
from spindle.core import compare  # noqa: E402


def png_bytes(folder, width=8, height=8):
    path = os.path.join(folder, f"_png_{width}x{height}")
    fixture.png(path, width, height)
    with open(path, "rb") as stream:
        data = stream.read()
    os.remove(path)
    return data


def dds_bytes(width=8, height=8, fourcc=b"DXT1", fill=0):
    header = struct.pack("<4sIIIIIII44x", b"DDS ", 124, 0x81007, height, width, 32, 0, 1)
    pixel_format = struct.pack("<II4s20x", 32, 0x4, fourcc)
    caps = struct.pack("<II12x", 0x1000, 0)
    return header + pixel_format + caps + bytes([fill]) * max(8, width * height // 2)


class Asset:
    """A small glTF asset described in plain lists, written as .glb (or .gltf plus .bin)."""

    def __init__(self, image):
        self.positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)]
        self.indices = [0, 1, 2, 1, 3, 2]
        self.index_type = 5123
        self.normals = [(0, 0, 1)] * 4
        self.roughness = 0.5
        self.image = image
        self.joints = ["root", "tip"]
        self.times = [0.0, 0.5, 1.0]
        self.generator = "synthetic 1"
        self.crate_name = "crate"
        self.translation = [0, 0, 0]

    def document(self):
        blob = bytearray()

        def view(data, target=None):
            while len(blob) % 4:
                blob.append(0)
            entry = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
            if target:
                entry["target"] = target
            blob.extend(data)
            views.append(entry)
            return len(views) - 1

        def accessor(data, component, kind, count, **extra):
            accessors.append(dict({"bufferView": view(data), "componentType": component, "type": kind,
                                   "count": count}, **extra))
            return len(accessors) - 1

        views, accessors = [], []
        flat = [v for p in self.positions for v in p]
        pos = accessor(struct.pack(f"<{len(flat)}f", *flat), 5126, "VEC3", len(self.positions),
                       min=[min(p[i] for p in self.positions) for i in range(3)],
                       max=[max(p[i] for p in self.positions) for i in range(3)])
        flat = [v for n in self.normals for v in n]
        nrm = accessor(struct.pack(f"<{len(flat)}f", *flat), 5126, "VEC3", len(self.normals))
        code = {5121: "B", 5123: "H", 5125: "I"}[self.index_type]
        idx = accessor(struct.pack(f"<{len(self.indices)}{code}", *self.indices), self.index_type, "SCALAR",
                       len(self.indices))
        image_view = view(self.image)
        ibm = accessor(struct.pack(f"<{16 * len(self.joints)}f", *([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
                                                                  * len(self.joints))),
                       5126, "MAT4", len(self.joints))
        times = accessor(struct.pack(f"<{len(self.times)}f", *self.times), 5126, "SCALAR", len(self.times),
                         min=[min(self.times)], max=[max(self.times)])
        values = accessor(struct.pack(f"<{3 * len(self.times)}f", *([0.0] * 3 * len(self.times))), 5126, "VEC3",
                          len(self.times))
        joint_nodes = list(range(2, 2 + len(self.joints)))
        doc = {
            "asset": {"version": "2.0", "generator": self.generator},
            "scene": 0, "scenes": [{"nodes": [0, 1]}],
            "nodes": [{"name": "crate.0", "mesh": 0, "translation": self.translation, "extras": {"kind": "crate"}},
                      {"name": "rig", "children": joint_nodes}]
                     + [{"name": name} for name in self.joints],
            "meshes": [{"name": self.crate_name, "primitives": [
                {"attributes": {"POSITION": pos, "NORMAL": nrm}, "indices": idx, "material": 0}]}],
            "materials": [{"name": "metal", "pbrMetallicRoughness": {
                "baseColorFactor": [1, 1, 1, 1], "roughnessFactor": self.roughness, "metallicFactor": 0,
                "baseColorTexture": {"index": 0}}, "extras": {"shader_id": 7}}],
            "textures": [{"source": 0, "sampler": 0}],
            "samplers": [{"wrapS": 10497, "wrapT": 33071}],
            "images": [{"name": "metal_d", "mimeType": "image/png", "bufferView": image_view}],
            "skins": [{"name": "chain", "joints": joint_nodes, "inverseBindMatrices": ibm}],
            "animations": [{"name": "sway", "samplers": [{"input": times, "output": values}],
                            "channels": [{"sampler": 0, "target": {"node": joint_nodes[-1], "path": "translation"}}]}],
            "accessors": accessors, "bufferViews": views,
        }
        while len(blob) % 4:
            blob.append(0)
        doc["buffers"] = [{"byteLength": len(blob)}]
        return doc, bytes(blob)

    def glb(self, path):
        doc, blob = self.document()
        text = json.dumps(doc).encode("utf-8")
        text += b" " * (-len(text) % 4)
        body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\x00") + blob
        with open(path, "wb") as stream:
            stream.write(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)

    def gltf(self, path):
        doc, blob = self.document()
        name = os.path.splitext(os.path.basename(path))[0] + ".bin"
        doc["buffers"][0]["uri"] = name
        with open(os.path.join(os.path.dirname(path), name), "wb") as stream:
            stream.write(blob)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(doc, stream)


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = compare.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.before = os.path.join(self.root, "before")
        self.after = os.path.join(self.root, "after")
        os.makedirs(self.before)
        os.makedirs(self.after)
        self.image = png_bytes(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def write_both(self, name, data):
        for folder in (self.before, self.after):
            os.makedirs(os.path.dirname(os.path.join(folder, name)), exist_ok=True)
            with open(os.path.join(folder, name), "wb") as stream:
                stream.write(data)

    def write(self, folder, name, data):
        with open(os.path.join(folder, name), "wb") as stream:
            stream.write(data)

    def baseline(self):
        """Identical before and after: a level .glb, a texture, a sidecar, a scene and a .blend stand-in."""
        Asset(self.image).glb(os.path.join(self.before, "level.glb"))
        Asset(self.image).glb(os.path.join(self.after, "level.glb"))
        self.write_both("textures/rock.dds", dds_bytes())
        self.write_both("level.instance-colors.bin", bytes(range(16)))
        self.write_both("scene.json", json.dumps(fixture.scene()).encode("utf-8"))

    def part(self, report, asset, kind, name):
        entry = next(e for e in report["changed"] if e["asset"] == asset)
        return next(p for p in entry["parts"] if p["type"] == kind and p["name"] == name)

    def test_identical_outputs(self):
        self.baseline()
        report = compare.compare(self.before, self.after)
        self.assertEqual((report["differences"], report["unchanged"]), (0, 4))
        code, out, _ = run_main(self.before, self.after)
        self.assertEqual(code, 0)
        self.assertIn("summary: 0 added, 0 removed, 0 changed, 4 unchanged", out)

    def test_added_and_removed_assets(self):
        self.baseline()
        self.write(self.before, "old.png", self.image)
        Asset(self.image).glb(os.path.join(self.after, "new.glb"))
        report = compare.compare(self.before, self.after)
        self.assertEqual(report["added"], [{"asset": "new.glb", "kind": "gltf"}])
        self.assertEqual(report["removed"], [{"asset": "old.png", "kind": "texture"}])
        self.assertEqual(report["changed"], [])
        code, out, _ = run_main(self.before, self.after)
        self.assertEqual(code, 1)
        self.assertIn("added    new.glb (gltf)", out)
        self.assertIn("removed  old.png (texture)", out)

    def test_mesh_counts_and_geometry(self):
        self.baseline()
        later = Asset(self.image)
        later.positions = later.positions + [(2, 0, 0)]
        later.normals = later.normals + [(0, 0, 1)]
        later.indices = later.indices + [1, 4, 3]
        later.glb(os.path.join(self.after, "level.glb"))
        report = compare.compare(self.before, self.after)
        self.assertEqual([e["asset"] for e in report["changed"]], ["level.glb"])
        fields = self.part(report, "level.glb", "mesh", "crate")["fields"]
        self.assertEqual(fields["vertices"], {"before": 4, "after": 5})
        self.assertEqual(fields["indices"], {"before": 6, "after": 9})
        self.assertIn("geometry", fields)
        self.assertIn("attribute data", fields)
        # Only the mesh changed: no material, image, skin or animation part is listed.
        entry = report["changed"][0]
        self.assertEqual({p["type"] for p in entry["parts"]}, {"mesh"})

    def test_moved_vertex_changes_only_the_geometry_hash(self):
        self.baseline()
        later = Asset(self.image)
        later.positions = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0.25)]
        later.glb(os.path.join(self.after, "level.glb"))
        fields = self.part(compare.compare(self.before, self.after), "level.glb", "mesh", "crate")["fields"]
        self.assertEqual(set(fields), {"geometry"})

    def test_index_storage_is_not_a_change(self):
        self.baseline()
        later = Asset(self.image)
        later.index_type = 5125  # 32-bit indices, the same values
        later.glb(os.path.join(self.after, "level.glb"))
        report = compare.compare(self.before, self.after)
        # The mesh part matches; the different bytes are still reported, as the file's content.
        parts = report["changed"][0]["parts"]
        self.assertEqual([(p["type"], p["name"]) for p in parts], [("file", "content")])

    def test_generator_only_is_unchanged(self):
        self.baseline()
        later = Asset(self.image)
        later.generator = "synthetic 2"
        later.glb(os.path.join(self.after, "level.glb"))
        report = compare.compare(self.before, self.after)
        self.assertEqual((report["differences"], report["unchanged"]), (0, 4))

    def test_material_texture_skin_animation_node(self):
        self.baseline()
        later = Asset(png_bytes(self.root, 16, 8))
        later.roughness = 0.25
        later.joints = ["root", "mid", "tip"]
        later.times = [0.0, 0.5, 1.0, 2.0]
        later.translation = [0, 1, 0]
        later.glb(os.path.join(self.after, "level.glb"))
        report = compare.compare(self.before, self.after)
        material = self.part(report, "level.glb", "material", "metal")["fields"]
        self.assertEqual(material, {"roughness": {"before": 0.5, "after": 0.25}})
        image = self.part(report, "level.glb", "image", "metal_d")["fields"]
        self.assertEqual(image["width"], {"before": 8, "after": 16})
        self.assertIn("content", image)
        skin = self.part(report, "level.glb", "skin", "chain")["fields"]
        self.assertEqual(skin["joints"], {"before": 2, "after": 3})
        animation = self.part(report, "level.glb", "animation", "sway")["fields"]
        self.assertEqual(animation["duration"], {"before": 1.0, "after": 2.0})
        self.assertEqual(animation["keyframes"], {"before": 3, "after": 4})
        node = self.part(report, "level.glb", "node", "crate.0")["fields"]
        self.assertEqual(node, {"translation": {"before": [0, 0, 0], "after": [0, 1, 0]}})
        added = self.part(report, "level.glb", "node", "mid")
        self.assertEqual(added["change"], "added")
        code, out, _ = run_main(self.before, self.after)
        self.assertEqual(code, 1)
        self.assertIn("  material 'metal': roughness 0.5 -> 0.25", out)
        self.assertIn("  skin 'chain': ", out)
        self.assertIn("joints 2 -> 3", out)

    def test_texture_reference_change(self):
        self.baseline()
        later = Asset(self.image)
        later.glb(os.path.join(self.after, "level.glb"))
        with open(os.path.join(self.after, "level.glb"), "rb") as stream:
            data = stream.read()
        # Rename the image (same length, so the chunk sizes stay valid).
        self.write(self.after, "level.glb", data.replace(b'"metal_d"', b'"metal_e"'))
        report = compare.compare(self.before, self.after)
        material = self.part(report, "level.glb", "material", "metal")["fields"]
        self.assertTrue(material["base_color_texture"]["before"].startswith("metal_d uv0 wrap 10497/33071"))
        self.assertTrue(material["base_color_texture"]["after"].startswith("metal_e "))
        self.assertEqual(self.part(report, "level.glb", "image", "metal_d")["change"], "removed")
        self.assertEqual(self.part(report, "level.glb", "image", "metal_e")["change"], "added")

    def test_mesh_rename_is_added_and_removed(self):
        self.baseline()
        later = Asset(self.image)
        later.crate_name = "cube"
        later.glb(os.path.join(self.after, "level.glb"))
        report = compare.compare(self.before, self.after)
        self.assertEqual(self.part(report, "level.glb", "mesh", "crate")["change"], "removed")
        self.assertEqual(self.part(report, "level.glb", "mesh", "cube")["change"], "added")
        node = self.part(report, "level.glb", "node", "crate.0")["fields"]
        self.assertEqual(node["mesh"], {"before": "crate", "after": "cube"})

    def test_separate_gltf_reads_its_buffer(self):
        Asset(self.image).gltf(os.path.join(self.before, "prop.gltf"))
        later = Asset(self.image)
        later.roughness = 0.75
        later.gltf(os.path.join(self.after, "prop.gltf"))
        report = compare.compare(self.before, self.after, ignore=["*.bin"])
        self.assertEqual([e["asset"] for e in report["changed"]], ["prop.gltf"])
        self.assertEqual(self.part(report, "prop.gltf", "material", "metal")["fields"]["roughness"],
                         {"before": 0.5, "after": 0.75})

    def test_textures(self):
        self.baseline()
        self.write(self.after, "textures/rock.dds", dds_bytes(16, 8, b"DXT5"))
        self.write_both("textures/sky.png", self.image)
        fixture.png(os.path.join(self.after, "textures", "sky.png"), 8, 4)
        report = compare.compare(self.before, self.after)
        rock = self.part(report, "textures/rock.dds", "texture", "rock.dds")["fields"]
        self.assertEqual(rock["format"], {"before": "DDS DXT1", "after": "DDS DXT5"})
        self.assertEqual(rock["width"], {"before": 8, "after": 16})
        sky = self.part(report, "textures/sky.png", "texture", "sky.png")["fields"]
        self.assertEqual(sky["height"], {"before": 8, "after": 4})
        self.assertNotIn("format", sky)

    def test_same_size_dds_pixels(self):
        self.baseline()
        self.write(self.after, "textures/rock.dds", dds_bytes(fill=7))
        rock = self.part(compare.compare(self.before, self.after), "textures/rock.dds", "texture", "rock.dds")
        self.assertEqual(set(rock["fields"]), {"pixels", "content"})

    def test_sidecar_and_ignore(self):
        self.baseline()
        self.write(self.after, "level.instance-colors.bin", bytes(range(1, 17)))
        report = compare.compare(self.before, self.after)
        part = self.part(report, "level.instance-colors.bin", "file", "content")
        self.assertEqual(set(part["fields"]), {"content"})
        report = compare.compare(self.before, self.after, ignore=["*.bin"])
        self.assertEqual(report["differences"], 0)
        code, _, _ = run_main(self.before, self.after, "--ignore", "*.bin")
        self.assertEqual(code, 0)

    def test_neutral_scene(self):
        self.baseline()
        scene = fixture.scene()
        later = copy.deepcopy(scene)
        later["meshes"][0]["positions"][0] = [9, 9, 9]
        later["materials"][1]["roughness"] = 0.9
        later["materials"][0]["base_color_texture"] = 1
        later["skeletons"][0]["bones"].append({"name": "extra", "parent": 2, "matrix": fixture.translation(0, 3, 0)})
        later["animations"][0]["tracks"][0]["frames"] = [1, 15, 60]
        self.write(self.after, "scene.json", json.dumps(later).encode("utf-8"))
        report = compare.compare(self.before, self.after)
        crate = self.part(report, "scene.json", "mesh", "crate")["fields"]
        self.assertEqual(set(crate), {"geometry"})
        red = self.part(report, "scene.json", "material", "red")["fields"]
        self.assertEqual(red, {"roughness": {"before": 0.4, "after": 0.9}})
        checker = self.part(report, "scene.json", "material", "checker")["fields"]
        self.assertEqual(checker["base_color_texture"], {"before": "checker", "after": "detail"})
        chain = self.part(report, "scene.json", "skeleton", "chain")["fields"]
        self.assertEqual(chain["bones"], {"before": 3, "after": 4})
        sway = self.part(report, "scene.json", "animation", "sway")["fields"]
        self.assertEqual(sway["duration"], {"before": round(29 / 30, 6), "after": round(59 / 30, 6)})
        entry = next(e for e in report["changed"] if e["asset"] == "scene.json")
        self.assertEqual(entry["kind"], "scene")
        self.assertNotIn("file", {p["type"] for p in entry["parts"]})

    def test_unreadable_asset_is_reported(self):
        self.baseline()
        with open(os.path.join(self.after, "level.glb"), "rb") as stream:
            data = stream.read()
        self.write(self.after, "level.glb", data[:40])
        report = compare.compare(self.before, self.after)
        entry = report["changed"][0]
        self.assertEqual((entry["asset"], entry["kind"]), ("level.glb", "unreadable"))
        self.assertIn("after_error", entry)
        self.assertEqual(entry["parts"][0]["fields"]["kind"], {"before": "gltf", "after": "unreadable"})

    def test_json_output_and_exit_codes(self):
        self.baseline()
        later = Asset(self.image)
        later.roughness = 0.1
        later.glb(os.path.join(self.after, "level.glb"))
        code, out, _ = run_main(self.before, self.after, "--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual((report["schema"], report["version"]), ("spindle/asset-changes", 1))
        self.assertEqual(report["differences"], 1)
        self.assertEqual(run_main(self.before, self.after, "--exit-zero")[0], 0)
        code, _, err = run_main(self.before, os.path.join(self.root, "missing"))
        self.assertEqual(code, 2)
        self.assertIn("no such file or folder", err)
        self.assertEqual(run_main(self.before, os.path.join(self.after, "level.glb"))[0], 2)
        self.assertEqual(run_main("--bogus")[0], 2)

    def test_two_files(self):
        Asset(self.image).glb(os.path.join(self.before, "a.glb"))
        later = Asset(self.image)
        later.roughness = 0.2
        later.glb(os.path.join(self.after, "b.glb"))
        report = compare.compare(os.path.join(self.before, "a.glb"), os.path.join(self.after, "b.glb"))
        self.assertEqual([e["asset"] for e in report["changed"]], ["b.glb"])
        self.assertEqual(report["added"] + report["removed"], [])


if __name__ == "__main__":
    unittest.main()
