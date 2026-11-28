@tool
extends EditorPlugin
## The placement editor of an `xbr extract --placements` project. Open a
## stage scene, move or turn its placement nodes with the usual gizmos,
## hide one with "Mark removed", copy one with "Add copy"; saving the scene
## (or "Save delta") writes edits/<stage>.toml, the placement delta the
## game's mod reads (delta.gd has the format). Opening the scene again puts
## the nodes where that file says, so the file, not the scene, is the truth.

const Delta := preload("delta.gd")
const GAME_JSON := "res://addons/xbr_placements/game.json"

var game := {}
var dock: VBoxContainer
var status: Label
var counts_label: Label
var applied := {}
var orig_cache := {}
var prev := {}


func _enter_tree() -> void:
	game = Delta.load_game(GAME_JSON)
	dock = VBoxContainer.new()
	dock.name = "Placements"
	status = Label.new()
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	counts_label = Label.new()
	counts_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dock.add_child(status)
	for b in [
		["Save delta", _save],
		["Set focus here", _focus],
		["Revert node", _revert],
		["Mark removed", _remove],
		["Add copy", _add],
		["Check", _check],
	]:
		var btn := Button.new()
		btn.text = b[0]
		btn.pressed.connect(b[1])
		dock.add_child(btn)
	dock.add_child(counts_label)
	add_control_to_dock(DOCK_SLOT_RIGHT_UL, dock)
	scene_changed.connect(_on_scene_changed)
	scene_saved.connect(_on_scene_saved)
	_on_scene_changed(EditorInterface.get_edited_scene_root())


func _exit_tree() -> void:
	if scene_changed.is_connected(_on_scene_changed):
		scene_changed.disconnect(_on_scene_changed)
	if scene_saved.is_connected(_on_scene_saved):
		scene_saved.disconnect(_on_scene_saved)
	if dock:
		remove_control_from_docks(dock)
		dock.queue_free()


func _stage(root: Node) -> String:
	if root == null:
		return ""
	# xbr extract writes each stage scene as res://<stage>.tscn.
	var p := root.scene_file_path
	var stage := p.get_file().get_basename()
	if p == "res://%s.tscn" % stage and not Delta.stage_info(game, stage).is_empty():
		return stage
	return ""


func _orig(stage: String) -> Dictionary:
	if not orig_cache.has(stage):
		orig_cache[stage] = Delta.originals(stage)
	return orig_cache[stage]


func _say(text: String, warn := false) -> void:
	if status:
		status.text = text
	# The Output panel keeps what a toast shows only for a moment.
	print("xbr placements: ", text)
	var t := EditorInterface.get_editor_toaster()
	if t:
		t.push_toast(text, EditorToaster.SEVERITY_WARNING if warn else EditorToaster.SEVERITY_INFO)


func _on_scene_changed(root: Node) -> void:
	var stage := _stage(root)
	if stage == "":
		if status:
			status.text = "Open a stage scene (res://<stage>.tscn)."
		return
	# Once per opened scene: later switches back to its tab keep the
	# unsaved work in the nodes.
	if applied.get(root.get_instance_id(), false):
		_refresh(root, stage)
		return
	applied[root.get_instance_id()] = true
	var r := Delta.read_file(Delta.edits_path(stage))
	if r["error"] != "":
		_say(r["error"], true)
		return
	prev[stage] = r["data"]
	var problems := Delta.apply(root, game, stage, _orig(stage), r["data"])
	for p in problems:
		push_warning("xbr placements: " + p)
	var n: int = r["data"].get("edit", []).size()
	_say("%s: %d edits read%s" % [stage, n, (", %d not placed" % problems.size()) if problems else ""], not problems.is_empty())
	_refresh(root, stage)


func _on_scene_saved(path: String) -> void:
	var root := EditorInterface.get_edited_scene_root()
	if root and root.scene_file_path == path and _stage(root) != "":
		_save()


func _refresh(root: Node, stage: String) -> void:
	var pools := Delta.counts(root, game, _orig(stage))
	var lines := PackedStringArray()
	for pool in pools:
		lines.append("%s: %d / %d" % [pool, pools[pool][0], pools[pool][1]])
	counts_label.text = "\n".join(lines)


func _save() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		_say("No stage scene open.", true)
		return
	var d := Delta.collect(root, game, stage, _orig(stage), prev.get(stage, {}))
	var problems := Delta.problems_of(d, Delta.counts(root, game, _orig(stage)), game)
	if problems:
		_say("Not saved: " + "; ".join(problems), true)
		return
	var err := Delta.write_file(Delta.edits_path(stage), d)
	if err != "":
		_say(err, true)
		return
	prev[stage] = d
	_say("%s: %d edits saved to %s" % [stage, d["edit"].size(), Delta.edits_path(stage)])
	_refresh(root, stage)


func _selected_records() -> Array:
	var out := []
	for n in EditorInterface.get_selection().get_selected_nodes():
		if n is Node3D and not Delta.info(n).is_empty():
			out.append(n)
	return out


func _focus() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		return
	var sets := Delta.set_nodes(root, game)
	if sets.is_empty():
		return
	var cam := EditorInterface.get_editor_viewport_3d(0).get_camera_3d()
	# The game's world is the set nodes' frame, so the camera goes through
	# their inverse; every set node carries the same turn.
	var set_node: Node3D = sets.values()[0]
	var p := set_node.global_transform.affine_inverse() * cam.global_position
	var d: Dictionary = prev.get(stage, {}).duplicate(true)
	d["focus"] = {"pos": [p.x, p.y, p.z]}
	prev[stage] = d
	_say("Focus set to %.1f, %.1f, %.1f; saved with the delta." % [p.x, p.y, p.z])


func _revert() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		return
	var orig := _orig(stage)
	var undo := get_undo_redo()
	undo.create_action("Revert placement")
	for n in _selected_records():
		if orig.has(String(n.name)) and not n.has_meta(Delta.META_ADD):
			undo.add_do_property(n, "transform", orig[String(n.name)])
			undo.add_undo_property(n, "transform", n.transform)
			undo.add_do_method(Delta, "mark_removed", n, false)
			undo.add_undo_method(Delta, "mark_removed", n, n.get_meta(Delta.META_REMOVED, false))
	undo.commit_action()
	_refresh(root, stage)


func _remove() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		return
	var undo := get_undo_redo()
	undo.create_action("Mark placement removed")
	for n in _selected_records():
		if n.has_meta(Delta.META_ADD):
			# A copy is just deleted; the delta never had it.
			undo.add_do_method(n.get_parent(), "remove_child", n)
			undo.add_undo_method(n.get_parent(), "add_child", n)
			undo.add_undo_property(n, "owner", root)
			undo.add_undo_reference(n)
		else:
			var was: bool = n.get_meta(Delta.META_REMOVED, false)
			undo.add_do_method(Delta, "mark_removed", n, not was)
			undo.add_undo_method(Delta, "mark_removed", n, was)
	undo.commit_action()
	_refresh(root, stage)


func _add() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		return
	var sel := _selected_records()
	if sel.is_empty():
		_say("Select a placement to copy.", true)
		return
	var src: Node3D = sel[0]
	var used := {}
	for n in Delta.scan(root, game, _orig(stage))["adds"]:
		used[String(n.get_meta(Delta.META_ADD, ""))] = true
	var i := 1
	while used.has("a%d" % i):
		i += 1
	var n := Delta.add_copy(root, src, "a%d" % i)
	n.transform = Transform3D(src.transform.basis, src.transform.origin + Vector3(0, 0, 1))
	EditorInterface.get_selection().clear()
	EditorInterface.get_selection().add_node(n)
	EditorInterface.mark_scene_as_unsaved()
	_say("Copied %s as add a%d; move it, then save." % [src.name, i])
	_refresh(root, stage)


func _check() -> void:
	var root := EditorInterface.get_edited_scene_root()
	var stage := _stage(root)
	if stage == "":
		return
	var file := ProjectSettings.globalize_path(Delta.edits_path(stage))
	var out_dir := ProjectSettings.globalize_path("res://")
	# The game's root is the first directory above the export with a
	# game.toml; none means the export was moved, and the check is skipped.
	var dir := out_dir.get_base_dir()
	var game_root := ""
	for _i in 12:
		if FileAccess.file_exists(dir.path_join("game.toml")):
			game_root = dir
			break
		var up := dir.get_base_dir()
		if up == dir:
			break
		dir = up
	if game_root == "":
		_say("No game.toml above %s: run xbr extract delta-check %s yourself." % [out_dir, file], true)
		return
	var output := []
	var rc := OS.execute("xbr", ["--game", game_root, "extract", "delta-check", file, "--export", out_dir], output, true)
	var text := "\n".join(output).strip_edges()
	print(text)
	_say("delta-check: %s" % ("ok" if rc == 0 else "errors (see Output)"), rc != 0)
