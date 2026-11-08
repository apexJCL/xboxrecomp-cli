"""The toolkit's scripted pad (RECOMP_DEBUG=pad_script=), read and written.

The runtime's grammar (xboxrecomp src/usb/pad_script.c), mirrored so a
scenario's script is checked before a run spends minutes on a typo, and a
pad_record file becomes a scenario's pad_script:

  <ms>:<button>[+<button>...][:<hold ms>]         wall time from the first pad
                                                   report, default hold 150 ms
  f<flip>:<button>[+<button>...][:<hold>[f]]      the executor's flip count
                                                   ("[GPU] flip N"), the hold
                                                   in flips, default 9

Numbers are decimal (the runtime reads them base 10; a leading zero is
refused here, where it reads as a typo). A p2- .. p4- prefix on the
buttons targets that pad. A stick axis may be set to a value, lx=<v> (ly,
rx, ry; -32768..32767, up positive). Entries are comma, space or newline
separated; "#" comments run to the end of the line.
RECOMP_DEBUG=pad_record=FILE writes f<flip> steps, one per line, after a
"#" header: the buttons, and the sticks as lx=<v> steps.

A recording from the in-game menu (openspec pad-recording-ui) adds:

  g<poll>:...                                      the game's pad polls
  <clock><n>:@end                                  the record's end
  <clock><n>:!<action>                             a host action it fires
  # xbr-export: pad 1 / # xbr-pad: key = value     its header (pad_header.c)

and plays as a chain of up to 8 files (RECOMP_PAD_SCRIPT=@a.pad;@b.pad),
PAD_STEPS_MAX steps over the whole chain. read(), read_header(),
file_check() and chain_check() mirror the runtime's lenient reader and
its refusals word for word, so `report inspect` says what the game would.

Stdlib only."""

import os
import re

STICKS = ("lleft", "lright", "lup", "ldown", "rleft", "rright", "rup", "rdown")
BUTTONS = (
    "up",
    "down",
    "left",
    "right",
    "start",
    "back",
    "lthumb",
    "rthumb",
    "a",
    "b",
    "x",
    "y",
    "black",
    "white",
    "lt",
    "rt",
)
NAMES = frozenset(BUTTONS + STICKS)
AXES = ("lx", "ly", "rx", "ry")
_AXIS = re.compile(r"^(lx|ly|rx|ry)=(-?\d+)$")
HOLD_MS = 150
HOLD_FLIPS = 9
# pad_script.h PAD_STEPS_MAX: one cap for a record, an import, the env
# script and a whole chain.
PAD_STEPS_MAX = 131072
MAX_STEPS = PAD_STEPS_MAX
ANALOG = ("a", "b", "x", "y", "black", "white", "lt", "rt")
_DEPTH = re.compile(r"^(a|b|x|y|black|white|lt|rt)=([0-9]{1,3})$")
_ACTION = re.compile(r"[a-z0-9_.]{1,47}")

_ENTRY = re.compile(
    r"^(?P<f>[fFgG])?(?P<at>\d+):(?:[pP](?P<pad>[1-4])-)?"
    r"(?P<buttons>[^:]+)(?::(?P<hold>\d+)(?P<hf>[fF])?)?$"
)


class PadScriptError(ValueError):
    pass


class Step:
    """by_flip: 0 a step in ms, 1 in flips (f), 2 in polls (g); True
    reads as 1. end: the record's @end; action: the !<name> it fires."""

    __slots__ = ("by_flip", "at", "hold", "pad", "buttons", "end", "action")

    def __init__(self, by_flip, at, hold, pad=0, buttons=(), end=False, action=None):
        self.by_flip = int(by_flip)
        self.at = at
        self.hold = hold
        self.pad = pad
        self.buttons = tuple(buttons)
        self.end = end
        self.action = action

    def __eq__(self, other):
        return isinstance(other, Step) and all(
            getattr(self, k) == getattr(other, k) for k in self.__slots__
        )

    def __repr__(self):
        return "Step(%s)" % format_step(self)


def entries(text):
    """The script's entries, comments and separators dropped."""
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        out += [e for e in re.split(r"[,\s]+", line) if e]
    return out


def _number(e, v):
    if len(v) > 1 and v[0] == "0":
        raise PadScriptError("pad_script: %r: %s has a leading zero" % (e, v))
    return int(v, 10)


def _axis_ok(name):
    m = _AXIS.match(name)
    if not m:
        return False
    v = m.group(2).lstrip("-")
    return (len(v) == 1 or v[0] != "0") and -32768 <= int(m.group(2)) <= 32767


def _depth_ok(name):
    """ "lt=97": an analog button at a depth of 1..255."""
    m = _DEPTH.match(name)
    return bool(m) and m.group(2)[0] != "0" and 1 <= int(m.group(2)) <= 255


def parse(text):
    """The steps of a script; PadScriptError names the first bad entry.
    Stricter than the runtime, which warns and goes on: an unknown button
    there is a press that never happens. No @open: anchors here (read()
    counts them)."""
    steps = []
    clock = 0
    for e in entries(text):
        m = _ENTRY.match(e)
        if not m:
            raise PadScriptError(
                "pad_script: bad entry %r (want <ms>:btn[+btn][:hold], "
                "f<flip>:btn[+btn][:hold] or g<poll>:...)" % e
            )
        by_flip = {"": 0, "f": 1, "g": 2}[(m.group("f") or "").lower()]
        if by_flip:
            if clock and clock != by_flip:
                raise PadScriptError("pad_script: %r: f<flip> and g<poll> steps in one script" % e)
            clock = by_flip
        if m.group("hf") and not by_flip:
            raise PadScriptError("pad_script: %r: a hold in flips on a step timed in ms" % e)
        at = _number(e, m.group("at"))
        pad = int(m.group("pad") or 1) - 1
        body = m.group("buttons")
        if body.lower() == "@end" or body.startswith("!"):
            if not by_flip or m.group("pad") or m.group("hold"):
                raise PadScriptError(
                    "pad_script: %r: %s needs f<flip> or g<poll>, no pad and no hold"
                    % (e, "@end" if body.startswith("@") else "an action")
                )
            if body.startswith("!"):
                if not _ACTION.fullmatch(body[1:]):
                    raise PadScriptError("pad_script: %r: an action name is [a-z0-9_.]" % e)
                steps.append(Step(by_flip, at, 1, action=body[1:]))
            else:
                steps.append(Step(by_flip, at, 0, end=True))
            continue
        names = body.lower().split("+")
        bad = [n for n in names if n not in NAMES and not _axis_ok(n) and not _depth_ok(n)]
        if bad:
            raise PadScriptError(
                "pad_script: %r: unknown button %s (known: %s, lx=<v> ly rx ry"
                " in -32768..32767, and <a|b|x|y|black|white|lt|rt>=1..255)"
                % (e, ", ".join(bad), " ".join(BUTTONS + STICKS))
            )
        hold = m.group("hold")
        steps.append(
            Step(
                by_flip,
                at,
                _number(e, hold) if hold else HOLD_FLIPS if by_flip else HOLD_MS,
                pad,
                names,
            )
        )
    if len(steps) > PAD_STEPS_MAX:
        raise PadScriptError(
            "pad_script: %d steps, the runtime keeps %d" % (len(steps), PAD_STEPS_MAX)
        )
    return steps


def format_step(st):
    clock = ("", "f", "g")[st.by_flip]
    if st.end:
        return "%s%d:@end" % (clock, st.at)
    if st.action:
        return "%s%d:!%s" % (clock, st.at, st.action)
    return "%s%d:%s%s:%d" % (
        clock,
        st.at,
        "p%d-" % (st.pad + 1) if st.pad else "",
        "+".join(st.buttons),
        st.hold,
    )


def to_script(steps):
    """The comma-joined form a scenario's RECOMP_DEBUG pad_script= takes."""
    return ",".join(format_step(s) for s in steps)


def from_record(text, start=None, end=None, shift=0):
    """A pad_record file's steps, cut to those starting in [start, end) and
    moved by shift flips. Only flip-timed steps: a millisecond step in a
    recording is not one the recorder wrote."""
    out = []
    for st in parse(text):
        if st.end:
            continue  # a scenario's run ends on its own
        if st.by_flip != 1:
            raise PadScriptError("pad_record: %s is not timed in flips" % format_step(st))
        if st.action:
            raise PadScriptError("pad_record: %s fires a host action" % format_step(st))
        if start is not None and st.at < start:
            continue
        if end is not None and st.at >= end:
            continue
        at = st.at + shift
        if at < 0:
            raise PadScriptError("pad_record: --shift moves %s before flip 0" % format_step(st))
        out.append(Step(True, at, st.hold, st.pad, st.buttons))
    # The recorder writes a step when it ends, so a short press written
    # inside a long stick hold comes before it; by start flip (stable, so
    # same-flip steps keep the file's order), as a reader of the range and
    # a concatenation with another script expect.
    out.sort(key=lambda st: st.at)
    return out


_DEBUG_PAD = re.compile(r"(?:^|,)pad_script=(.*)")


_KEY = re.compile(r"[a-z_][a-z_0-9]*")
_FLIP = re.compile(r"f\d+")


def script_of(debug):
    """The pad_script= value in a RECOMP_DEBUG list, or None. pad_script is a
    comma key: the runtime glues each later fragment onto it until one whose
    key (the text before any '=', trimmed) is another key, whatever its
    value holds (pad_record=Z:/x.pad ends it too). The runtime knows its key
    table; here a key is any lower-case name, which no step is: a step's
    key part starts with a digit or holds a ':' (f10:a, f10:lx=0.5)."""
    m = _DEBUG_PAD.search(debug or "")
    if not m:
        return None
    parts = []
    for frag in m.group(1).split(","):
        key = frag.split("=", 1)[0].strip()
        if _KEY.fullmatch(key) and not _FLIP.fullmatch(key):
            break
        parts.append(frag)
    return ",".join(parts)


def host_path(path):
    """Whether path is an absolute or ~ one (POSIX or Windows), not one
    under the game root."""
    return (
        os.path.isabs(path)
        or path.startswith(("~", "\\"))
        or bool(re.match(r"[A-Za-z]:[\\/]", path))
    )


def scenario_errors(env, root=None):
    """Errors in the pad_script of a scenario's env (RECOMP_DEBUG or
    RECOMP_PAD_SCRIPT). An @file script relative to root is read and
    checked when it is there (a missing one is golden's seeds_missing to
    name); an absolute or ~ one is refused; a seed: one is the HDD seed's."""
    errs = []
    for v in (script_of(env.get("RECOMP_DEBUG")), env.get("RECOMP_PAD_SCRIPT")):
        if v is None:
            continue
        if v.startswith("@"):
            path = v[1:].split(",", 1)[0]
            if host_path(path):
                # Not shipped to a bench host and not this game's: the
                # runtime there only warns it cannot open it and runs with
                # no route, and the path itself would sit in golden.json.
                errs.append(
                    "pad script @%s: give a path under the game root, not an"
                    " absolute or ~ one" % path
                )
                continue
            if root is None or not path or path.startswith("seed:"):
                continue
            try:
                with open(os.path.join(root, path), encoding="utf-8") as f:
                    v = f.read()
            except OSError:
                continue
            try:
                parse(v)
            except PadScriptError as e:
                errs.append("%s: %s" % (path, e))
            continue
        try:
            parse(v)
        except PadScriptError as e:
            errs.append(str(e))
    return errs


# ---- recordings: the runtime's reader (pad_script.c, pad_header.c,
# pad_session.c) mirrored, refusals in its words ----

PAD_FILE_MAX = 4 << 20
PAD_ANCHOR_MAX = 256
PAD_ANCHOR_TEXT = 64
PAD_ACTION_MAX = 32
PAD_RETRY_MAX_FLIPS = 300
PADREC_CHAIN_MAX = 8
PADREC_REQUIRES_MAX = 8
HDR_LINE_MAX = 1024
HDR_KEYS_MAX = 64
HDR_VALUE_MAX = 512
HDR_KEY_MAX = 32
HDR_FORMAT = 1
_MARKER = b"# xbr-export:"
_KEYLINE = b"# xbr-pad:"
_ANCHOR_STOP = ":,# \t\r\n"


class PadFileError(ValueError):
    """A recording the runtime refuses; str() is its reason."""


class Script:
    """What the runtime's parse of one file keeps: steps counted (anchors
    are no steps), the clock (0 ms, 1 flip, 2 poll), the anchors, the
    distinct !action names in order, the warnings it prints, and the
    entry it stopped at (it plays the steps before)."""

    def __init__(self):
        self.steps = 0
        self.clock = 0
        self.anchors = 0
        self.actions = []
        self.warnings = []
        self.stopped = None


def _cspn(s, i, stop):
    j = i
    while j < len(s) and s[j] not in stop:
        j += 1
    return j - i


def _ctext(data):
    """bytes as the C reader sees them: up to the first NUL, one char a
    byte (latin-1), so lengths count bytes."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return data.split(b"\0", 1)[0].decode("latin-1")


def _button_ok(name, retry=False):
    """button_bits: a button, a stick direction, lx=<v>, or <ana>=<depth>.
    A retry presses buttons only."""
    low = name.lower()
    if len(name) >= 4 and name[2] == "=" and low[:2] in AXES:
        num = name[3:]
        if len(num) < 8 and re.fullmatch(r"[ \t\n\v\f\r]*[+-]?[0-9]+", num):
            return not retry and -32768 <= int(num) <= 32767
        return False
    if low in STICKS:
        return not retry
    if low in BUTTONS:
        return True
    m = re.fullmatch(r"(a|b|x|y|black|white|lt|rt)=([0-9]{1,3})", low)
    return bool(m) and 1 <= int(m.group(2)) <= 255


def read(text, max_steps=PAD_STEPS_MAX + 1):
    """The runtime's parse of a recording (pad_script_parse_anchored):
    lenient, as it is; Script says what it kept. A step past max_steps
    is dropped with the rest."""
    s = _ctext(text)
    out = Script()
    n = len(s)
    i = 3 if s.startswith("\xef\xbb\xbf") else 0

    def warn(msg):
        out.warnings.append(msg)

    while i < n:
        while i < n and s[i] in ", \r\n\t":
            i += 1
        if i < n and s[i] == "#":
            while i < n and s[i] != "\n":
                i += 1
            continue
        if i >= n:
            break
        if out.steps >= max_steps:
            warn("script longer than %d steps; the rest is dropped" % max_steps)
            break
        by = 0
        if s[i] in "fF":
            by, i = 1, i + 1
        elif s[i] in "gG":
            by, i = 2, i + 1
        if by:
            if not out.clock:
                out.clock = by
            elif out.clock != by:
                warn(
                    '%s step in a script on the %s clock; skipped: at "%s"'
                    % (
                        "g<poll>" if by == 2 else "f<flip>",
                        "poll" if out.clock == 2 else "flip",
                        s[i - 1 : i + 19],
                    )
                )
                i += _cspn(s, i, ", \t\r\n")
                continue
        m = re.match(r"[0-9]+", s[i:])
        if not m or s[i + m.end() : i + m.end() + 1] != ":":
            out.stopped = 'script entry without <ms>, f<flip> or g<poll>: at "%s"' % s[i : i + 20]
            break
        b = i + m.end() + 1
        pad = 0
        if s[b : b + 1] in ("p", "P") and s[b + 1 : b + 2] in "1234" and s[b + 2 : b + 3] == "-":
            pad = int(s[b + 1])
            b += 3
        if s[b : b + 4].lower() == "@end" and (b + 4 >= n or s[b + 4] in ", \t\r\n#"):
            if not by or pad:
                out.stopped = (
                    '@end needs f<flip> or g<poll> and no pad prefix: at "%s"' % (s[i : i + 20])
                )
                break
            out.steps += 1
            i = b + 4
            continue
        if s[b : b + 1] == "!":
            k = _cspn(s, b + 1, ", \t\r\n#")
            name = s[b + 1 : b + 1 + k]
            i = b + 1 + k
            if not by or pad or not _ACTION.fullmatch(name):
                warn(
                    "an action step needs f<flip> or g<poll>, no pad prefix and a name of [a-z0-9_.]; skipped"
                )
                continue
            if name not in out.actions:
                if len(out.actions) == PAD_ACTION_MAX:
                    warn("more than %d action names; !%s skipped" % (PAD_ACTION_MAX, name))
                    continue
                out.actions.append(name)
            out.steps += 1
            continue
        if s[b : b + 1] == "@":
            if pad:
                out.stopped = "anchor with a pad prefix (put it on the retry)"
                break
            b = _anchor(s, b, by, out)
            if b is None:
                break
            i = b
            continue
        while True:
            k = _cspn(s, b, "+:,\r\n #")
            if not _button_ok(s[b : b + k]):
                warn('unknown button "%s"' % s[b : b + k])
            b += k
            if s[b : b + 1] != "+":
                break
            b += 1
        if s[b : b + 1] == ":":
            m = re.match(r"[0-9]+", s[b + 1 :])
            if not m:
                out.stopped = 'script hold without a number: at "%s"' % s[b : b + 20]
                break
            b += 1 + m.end()
            if s[b : b + 1] in ("f", "F"):
                if not by:
                    warn("hold in flips on a step timed in ms; read as ms")
                b += 1
        out.steps += 1
        i = b
    return out


def _anchor(s, b, by, out):
    """parse_anchor: @open:<text>[:[pN-]btn+btn/<period>]. The index
    after it, or None (out.stopped says why)."""
    if s[b : b + 6].lower() != "@open:":
        out.stopped = 'unknown anchor "%s" (only @open:<text>)' % s[b : b + 20]
        return None
    b += 6
    k = _cspn(s, b, _ANCHOR_STOP)
    if not k or k >= PAD_ANCHOR_TEXT:
        out.stopped = "anchor without a text, or one past %d characters" % (PAD_ANCHOR_TEXT - 1)
        return None
    if not by:
        out.stopped = 'anchor without f<flip> or g<poll>: at "%s"' % s[b : b + 20]
        return None
    text = s[b : b + k]
    b += k
    if s[b : b + 1] == ":":
        r = b + 1
        if s[r : r + 1] in ("p", "P") and s[r + 1 : r + 2] in "1234" and s[r + 2 : r + 3] == "-":
            r += 3
        while True:
            k = _cspn(s, r, "+/" + _ANCHOR_STOP)
            if not _button_ok(s[r : r + k], retry=True):
                out.stopped = 'anchor retry button "%s" unknown or not a button' % s[r : r + k]
                return None
            r += k
            if s[r : r + 1] != "+":
                break
            r += 1
        m = re.match(r"[0-9]+", s[r + 1 :]) if s[r : r + 1] == "/" else None
        if not m:
            out.stopped = "anchor retry without /<period>"
            return None
        if not 2 <= int(m.group()) <= PAD_RETRY_MAX_FLIPS:
            out.stopped = "anchor retry period not 2..%d flips" % PAD_RETRY_MAX_FLIPS
            return None
        b = r + 1 + m.end()
    if out.anchors >= PAD_ANCHOR_MAX:
        out.warnings.append("more than %d anchors; @open:%s dropped" % (PAD_ANCHOR_MAX, text))
    else:
        out.anchors += 1
    return b


def anchor_lines(text):
    """pad_script_anchor_lines: every @open: before a line's comment."""
    n = 0
    for line in _ctext(text).split("\n"):
        line = line.split("#", 1)[0]
        n += line.count("@open:")
    return n


def action_names(text):
    """pad_script_action_names: the distinct :!<name> of text, in order,
    what the runtime asks the player to confirm."""
    out = []
    for line in _ctext(text).split("\n"):
        line = line.split("#", 1)[0]
        for m in re.finditer(r":!([^, \t\r\n#]*)", line):
            name = m.group(1)
            if _ACTION.fullmatch(name) and name not in out:
                out.append(name)
    return out


class Header:
    """A recording's header: present (the marker was seen) and its keys,
    each (value, text) where text is a quoted string."""

    def __init__(self):
        self.present = False
        self.keys = {}

    def get(self, key):
        v = self.keys.get(key)
        return v[0] if v else None

    def get_int(self, key, dflt=0):
        v = self.get(key)
        return int(v) if v and re.fullmatch(r"[ \t\n\v\f\r]*[+-]?[0-9]+", v) else dflt

    def origin(self):
        return "session" if self.present and self.get("origin") == "session" else "boot"

    def requires(self):
        """The requires keys, the first PADREC_REQUIRES_MAX; PadFileError
        when it is no list (padrec_requires)."""
        v = self.keys.get("requires")
        if v is None:
            return []
        out = None if v[1] else list_parse(v[0])
        if out is None:
            raise PadFileError("requires (not a list of keys)")
        return [k[:127] for k in out[:PADREC_REQUIRES_MAX]]


def list_parse(v):
    """pad_header_list_parse: a TOML array of strings, no escapes; the
    strings, or None."""
    out = []
    i, n = 0, len(v)
    while i < n and v[i] in " \t":
        i += 1
    if v[i : i + 1] != "[":
        return None
    i += 1
    while True:
        while i < n and v[i] in " \t":
            i += 1
        if v[i : i + 1] == "]":
            break
        if v[i : i + 1] not in ('"', "'"):
            return None
        q = v[i]
        j = v.find(q, i + 1)
        if j < 0 or (q == '"' and "\\" in v[i + 1 : j]):
            return None
        out.append(v[i + 1 : j])
        i = j + 1
        while i < n and v[i] in " \t":
            i += 1
        if v[i : i + 1] == ",":
            i += 1
            continue
        if v[i : i + 1] != "]":
            return None
        break
    return out if not v[i + 1 :].strip(" \t") else None


_HDR_SYNTAX = "the header cannot be read"


def _key_ok(k):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]+", k)) and len(k) < HDR_KEY_MAX


def _read_key(h, p):
    """read_key over bytes p, the text after "# xbr-pad:"."""
    p = p.lstrip(b" \t")
    m = re.match(rb"[^ \t=]*", p)
    key = m.group().decode("latin-1")
    if len(key) + 1 >= HDR_KEY_MAX:
        raise PadFileError(_HDR_SYNTAX)
    p = p[m.end() :].lstrip(b" \t")
    if not _key_ok(key) or not p.startswith(b"="):
        raise PadFileError(_HDR_SYNTAX)
    p = p[1:].lstrip(b" \t").rstrip(b" \t")
    if len(p) > HDR_VALUE_MAX:
        raise PadFileError("a header value is too long")
    val = bytearray()
    text = False
    if p[:1] in (b'"', b"'"):
        q = p[0]
        text = True
        v = 1
        while v < len(p) and p[v] != q:
            c = p[v]
            if q == 0x27 or c != 0x5C:
                if c >= 0x20 and c != 0x7F:
                    val.append(c)
                v += 1
                continue
            v += 1
            if v >= len(p):
                raise PadFileError(_HDR_SYNTAX)
            c = p[v]
            if c in b'"\\':
                val.append(c)
            elif c in b"btnfr":
                pass
            elif c in b"uU":
                k = 4 if c == 0x75 else 8
                hexs = p[v + 1 : v + 1 + k]
                if len(p) - v <= k or not re.fullmatch(rb"[0-9a-fA-F]+", hexs):
                    raise PadFileError(_HDR_SYNTAX)
                cp = int(hexs, 16)
                if cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
                    raise PadFileError(_HDR_SYNTAX)
                if cp >= 0x20 and cp != 0x7F:
                    val += chr(cp).encode("utf-8")
                v += k
            else:
                raise PadFileError(_HDR_SYNTAX)
            v += 1
        if v >= len(p):
            raise PadFileError(_HDR_SYNTAX)
        rest = p[v + 1 :].lstrip(b" \t")
        if rest and not rest.startswith(b"#"):
            raise PadFileError(_HDR_SYNTAX)
    elif p[:1] == b"[":
        q = 0
        v = 0
        while v < len(p):
            c = p[v]
            if q:
                if c == q:
                    q = 0
            elif c in b"\"'":
                q = c
            elif c in b"]#":
                break
            if c >= 0x20 and c != 0x7F:
                val.append(c)
            v += 1
        if v >= len(p) or p[v] != 0x5D:
            raise PadFileError(_HDR_SYNTAX)
        val.append(0x5D)
        if list_parse(val.decode("utf-8", "replace")) is None:
            raise PadFileError(_HDR_SYNTAX)
        rest = p[v + 1 :].lstrip(b" \t")
        if rest and not rest.startswith(b"#"):
            raise PadFileError(_HDR_SYNTAX)
    else:
        m = re.match(rb"[^ \t#]*", p)
        val += bytes(c for c in m.group() if c >= 0x20 and c != 0x7F)
        if not val:
            raise PadFileError(_HDR_SYNTAX)
        rest = p[m.end() :].lstrip(b" \t")
        if rest and not rest.startswith(b"#"):
            raise PadFileError(_HDR_SYNTAX)
    if key not in h.keys and len(h.keys) >= HDR_KEYS_MAX:
        raise PadFileError("the header has too many keys")
    h.keys[key] = (val.decode("utf-8", "replace"), text)


def read_header(data):
    """pad_header_read: the leading comment block's marker and keys.
    PadFileError with the runtime's words."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    data = data.split(b"\0", 1)[0]
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    h = Header()
    for line in data.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line:
            continue
        if line[:1] != b"#":
            break
        if line.startswith((_MARKER, _KEYLINE)) and len(line) > HDR_LINE_MAX:
            raise PadFileError("a header line is too long")
        if not h.present and line.startswith(_MARKER):
            m = re.match(rb" *([^ ]{0,15})[^ ]* *([0-9]*)", line[len(_MARKER) :])
            kind, digits = m.group(1), m.group(2)
            fmt = int(digits[:6]) if digits else 0
            if kind != b"pad":
                raise PadFileError("not a pad recording (another export kind)")
            if fmt > HDR_FORMAT:
                raise PadFileError("made by a newer build (pad format above 1)")
            if fmt < 1:
                raise PadFileError(_HDR_SYNTAX)
            h.present = True
        elif h.present and line.startswith(_KEYLINE):
            if len(h.keys) >= HDR_KEYS_MAX:
                raise PadFileError("the header has too many keys")
            _read_key(h, line[len(_KEYLINE) :])
    return h


def _hex_prefix(v):
    m = re.match(r"[ \t\n\v\f\r]*(?:0[xX])?([0-9a-fA-F]*)", v)
    return int(m.group(1), 16) if m and m.group(1) else 0


def title_check(h, title_id, title=None):
    """pad_header_title_check: None, or why a recording of another game is
    refused."""
    tid = h.get("title_id") if h.present else None
    if not title_id or not tid or _hex_prefix(tid) == title_id:
        return None
    of = h.get("title") or h.get("game") or "another game"
    if title:
        return "a recording of %s (%s), not of %s (%08x)" % (of, tid, title, title_id)
    return "a recording of %s (%s), not of this game (%08x)" % (of, tid, title_id)


class FileInfo:
    def __init__(self, header, script, anchors, actions):
        self.header = header
        self.script = script
        self.anchors = anchors
        self.actions = actions

    @property
    def steps(self):
        return self.script.steps


def file_check(data, title_id=0, title=None):
    """pad_file_check, what an import and the Info view check: FileInfo,
    or PadFileError with the runtime's reason."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if len(data) > PAD_FILE_MAX:
        raise PadFileError("over %d MB" % (PAD_FILE_MAX >> 20))
    if b"\0" in data:
        raise PadFileError("not a text file")
    h = read_header(data)
    why = title_check(h, title_id, title)
    if why:
        raise PadFileError(why)
    anchors = anchor_lines(data)
    if anchors > PAD_ANCHOR_MAX:
        raise PadFileError("%d anchors, over %d" % (anchors, PAD_ANCHOR_MAX))
    script = read(data, PAD_STEPS_MAX + 1)
    if script.steps > PAD_STEPS_MAX:
        raise PadFileError("more than %d steps" % PAD_STEPS_MAX)
    if script.steps < 1:
        raise PadFileError("no steps")
    return FileInfo(h, script, anchors, action_names(data))


class Segment:
    def __init__(self, name, header, script, requires, actions):
        self.name = name
        self.header = header
        self.script = script
        self.requires = requires
        self.actions = actions


def chain_check(files, title_id=0, title=None, boot=True, req_on=None):
    """padrec_play_chain over [(name, bytes)] as RECOMP_PAD_SCRIPT=@a;@b
    plays it (boot: the first may be an origin = boot file): [Segment],
    or PadFileError with the runtime's reason. req_on(key) says whether a
    requires key will be on; None takes every key as on."""
    if not files:
        raise PadFileError("no recording")
    if len(files) > PADREC_CHAIN_MAX:
        raise PadFileError("a chain of %d files, over %d" % (len(files), PADREC_CHAIN_MAX))
    room = PAD_STEPS_MAX
    out = []
    for i, (name, data) in enumerate(files):
        if isinstance(data, str):
            data = data.encode("utf-8")
        if len(data) > PAD_FILE_MAX:
            raise PadFileError("%s is over 4 MB" % name)
        data = data.split(b"\0", 1)[0]
        try:
            h = read_header(data)
        except PadFileError as e:
            raise PadFileError("%s: %s" % (name, e)) from None
        if h.origin() != "session" and not (i == 0 and boot):
            raise PadFileError(
                "%s was recorded from boot (RECOMP_PAD_SCRIPT)" % name
                if i == 0
                else "%s was recorded from boot: only first in a chain" % name
            )
        why = title_check(h, title_id, title)
        if why:
            raise PadFileError(why)
        try:
            requires = h.requires()
        except PadFileError as e:
            raise PadFileError("%s needs %s on" % (name, e)) from None
        for k in requires:
            if req_on is not None and not req_on(k):
                raise PadFileError("%s needs %s on" % (name, k))
        anchors = anchor_lines(data)
        if anchors > PAD_ANCHOR_MAX:
            raise PadFileError("%s: %d anchors, over %d" % (name, anchors, PAD_ANCHOR_MAX))
        script = read(data, room + 1)
        if script.steps <= 0:
            raise PadFileError("%s: no steps" % name)
        if script.steps > room:
            raise PadFileError(
                "the chain is over %d steps" % PAD_STEPS_MAX
                if room < PAD_STEPS_MAX
                else "over %d steps" % PAD_STEPS_MAX
            )
        room -= script.steps
        out.append(Segment(name, h, script, requires, action_names(data)))
    return out
