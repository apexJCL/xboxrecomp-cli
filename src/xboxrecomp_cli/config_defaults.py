"""The toolkit's option defaults, as the config.default.toml `new` writes.

That template (templates/new-game/packaging/config.default.toml) is the one
place the CLI holds them: `new` fills in the game's name and writes it, and
doctor reads it back to say where a game's own file differs. The values
follow the toolkit's enhancements layer (src/enhance/*.c and the
RECOMP_ENV_ENHANCE_KEYS rows of recomp_env.h, documented in its
docs/runtime/config.md) in the toolkit release this CLI ships with: a push
round publishes both, so the template gains a key in the round that
publishes the toolkit reading it (an older toolkit would log it as unused on
every launch). No game's values belong in it: a game that needs another
value sets it in its own file.

The ports' own defaults (PORT) are the one exception: keys every game ships
at another value than the toolkit's, as the in-game menu, which the ports
turn on while the toolkit leaves it off.

The menu is the same in every game: on, opened by the same
sources, the stats strip on F3, and the same comment text. The template's
[menu] and [input.actions] are that one setup, and menu_warnings says where
a game's file leaves it. [input.actions] repeats the toolkit's own defaults
(enhance_actions.c) so that a game whose [toolkit] pin predates Back+L3
among them still gets it; its keys are host actions, not options, so
neither template_defaults nor drift reads them.
"""

import os
import re
import tomllib

TEMPLATE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "templates",
    "new-game",
    "packaging",
    "config.default.toml",
)
# Where a game keeps its defaults file, relative to [package] content.
NAME = "config.default.toml"
# {key: (the template's value, the toolkit's default)} where every port
# differs from the toolkit on purpose: the menu ships on in every game.
PORT = {"menu.enabled": (True, False)}
# The table of host actions; its keys are not options (enhance_actions.c).
ACTIONS = "input.actions."
# The template's lines every game carries word for word, comments included:
# (section, key); key None is the comment block under the section's header.
MENU_LINES = (
    ("menu", "enabled"),
    ("input.actions", None),
    ("input.actions", "menu.open"),
    ("input.actions", "overlay.stats"),
)


def template_text(name):
    with open(TEMPLATE, encoding="utf-8") as f:
        return f.read().replace("@NAME@", name)


def flatten(doc, prefix=""):
    """{dotted key: value} of a TOML document's leaves."""
    out = {}
    for k, v in doc.items():
        if isinstance(v, dict):
            out.update(flatten(v, prefix + k + "."))
        else:
            out[prefix + k] = v
    return out


def template_defaults():
    """{dotted key: value} of the options the template sets (the commented
    lines, as the [textures] table, are not among them, nor the host
    actions)."""
    return {
        k: v
        for k, v in flatten(tomllib.loads(template_text(""))).items()
        if not k.startswith(ACTIONS)
    }


def template_actions():
    """{action: [bindings]} of the template's [input.actions], a single
    binding as a list of one."""
    acts = tomllib.loads(template_text("")).get("input", {}).get("actions", {})
    return {k: v if isinstance(v, list) else [v] for k, v in flatten(acts).items()}


def toolkit_defaults():
    """template_defaults() with the PORT keys at the toolkit's own value."""
    out = template_defaults()
    for k, (_, tk) in PORT.items():
        out[k] = tk
    return out


def same(a, b):
    """A game's value a equal to the template's b as the toolkit reads it:
    a float key (enhance_cfg_float) takes 20 and 20.0 alike; every other
    key wants the template's type (enhance_cfg_int refuses 1.0 and falls
    back to its default)."""
    if isinstance(b, float) and isinstance(a, (int, float)) and not isinstance(a, bool):
        return a == b
    return a == b and type(a) is type(b)


def drift(path):
    """[(key, game value, template value)] of the keys the game's file sets
    to another value than the template's, in the template's order: the
    toolkit's default, or a PORT key's port value.
    A key the file leaves out takes the toolkit's default, and a key the
    template lacks (the game's own, or one of [input]) is the game's, so
    neither is drift. Raises OSError or tomllib.TOMLDecodeError."""
    with open(path, "rb") as f:
        game = flatten(tomllib.load(f))
    return [
        (k, game[k], v)
        for k, v in template_defaults().items()
        if k in game and not same(game[k], v)
    ]


# A key line, set or commented out ("# shader = ..."), and a table header,
# commented out too ("# [textures]"): the rows a defaults file lists. A
# comment's continuation lines are indented, so they never match.
_ROW = re.compile(r"(?:#\s*)?([A-Za-z0-9_-]+|\"[^\"]+\")\s*=")
_HEADER = re.compile(r"(?:#\s*)?\[([A-Za-z0-9_.-]+)\]\s*(?:#.*)?$")


def listed_keys(text):
    """{dotted key} of the rows text lists, the commented-out ones included,
    in the file's order: the reader of a defaults file finds an option there
    whether it is set or shown at its default in a comment."""
    out, cur = {}, None
    for line in text.splitlines():
        m = _HEADER.match(line)
        if m:
            cur = m.group(1)
            continue
        m = _ROW.match(line)
        if m and cur:
            out[cur + "." + m.group(1).strip('"')] = None
    return list(out)


def missing(path):
    """[dotted key] of the template's rows (its commented ones included) that
    the game's file neither sets nor lists in a comment, in the template's
    order. The menu rows are left to menu_warnings, which says more. Raises
    OSError, UnicodeDecodeError or tomllib.TOMLDecodeError."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    have = set(flatten(tomllib.loads(text))) | set(listed_keys(text))
    return [
        k
        for k in listed_keys(template_text(""))
        if k not in have and k not in PORT and not k.startswith(ACTIONS)
    ]


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return '"%s"' % v
    return str(v)


def doctor_line(path):
    """doctor's `defaults:` line for the game's config.default.toml, or ''
    when the game has none. A differing key is a note, not a problem: a
    game may keep another value on purpose (its comment says why)."""
    if not os.path.isfile(path):
        return ""
    try:
        diff = drift(path)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return "%s: unreadable (%s)" % (NAME, e)
    if not diff:
        return "%s: the toolkit's defaults" % NAME
    return "%s: differs from the toolkit's defaults: %s" % (
        NAME,
        ", ".join(
            "%s = %s (%s %s)"
            % (k, toml_value(g), "new games" if k in PORT else "toolkit", toml_value(t))
            for k, g, t in diff
        ),
    )


def missing_line(path):
    """doctor's note on the template's rows the game's file leaves out, or ''
    (none, or no readable file: doctor_line says so). A note, not a
    problem: the toolkit's default holds for a key the file leaves out, but
    a player reads the file for the options there are, so each one goes in,
    set or as a comment, with the template's line and comment."""
    try:
        keys = missing(path)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ""
    if not keys:
        return ""
    return (
        "%s lacks the template's rows %s: copy each line and its comment, set or"
        " commented, from the CLI's templates/new-game/packaging/%s" % (NAME, ", ".join(keys), NAME)
    )


def _action_list(v):
    return v if isinstance(v, list) else [v]


# The toolkit's pad source names (input_map.c k_source_names) and the guest
# control names that stand for a source (pad_name_src: the identity map of
# xbox_PadSetupIdentity, white on left_shoulder, black on right_shoulder).
PAD_SOURCES = frozenset(
    "south east west north back guide start left_stick_click right_stick_click "
    "left_shoulder right_shoulder dpad_up dpad_down dpad_left dpad_right misc1 "
    "touchpad paddle1 paddle2 paddle3 paddle4 left_trigger right_trigger "
    "left_stick_up left_stick_down left_stick_left left_stick_right "
    "right_stick_up right_stick_down right_stick_left right_stick_right".split()
)
PAD_CONTROLS = {
    "a": "south",
    "b": "east",
    "x": "west",
    "y": "north",
    "white": "left_shoulder",
    "black": "right_shoulder",
    "left_thumb": "left_stick_click",
    "right_thumb": "right_stick_click",
}


def binding_key(text):
    """A binding as the toolkit's parser reads it (enhance_actions.c
    parse_binding), so two spellings of one input compare equal: "pad1:"
    is the default port, members are trimmed, a pad binding's members are
    a set of sources (a guest control's name, as left_thumb, means its
    source), and a key binding's names ignore case and its modifiers'
    order. A pad name counts only in lowercase ("A" is the key, "a" the
    button), as in the toolkit. Text the parser would refuse keeps its
    own spelling."""
    if not isinstance(text, str):
        return ("raw", repr(text))
    s, port, hold = text.strip(), 0, None
    m = re.match(r"pad([1-4]):", s)
    if m:
        port, s = int(m.group(1)) - 1, s[m.end() :]
    if "@" in s:
        s, _, h = s.partition("@")
        if not re.fullmatch(r"\s*\d+\s*", h):
            return ("raw", text)
        hold = int(h)
    members = [t.strip() for t in s.split("+")]
    if not all(members):
        return ("raw", text)
    srcs = []
    for t in members:
        if t != t.lower():
            break
        src = t if t in PAD_SOURCES else PAD_CONTROLS.get(t)
        if not src:
            break
        srcs.append(src)
    else:
        return ("pad", port, frozenset(srcs), hold)
    if hold is not None or port:
        return ("raw", text)
    names = [t.lower() for t in members]
    return ("key", frozenset(names[:-1]), names[-1])


def _has_binding(bindings, b):
    k = binding_key(b)
    return any(binding_key(x) == k for x in bindings)


def comment_block(text, section, key):
    """The comment that goes with key under [section] in text, words joined
    by single spaces (the column a file aligns them at is its own), or None
    when the key is not there. key None: the comment lines right under the
    section's header."""
    lines = text.splitlines()
    cur, i = None, 0
    want = re.compile(r"""\s*(%s|"%s"|'%s')\s*=""" % ((re.escape(key),) * 3)) if key else None
    while i < len(lines):
        line = lines[i]
        m = re.match(r"\[([^\]]+)\]\s*(#.*)?$", line)
        if m:
            cur = m.group(1).strip()
            if cur == section and key is None:
                words = []
                i += 1
                while i < len(lines) and lines[i].startswith("#"):
                    words.append(lines[i].lstrip("#"))
                    i += 1
                return " ".join(" ".join(words).split())
        elif cur == section and want and want.match(line) and not line.startswith(" "):
            c = _comment_at(line)
            words = [line[c + 1 :]] if c >= 0 else []
            i += 1
            while i < len(lines) and re.match(r"\s+#", lines[i]):
                words.append(lines[i].split("#", 1)[1])
                i += 1
            return " ".join(" ".join(words).split())
        i += 1
    return None


def _comment_at(line):
    """Where a key line's comment starts, or -1: a "#" inside a basic
    string ("...", where a backslash escapes the next character) or a
    literal one ('...', no escapes) is not one."""
    quote, i = None, 0
    while i < len(line):
        ch = line[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return i
        i += 1
    return -1


def toolkit_actions(tk):
    """{action: [bindings]} of the toolkit's own defaults for menu.open and
    overlay.stats, as enhance_actions_init registers them, or None when tk
    has no enhance_actions.c to read."""
    path = os.path.join(tk, "src", "enhance", "enhance_actions.c") if tk else ""
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except OSError:
        return None
    lists = {
        m.group(1): re.findall(r'"([^"]+)"', m.group(2))
        for m in re.finditer(r"static const char \*const (\w+)\[\] = \{([^}]*)\}", src)
    }
    out = {}
    for m in re.finditer(r'enhance_action_register\("([\w.]+)",\s*"[^"]*",\s*(\w+)\)', src):
        out[m.group(1)] = lists.get(m.group(2), [])
    return out


def menu_warnings(path, tk=None):
    """Where the game's config.default.toml leaves the one menu setup every
    game ships, as doctor's warnings; [] when the file is missing or
    unreadable (doctor_line says so). tk: the toolkit checkout the game
    builds, whose own defaults stand in for an action the file leaves out."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        game = flatten(tomllib.loads(text))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    tmpl = template_text("")
    out = []
    for k, (port, tk_value) in PORT.items():
        if k not in game:
            out.append(
                "%s has no %s, so the toolkit's %s holds: unlike every other game "
                "(the template's %s = %s)" % (NAME, k, toml_value(tk_value), k, toml_value(port))
            )
    tk_acts = toolkit_actions(tk)
    for act, want in template_actions().items():
        have = game.get(ACTIONS + act)
        if have is None:
            tk_have = (tk_acts or {}).get(act, [])
            if tk_acts is not None and all(_has_binding(tk_have, b) for b in want):
                continue
            out.append(
                "%s has no %s under [input.actions], and the toolkit's defaults %s %s: "
                "copy the template's line"
                % (
                    NAME,
                    act,
                    "lack" if tk_acts is not None else "may lack",
                    ", ".join(b for b in want if not _has_binding(tk_have, b)),
                )
            )
            continue
        missing = [b for b in want if not _has_binding(_action_list(have), b)]
        if missing:
            out.append(
                "%s: %s leaves out %s, which every other game has" % (NAME, act, ", ".join(missing))
            )
    for section, key in MENU_LINES:
        mine, theirs = comment_block(text, section, key), comment_block(tmpl, section, key)
        if mine is not None and theirs is not None and mine != theirs:
            out.append(
                "%s: the comment of %s is not the template's (the same text in every game)"
                % (NAME, "[%s] %s" % (section, key) if key else "[%s]" % section)
            )
    return out
