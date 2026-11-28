@tool
extends RefCounted
## The one TOML shape a placement delta uses (xbr-placement-delta v1):
## top-level scalars, one [focus] table and [[edit]] arrays of tables, each
## value a string, a bool, a number or a one-line array of numbers. Godot
## has no TOML class; this reads what dump writes and what a person types
## in that shape, and refuses the rest with a line number. No inline tables.

const HEAD := ["format", "version", "game", "release", "stage", "stage_index", "auto_restart"]
const EDIT := [
	"set", "entry", "index", "check", "remove", "add",
	"from_entry", "from_index", "from_check", "pos", "rot",
]


## {"data": Dictionary, "error": ""} or {"data": {}, "error": "line N: why"}.
## [[edit]] tables land in data["edit"] (an Array), [focus] in data["focus"].
static func parse(text: String) -> Dictionary:
	var data := {}
	var cur := data
	var n := 0
	for raw in text.split("\n"):
		n += 1
		var line := _strip_comment(raw).strip_edges()
		if line == "":
			continue
		if line.begins_with("[["):
			if not line.ends_with("]]"):
				return _err(n, "an unclosed [[table]]")
			var name := line.substr(2, line.length() - 4).strip_edges()
			if not data.has(name):
				data[name] = []
			if not data[name] is Array:
				return _err(n, "%s is not an array of tables" % name)
			cur = {}
			data[name].append(cur)
			continue
		if line.begins_with("["):
			if not line.ends_with("]"):
				return _err(n, "an unclosed [table]")
			var tname := line.substr(1, line.length() - 2).strip_edges()
			if data.has(tname):
				return _err(n, "[%s] twice" % tname)
			cur = {}
			data[tname] = cur
			continue
		var eq := line.find("=")
		if eq <= 0:
			return _err(n, "not key = value")
		var key := line.substr(0, eq).strip_edges()
		if key.begins_with("\"") and key.ends_with("\"") and key.length() >= 2:
			key = key.substr(1, key.length() - 2)
		if cur.has(key):
			return _err(n, "%s twice" % key)
		var v = _value(line.substr(eq + 1).strip_edges())
		if v is Dictionary and v.has("__error"):
			return _err(n, v["__error"])
		cur[key] = v
	return {"data": data, "error": ""}


## The delta as TOML: the head keys in HEAD's order, [focus], then each
## [[edit]] with its keys in EDIT's order; keys neither names follow in
## sorted order.
static func dump(d: Dictionary) -> String:
	var out := PackedStringArray()
	for k in _ordered(d, HEAD):
		if d[k] is Dictionary or (d[k] is Array and k == "edit"):
			continue
		out.append("%s = %s" % [k, _text(d[k])])
	if d.has("focus") and d["focus"] is Dictionary:
		out.append("")
		out.append("[focus]")
		for k in _ordered(d["focus"], ["pos"]):
			out.append("%s = %s" % [k, _text(d["focus"][k])])
	for e in d.get("edit", []):
		out.append("")
		out.append("[[edit]]")
		for k in _ordered(e, EDIT):
			out.append("%s = %s" % [k, _text(e[k])])
	return "\n".join(out) + "\n"


## A float as TOML always reads it as one (a bare "5" is an integer), with
## enough digits for an f32 position. Callers never pass NaN or infinity.
static func num(v: float) -> String:
	var s := String.num(v, 6)
	if not ("." in s or "e" in s):
		s += ".0"
	return s


static func _err(n: int, why: String) -> Dictionary:
	return {"data": {}, "error": "line %d: %s" % [n, why]}


static func _ordered(d: Dictionary, first: Array) -> Array:
	var out := []
	for k in first:
		if d.has(k):
			out.append(k)
	var rest := []
	for k in d.keys():
		if not k in first:
			rest.append(k)
	rest.sort()
	return out + rest


static func _text(v) -> String:
	match typeof(v):
		TYPE_BOOL:
			return "true" if v else "false"
		TYPE_INT:
			return str(v)
		TYPE_FLOAT:
			return num(v)
		TYPE_STRING, TYPE_STRING_NAME:
			return "\"%s\"" % String(v).replace("\\", "\\\\").replace("\"", "\\\"")
		TYPE_VECTOR3:
			return "[%s, %s, %s]" % [num(v.x), num(v.y), num(v.z)]
		TYPE_ARRAY, TYPE_PACKED_FLOAT32_ARRAY, TYPE_PACKED_FLOAT64_ARRAY:
			var parts := PackedStringArray()
			for a in v:
				parts.append(_text(a))
			return "[%s]" % ", ".join(parts)
	return "\"%s\"" % str(v)


static func _strip_comment(line: String) -> String:
	var in_str := false
	var i := 0
	while i < line.length():
		var c := line[i]
		if in_str and c == "\\":
			i += 2
			continue
		if c == "\"":
			in_str = not in_str
		elif c == "#" and not in_str:
			return line.substr(0, i)
		i += 1
	return line


static func _value(s: String):
	if s == "true":
		return true
	if s == "false":
		return false
	if s.begins_with("\""):
		if s.length() < 2 or not s.ends_with("\""):
			return {"__error": "an unclosed string"}
		return s.substr(1, s.length() - 2).replace("\\\"", "\"").replace("\\\\", "\\")
	if s.begins_with("["):
		if not s.ends_with("]"):
			return {"__error": "an array on one line only"}
		var out := []
		var body := s.substr(1, s.length() - 2).strip_edges()
		if body == "":
			return out
		for part in body.split(","):
			var p := part.strip_edges()
			if p == "":
				continue
			var v = _value(p)
			if v is Dictionary or v is Array or v is String or v is bool:
				return {"__error": "an array of numbers only"}
			out.append(v)
		return out
	var t := s.replace("_", "")
	if t.is_valid_int():
		return t.to_int()
	if t.begins_with("0x") and t.substr(2).is_valid_hex_number():
		return t.substr(2).hex_to_int()
	if t.is_valid_float():
		return t.to_float()
	return {"__error": "not a value: %s" % s}
