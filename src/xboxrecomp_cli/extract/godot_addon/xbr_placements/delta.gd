@tool
extends RefCounted
## A stage scene's placements against a placement delta
## (xbr-placement-delta v1, edits/<stage>.toml): collect turns the nodes
## into the delta, apply turns a delta back into the nodes. No editor API
## here, so a headless --script run drives it the same way the plugin does.
##
## The scene holds the stage's placements glTF as its "placements" child,
## with one node per set and one per record under it. A record node's
## transform relative to its set node is the record: the translation is
## its position in the game's world, the basis is turn * Rz * Ry * Rx of
## its radians, turn being the half turn about X a "-y" placement_world
## puts between them. A node's "extras" meta (the glTF extras) names the
## record: set, entry, index and check. The glTF itself is the reference
## the nodes are compared with, so a node only moved by float noise is no
## edit, and the record's stored angles (which may run many turns) are
## written back only when its basis really changed.

const Toml := preload("toml_lite.gd")
const FORMAT := "xbr-placement-delta"
const VERSION := 1
const POS_EPS := 1e-4
const BASIS_EPS := 1e-5
const META_REMOVED := "xbr_removed"
const META_ADD := "xbr_add"
const META_ADD_ENTRY := "xbr_add_entry"


static func load_game(path: String) -> Dictionary:
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null:
		return {}
	var j = JSON.parse_string(f.get_as_text())
	return j if j is Dictionary else {}


static func stage_info(game: Dictionary, stage: String) -> Dictionary:
	for st in game.get("stages", []):
		if st["name"] == stage:
			return st
	return {}


static func turn(game: Dictionary) -> Basis:
	if game.get("placement_world", "y") == "-y":
		return Basis(Vector3.RIGHT, PI)
	return Basis.IDENTITY


static func edits_path(stage: String) -> String:
	return "res://edits/%s.toml" % stage


## The record a node stands for, {} for a node that is not one.
static func info(node: Node) -> Dictionary:
	if not node.has_meta("extras"):
		return {}
	var x = node.get_meta("extras")
	if not x is Dictionary or not x.has("set") or not x.has("entry") or not x.has("check"):
		return {}
	return x


static func key(set_name: String, entry, index) -> String:
	return "%s/%d/%d" % [set_name, int(entry), int(index)]


static func set_nodes(root: Node, game: Dictionary) -> Dictionary:
	var out := {}
	var pl := root.get_node_or_null("placements")
	if pl == null:
		return out
	for s in game.get("sets", []):
		var n := pl.get_node_or_null(NodePath(s["name"]))
		if n is Node3D:
			out[s["name"]] = n
	return out


## {node name: Transform3D} of every record node as the glTF has it.
static func originals(stage: String) -> Dictionary:
	var out := {}
	var ps = load("res://stages/%s/%s_placements.gltf" % [stage, stage])
	if not ps is PackedScene:
		return out
	var inst: Node = ps.instantiate()
	for set_node in inst.get_children():
		for n in set_node.get_children():
			if n is Node3D and not info(n).is_empty():
				out[String(n.name)] = n.transform
	inst.free()
	return out


static func local_xf(node: Node3D, set_node: Node3D) -> Transform3D:
	if node.get_parent() == set_node or not node.is_inside_tree():
		return node.transform
	return set_node.global_transform.affine_inverse() * node.global_transform


static func record_xf(game: Dictionary, pos: Vector3, rot: Vector3) -> Transform3D:
	return Transform3D(turn(game) * Basis.from_euler(rot, EULER_ORDER_ZYX), pos)


static func rot_of(game: Dictionary, b: Basis) -> Vector3:
	return (turn(game).inverse() * b.orthonormalized()).get_euler(EULER_ORDER_ZYX)


static func _vec(v) -> Vector3:
	return Vector3(float(v[0]), float(v[1]), float(v[2]))


static func _arr(v: Vector3) -> Array:
	return [v.x, v.y, v.z]


static func _basis_moved(a: Basis, b: Basis) -> bool:
	for i in 3:
		if (a[i] - b[i]).length() > BASIS_EPS:
			return true
	return false


static func _pos_moved(a: Vector3, b: Vector3) -> bool:
	var d := (a - b).abs()
	return maxf(d.x, maxf(d.y, d.z)) > POS_EPS


## The record nodes by key and the copies (nodes with META_ADD, or a
## record's duplicate under another name) by set.
static func scan(root: Node, game: Dictionary, orig: Dictionary) -> Dictionary:
	var records := {}
	var adds := []
	var sets := set_nodes(root, game)
	for set_name in sets:
		for n in sets[set_name].get_children():
			if not n is Node3D:
				continue
			var x := info(n)
			if x.is_empty() or x["set"] != set_name:
				continue
			if orig.has(String(n.name)) and not n.has_meta(META_ADD):
				records[key(set_name, x["entry"], x["index"])] = n
			else:
				adds.append(n)
	return {"records": records, "adds": adds, "sets": sets}


## The delta of the scene: a move for each record node off its glTF
## transform, a remove for each hidden one, an add for each copy. prev is
## the delta last read or written (its focus and auto_restart carry over).
static func collect(root: Node, game: Dictionary, stage: String, orig: Dictionary, prev := {}) -> Dictionary:
	var st := stage_info(game, stage)
	var d := {
		"format": FORMAT,
		"version": VERSION,
		"game": game.get("game", ""),
		"release": game.get("release", ""),
		"stage": stage,
		"stage_index": int(st.get("index", -1)),
	}
	if prev.has("auto_restart"):
		d["auto_restart"] = prev["auto_restart"]
	if prev.has("focus"):
		d["focus"] = prev["focus"]
	var sc := scan(root, game, orig)
	var rows := []
	var order := {}
	var i := 0
	for s in game.get("sets", []):
		order[s["name"]] = i
		i += 1
	var keys: Array = sc["records"].keys()
	keys.sort_custom(func(a, b):
		var xa := info(sc["records"][a])
		var xb := info(sc["records"][b])
		var ka := [order.get(xa["set"], 99), int(xa["entry"]), int(xa["index"])]
		var kb := [order.get(xb["set"], 99), int(xb["entry"]), int(xb["index"])]
		return ka < kb)
	for k in keys:
		var n: Node3D = sc["records"][k]
		var x := info(n)
		var row := {"set": x["set"], "entry": int(x["entry"]), "index": int(x["index"]), "check": x["check"]}
		if n.get_meta(META_REMOVED, false):
			row["remove"] = true
			rows.append(row)
			continue
		var cur := local_xf(n, sc["sets"][x["set"]])
		var o: Transform3D = orig[String(n.name)]
		var moved := false
		if _pos_moved(cur.origin, o.origin):
			row["pos"] = _arr(cur.origin)
			moved = true
		if _basis_moved(cur.basis.orthonormalized(), o.basis.orthonormalized()):
			if not row.has("pos"):
				row["pos"] = _arr(cur.origin)
			row["rot"] = _arr(rot_of(game, cur.basis))
			moved = true
		if moved:
			rows.append(row)
	var used := {}
	for n in sc["adds"]:
		if n.has_meta(META_ADD):
			used[String(n.get_meta(META_ADD))] = true
	var next := 1
	for n in sc["adds"]:
		if n.get_meta(META_REMOVED, false):
			continue
		var x := info(n)
		var id := String(n.get_meta(META_ADD, ""))
		if id == "":
			while used.has("a%d" % next):
				next += 1
			id = "a%d" % next
			used[id] = true
			n.set_meta(META_ADD, id)
		var cur := local_xf(n, sc["sets"][x["set"]])
		rows.append({
			"set": x["set"],
			"entry": int(n.get_meta(META_ADD_ENTRY, x["entry"])),
			"add": id,
			"from_entry": int(x["entry"]),
			"from_index": int(x["index"]),
			"from_check": x["check"],
			"pos": _arr(cur.origin),
			"rot": _arr(rot_of(game, cur.basis)),
		})
	d["edit"] = rows
	return d


## Puts the scene in the delta's state: every record node back at its
## glTF transform and shown, copies the delta does not name freed, then
## each row applied. Returns the rows it could not place, as text.
static func apply(root: Node, game: Dictionary, stage: String, orig: Dictionary, d: Dictionary) -> Array:
	var problems := []
	var sc := scan(root, game, orig)
	for k in sc["records"]:
		var n: Node3D = sc["records"][k]
		n.transform = orig[String(n.name)]
		n.visible = true
		n.remove_meta(META_REMOVED)
	var by_id := {}
	for n in sc["adds"]:
		by_id[String(n.get_meta(META_ADD, ""))] = n
	var wanted := {}
	for e in d.get("edit", []):
		if e.has("add"):
			wanted[String(e["add"])] = true
	for id in by_id:
		if not wanted.has(id):
			by_id[id].get_parent().remove_child(by_id[id])
			by_id[id].free()
	var line := 0
	for e in d.get("edit", []):
		line += 1
		var set_name := String(e.get("set", ""))
		if not sc["sets"].has(set_name):
			problems.append("edit %d: no set %s in the scene" % [line, set_name])
			continue
		if e.has("add"):
			var src: Node3D = sc["records"].get(key(set_name, e.get("from_entry", -1), e.get("from_index", -1)))
			if src == null or info(src)["check"] != e.get("from_check", ""):
				problems.append("edit %d: add %s copies no record of this export" % [line, e["add"]])
				continue
			var n: Node3D = by_id.get(String(e["add"]))
			if n == null:
				n = add_copy(root, src, String(e["add"]))
			n.set_meta(META_ADD_ENTRY, int(e.get("entry", info(src)["entry"])))
			n.transform = record_xf(game, _vec(e.get("pos", _arr(src.transform.origin))),
				_vec(e.get("rot", _arr(rot_of(game, src.transform.basis)))))
			continue
		var n2: Node3D = sc["records"].get(key(set_name, e.get("entry", -1), e.get("index", -1)))
		if n2 == null or info(n2)["check"] != e.get("check", ""):
			problems.append("edit %d: %s %s/%s is no record of this export" % [line, set_name, e.get("entry"), e.get("index")])
			continue
		if e.get("remove", false):
			mark_removed(n2, true)
			continue
		var o: Transform3D = orig[String(n2.name)]
		var pos := _vec(e["pos"]) if e.has("pos") else o.origin
		n2.transform = Transform3D(record_xf(game, pos, _vec(e["rot"])).basis if e.has("rot") else o.basis, pos)
	return problems


static func mark_removed(n: Node3D, removed: bool) -> void:
	n.visible = not removed
	if removed:
		n.set_meta(META_REMOVED, true)
	else:
		n.remove_meta(META_REMOVED)


## A copy of a record node under the same set, owned by the scene so it is
## saved with it.
static func add_copy(root: Node, src: Node3D, id: String) -> Node3D:
	var n: Node3D = src.duplicate()
	n.name = "%s_add_%s" % [src.name, id]
	n.set_meta(META_ADD, id)
	n.remove_meta(META_REMOVED)
	n.visible = true
	src.get_parent().add_child(n)
	_own(n, root)
	return n


static func _own(n: Node, root: Node) -> void:
	n.owner = root
	for c in n.get_children():
		_own(c, root)


## {pool: [records after the delta, cap]} for the stage's capped sets,
## counting the scene's own nodes.
static func counts(root: Node, game: Dictionary, orig: Dictionary) -> Dictionary:
	var sc := scan(root, game, orig)
	var per := {}
	for k in sc["records"]:
		var n: Node3D = sc["records"][k]
		if not n.get_meta(META_REMOVED, false):
			var s: String = info(n)["set"]
			per[s] = per.get(s, 0) + 1
	for n in sc["adds"]:
		if not n.get_meta(META_REMOVED, false):
			var s2: String = info(n)["set"]
			per[s2] = per.get(s2, 0) + 1
	var pools := {}
	for s in game.get("sets", []):
		if not s.has("cap"):
			continue
		var pool: String = s.get("cap_pool", s["name"])
		var cur: Array = pools.get(pool, [0, int(s["cap"])])
		pools[pool] = [cur[0] + per.get(s["name"], 0), mini(cur[1], int(s["cap"]))]
	return pools


## What the plugin refuses to save: add ids twice, and a pool past its
## cap when the delta adds to it.
static func problems_of(d: Dictionary, pools: Dictionary, game: Dictionary) -> Array:
	var out := []
	var ids := {}
	var net := {}
	var pool_of := {}
	for s in game.get("sets", []):
		pool_of[s["name"]] = s.get("cap_pool", s["name"])
	for e in d.get("edit", []):
		if e.has("add"):
			if ids.has(e["add"]):
				out.append("add id %s twice" % e["add"])
			ids[e["add"]] = true
			net[pool_of.get(e["set"], "")] = net.get(pool_of.get(e["set"], ""), 0) + 1
		elif e.get("remove", false):
			net[pool_of.get(e["set"], "")] = net.get(pool_of.get(e["set"], ""), 0) - 1
	for pool in pools:
		if pools[pool][0] > pools[pool][1] and net.get(pool, 0) > 0:
			out.append("%s: %d records, past the cap of %d" % [pool, pools[pool][0], pools[pool][1]])
	return out


static func read_file(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {"data": {}, "error": ""}
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null:
		return {"data": {}, "error": "cannot read %s" % path}
	var r := Toml.parse(f.get_as_text())
	if r["error"] != "":
		r["error"] = "%s: %s" % [path, r["error"]]
	return r


## Writes the delta through a temporary file and a rename, so a game
## watching the file never reads half of it. "" or the error.
static func write_file(path: String, d: Dictionary) -> String:
	var abs_path := ProjectSettings.globalize_path(path)
	DirAccess.make_dir_recursive_absolute(abs_path.get_base_dir())
	var tmp := abs_path + ".tmp"
	var f := FileAccess.open(tmp, FileAccess.WRITE)
	if f == null:
		return "cannot write %s (%s)" % [tmp, error_string(FileAccess.get_open_error())]
	f.store_string(Toml.dump(d))
	f.close()
	var err := DirAccess.rename_absolute(tmp, abs_path)
	if err != OK:
		return "cannot rename %s to %s (%s)" % [tmp, abs_path, error_string(err)]
	return ""
