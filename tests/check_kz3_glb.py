"""Check the GLBs that tests/kz3_cli.sh exports from the synthetic KZ3 level (standard library only).

    python3 tests/check_kz3_glb.py FILES.glb ARCHIVE.glb
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glb  # noqa: E402

failures = []
checks = 0


def check(ok, what):
    global checks
    checks += 1
    if not ok:
        failures.append(what)


def close(a, b, eps=1e-4):
    return len(a) == len(b) and all(abs(x - y) <= eps for x, y in zip(a, b))


def main(files, archive):
    doc, binary = glb.load(files)
    nodes = {n.get("name"): n for n in doc["nodes"]}
    check(len(doc["meshes"]) == 2, f"2 glTF meshes (instancing kept), found {len(doc['meshes'])}")
    check({"level", "crate_1", "crate_2", "lod", "multi", "multi.0", "multi.1"} <= set(nodes), f"nodes {sorted(nodes)}")
    check(nodes["crate_1"]["mesh"] == nodes["crate_2"]["mesh"] == nodes["multi.0"]["mesh"], "the quad is shared")
    check(nodes["lod"]["mesh"] == nodes["multi.1"]["mesh"] != nodes["crate_1"]["mesh"], "the LOD mesh is shared")
    root_children = {doc["nodes"][i]["name"] for i in nodes["level"].get("children", [])}
    check(root_children == {"crate_1", "crate_2", "lod", "multi"}, f"root children {root_children}")
    check(close(nodes["crate_1"].get("translation", [0, 0, 0]), [10, 0, 0]), "crate_1 at x 10")
    check(close(nodes["lod"].get("translation", [0, 0, 0]), [0, 0, -10]), "Z-up y 10 is glTF z -10")
    check(close(nodes["crate_2"].get("scale", [1, 1, 1]), [2, 2, 2]), "crate_2 scale 2")
    extras = nodes["level"].get("extras", {})
    check(extras.get("kz3_instances_placed") == 4, f"root extras {extras}")
    check(extras.get("kz3_textures_written") == 3, "3 textures written")

    quad = doc["meshes"][nodes["crate_1"]["mesh"]]
    attrs = quad["primitives"][0]["attributes"]
    check({"POSITION", "NORMAL", "TEXCOORD_0", "TEXCOORD_1", "COLOR_0"} <= set(attrs), f"quad attributes {attrs}")
    uvs = glb.accessor(doc, binary, attrs["TEXCOORD_0"])
    # glTF stores v down: the diffuse (2, 2) of Blender is (2, -1) in glTF
    check(any(close(uv, (2.0, -1.0)) for uv in uvs), f"diffuse UVs {uvs}")
    sheet = doc["meshes"][nodes["lod"]["mesh"]]
    check("TEXCOORD_1" not in sheet["primitives"][0]["attributes"], "the sheet has one UV set")

    mats = {m["name"]: m for m in doc.get("materials", [])}
    check(set(mats) == {"rock", "glass"}, f"materials {sorted(mats)}")
    rock, glass = mats.get("rock", {}), mats.get("glass", {})
    # The rock's alpha test is GREATER 128: bytes 129 to 255 pass, so the cutoff is half a step below 129.
    check(rock.get("alphaMode") == "MASK" and abs(rock.get("alphaCutoff", 0) - 128.5 / 255) < 1e-6,
          f"rock alpha {rock.get('alphaMode')} {rock.get('alphaCutoff')}")
    check("baseColorTexture" in rock.get("pbrMetallicRoughness", {}), "rock has its base colour texture")
    slots = rock.get("extras", {}).get("spindle_textures")
    check(isinstance(slots, (list, str)) and "inSampler_LM" in str(slots), f"rock slots in extras: {slots}")
    # The exporter writes alphaMode BLEND only with an alpha source; the build always keeps the mode in extras.
    blend = glass.get("alphaMode") == "BLEND" or glass.get("extras", {}).get("spindle_alpha_mode") == "BLEND"
    check(blend and glass.get("doubleSided") is True, f"glass {glass}")
    check(glass.get("extras", {}).get("spindle_blend", {}).get("mode") == "ALPHA", "glass blend mode in extras")
    check(glass.get("extras", {}).get("kz3_technique") == "Deferred.Transparency", "material properties in extras")
    check(len(doc.get("images", [])) == 1, f"one connected image, found {len(doc.get('images', []))}")

    other = glb.read(archive)
    check(sorted(n.get("name") for n in other["nodes"]) == sorted(nodes), "the archive gives the same nodes")
    check(len(other["meshes"]) == 2, "the archive gives the same meshes")
    if failures:
        for f in failures:
            print("FAIL:", f)
        sys.exit(1)
    print(f"kz3 glb: {checks} checks passed")


if __name__ == "__main__":
    main(*sys.argv[1:3])
