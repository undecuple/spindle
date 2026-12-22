# Loads each imported scene and prints what Godot made of it, for tests/godot_import.py (Godot 4.7).
#   godot --headless --path PROJECT --script res://godot_check.gd -- a.glb b.glb ...
# Prints one line "SPINDLE_GODOT <json>": per scene, every node (path, class, mesh resource id, skin, the skeleton's
# bones, metadata) and every animation's length. Quits with 1 when a scene does not load.
# A skinned mesh also gets "skin_check" (for tests/skin_check.py): its Skin's binds, its Skeleton3D's bones, parents
# and global rests, its first surface's vertex, bone and weight arrays and, when res://NAME.poses.json is there for
# scene NAME.glb, the vertex positions at each pose it lists. A pose is set straight on the skeleton (bone name ->
# [tx, ty, tz, qx, qy, qz, qw, sx, sy, sz], each bone's local pose), never through an imported animation; the
# positions are the Skeleton3D's global bone poses times the Skin's bind poses, blended by the mesh's weights, in the
# skeleton's space. Transforms are 12 numbers: the three rows of a 3x4 affine matrix.
extends SceneTree


func _rows(t: Transform3D) -> Array:
	return [t.basis.x.x, t.basis.y.x, t.basis.z.x, t.origin.x,
		t.basis.x.y, t.basis.y.y, t.basis.z.y, t.origin.y,
		t.basis.x.z, t.basis.y.z, t.basis.z.z, t.origin.z]


func _to_root(root: Node, node: Node) -> Transform3D:
	var t := Transform3D.IDENTITY
	while node != root and node != null:
		if node is Node3D:
			t = node.transform * t
		node = node.get_parent()
	return t


func _skin_facts(root: Node, mesh: MeshInstance3D, poses: Dictionary) -> Dictionary:
	var skeleton := mesh.get_node_or_null(mesh.skeleton) as Skeleton3D if not mesh.skeleton.is_empty() else null
	if skeleton == null or mesh.skin == null or mesh.mesh == null or mesh.mesh.get_surface_count() == 0:
		return {"error": "no skeleton, skin or surface"}
	var facts := {"bones": [], "parents": [], "global_rests": [], "binds": []}
	for i in skeleton.get_bone_count():
		facts["bones"].append(skeleton.get_bone_name(i))
		facts["parents"].append(skeleton.get_bone_parent(i))
		facts["global_rests"].append(_rows(skeleton.get_bone_global_rest(i)))
	var bind_bones := []
	for i in mesh.skin.get_bind_count():
		var bind_name := str(mesh.skin.get_bind_name(i))
		var bone := skeleton.find_bone(bind_name) if bind_name != "" else mesh.skin.get_bind_bone(i)
		bind_bones.append(bone)
		facts["binds"].append({"name": bind_name, "bone": bone, "pose": _rows(mesh.skin.get_bind_pose(i))})
	var skeleton_to_root := _to_root(root, skeleton)
	facts["skeleton_to_root"] = _rows(skeleton_to_root)
	facts["mesh_to_skeleton"] = _rows(skeleton_to_root.affine_inverse() * _to_root(root, mesh))
	var arrays := mesh.mesh.surface_get_arrays(0)
	var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var bones := PackedInt32Array()
	if arrays[Mesh.ARRAY_BONES] != null:
		bones = arrays[Mesh.ARRAY_BONES]
	var weights := PackedFloat32Array()
	if arrays[Mesh.ARRAY_WEIGHTS] != null:
		weights = arrays[Mesh.ARRAY_WEIGHTS]
	var n := bones.size() / vertices.size() if vertices.size() > 0 else 0
	facts["influences"] = n
	facts["vertices"] = []
	for v in vertices:
		facts["vertices"].append_array([v.x, v.y, v.z])
	facts["joints"] = Array(bones)
	facts["weights"] = Array(weights)
	var posed := {}
	# A skeleton updates its global poses only inside the tree: the scene joins it while it is posed.
	var added := not poses.is_empty() and not root.is_inside_tree()
	if added:
		get_root().add_child(root)
	for pose_name in poses:
		posed[pose_name] = _posed(skeleton, mesh.skin, bind_bones, poses[pose_name], vertices, bones, weights, n)
	facts["posed"] = posed
	skeleton.reset_bone_poses()
	if added:
		get_root().remove_child(root)
	return facts


func _posed(skeleton: Skeleton3D, skin: Skin, bind_bones: Array, pose: Dictionary, vertices: PackedVector3Array,
		bones: PackedInt32Array, weights: PackedFloat32Array, n: int) -> Variant:
	skeleton.reset_bone_poses()
	for bone_name in pose:
		var bone := skeleton.find_bone(bone_name)
		var x: Array = pose[bone_name]
		if bone < 0 or x.size() != 10:
			return "no bone %s in the skeleton, or not 10 values" % bone_name
		skeleton.set_bone_pose_position(bone, Vector3(x[0], x[1], x[2]))
		skeleton.set_bone_pose_rotation(bone, Quaternion(x[3], x[4], x[5], x[6]))
		skeleton.set_bone_pose_scale(bone, Vector3(x[7], x[8], x[9]))
	skeleton.force_update_all_bone_transforms()
	var palette := []
	for i in bind_bones.size():
		if bind_bones[i] < 0 or bind_bones[i] >= skeleton.get_bone_count():
			return "bind %d names no bone of the skeleton" % i
		palette.append(skeleton.get_bone_global_pose(bind_bones[i]) * skin.get_bind_pose(i))
	var out := []
	for v in vertices.size():
		var p := Vector3.ZERO
		for k in n:
			var w := weights[v * n + k]
			if w == 0.0:
				continue
			var b := bones[v * n + k]
			if b < 0 or b >= palette.size():
				return "vertex %d names bind %d; the skin has %d" % [v, b, palette.size()]
			p += w * (palette[b] * vertices[v])
		out.append_array([p.x, p.y, p.z])
	return out


func _node_facts(root: Node, node: Node, poses: Dictionary) -> Dictionary:
	var facts := {"path": str(root.get_path_to(node)), "class": node.get_class(), "name": str(node.name)}
	var meta := {}
	for key in node.get_meta_list():
		meta[str(key)] = node.get_meta(key)
	facts["meta"] = meta
	if node is MeshInstance3D:
		# The resource's instance id, as text: a 64-bit id would lose digits as a JSON number.
		facts["mesh"] = str(node.mesh.get_instance_id()) if node.mesh else ""
		facts["skin"] = node.skin != null
		facts["skin_binds"] = node.skin.get_bind_count() if node.skin else 0
		var skeleton := node.get_node_or_null(node.skeleton) if not node.skeleton.is_empty() else null
		facts["skeleton"] = str(root.get_path_to(skeleton)) if skeleton is Skeleton3D else ""
		if node.skin:
			facts["skin_check"] = _skin_facts(root, node, poses)
	if node is Skeleton3D:
		var bones := []
		for i in node.get_bone_count():
			bones.append(node.get_bone_name(i))
		facts["bones"] = bones
	return facts


func _walk(root: Node, node: Node, out: Array, poses: Dictionary) -> void:
	out.append(_node_facts(root, node, poses))
	for child in node.get_children():
		_walk(root, child, out, poses)


var _started := false


# The work runs in the first frame rather than in _initialize: only then is the root window in the tree, and a
# Skeleton3D updates its global poses only inside it.
func _process(_delta: float) -> bool:
	if not _started:
		_started = true
		_run()
	return false


func _run() -> void:
	var result := {}
	var code := 0
	for path in OS.get_cmdline_user_args():
		var packed := load("res://" + path) as PackedScene
		if packed == null:
			push_error("spindle: cannot load " + path)
			code = 1
			continue
		var root := packed.instantiate()
		var poses := {}
		var poses_path := "res://" + path.get_basename() + ".poses.json"
		if FileAccess.file_exists(poses_path):
			var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(poses_path))
			if parsed is Dictionary:
				poses = parsed
			else:
				push_error("spindle: cannot read " + poses_path)
				code = 1
		var nodes := []
		_walk(root, root, nodes, poses)
		var animations := {}
		for player in root.find_children("*", "AnimationPlayer", true, false):
			for anim_name in player.get_animation_list():
				animations[str(anim_name)] = player.get_animation(anim_name).length
		result[path] = {"nodes": nodes, "animations": animations}
		root.free()
	print("SPINDLE_GODOT " + JSON.stringify(result, "", true, true))
	quit(code)
