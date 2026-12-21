# Loads each imported scene and prints what Godot made of it, for tests/godot_import.py (Godot 4.7).
#   godot --headless --path PROJECT --script res://godot_check.gd -- a.glb b.glb ...
# Prints one line "SPINDLE_GODOT <json>": per scene, every node (path, class, mesh resource id, skin, the skeleton's
# bones, metadata) and every animation's length. Quits with 1 when a scene does not load.
extends SceneTree


func _node_facts(root: Node, node: Node) -> Dictionary:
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
	if node is Skeleton3D:
		var bones := []
		for i in node.get_bone_count():
			bones.append(node.get_bone_name(i))
		facts["bones"] = bones
	return facts


func _walk(root: Node, node: Node, out: Array) -> void:
	out.append(_node_facts(root, node))
	for child in node.get_children():
		_walk(root, child, out)


func _initialize() -> void:
	var result := {}
	var code := 0
	for path in OS.get_cmdline_user_args():
		var packed := load("res://" + path) as PackedScene
		if packed == null:
			push_error("spindle: cannot load " + path)
			code = 1
			continue
		var root := packed.instantiate()
		var nodes := []
		_walk(root, root, nodes)
		var animations := {}
		for player in root.find_children("*", "AnimationPlayer", true, false):
			for anim_name in player.get_animation_list():
				animations[str(anim_name)] = player.get_animation(anim_name).length
		result[path] = {"nodes": nodes, "animations": animations}
		root.free()
	print("SPINDLE_GODOT " + JSON.stringify(result))
	quit(code)
