"""The user-config writer behind `mods enable|disable` and `mods remove`
(drop-in mods D8): one line in [mods] of an install's config.toml, or of a
seed, with the type the game reads, every other byte kept.

What a switch writes is the key the mod's start reads:
- a third-party package: mods.<id>, a TOML boolean. From mod API 14 it is
  what runs the mod at all, and true also turns its enable setting on
  unless the config sets that itself (D11);
- a built-in: its manifest's [mod] enable setting, typed by its kind (a
  boolean, or the enum's on and off strings). An "aspect" setting follows
  display.aspect and has no switch;
- disable --unload, for any mod: mods.<id> = false, so it is not even
  inited dormant.
Neither needs a built exe.
"""

import json
import os
import re
import shutil
import tomllib

from .. import host
from ..host import CliError, Refusal
from . import manifest as mm

TABLE = "mods"
SEED_NAME = "config.seed.toml"
CONFIG_NAME = "config.toml"


# ── what a switch writes ─────────────────────────────────────────────────


def switch(pkg_doc, on, unload=False):
    """(key under [mods], value) that turns the package on or off."""
    mid = pkg_doc["mod"]["id"]
    if pkg_doc["origin"] == mm.THIRD or unload:
        if unload and on:
            raise CliError("--unload goes with disable")
        return mid, bool(on)
    e = pkg_doc["mod"].get("enable")
    if not e:
        # A built-in with no enable setting always runs when inited: the
        # one switch it has is whether it starts.
        return mid, bool(on)
    if e["kind"] == "aspect":
        raise Refusal(
            "%s follows the display's aspect (display.aspect): it is on at a wide aspect and "
            "off at 4:3, with no switch of its own. `mods disable %s --unload` leaves it out "
            "at start" % (mid, mid),
            "aspect",
        )
    key = e["key"]
    if key.startswith(TABLE + "."):
        key = key[len(TABLE) + 1 :]
    if e["kind"] == "bool":
        return key, bool(on)
    return key, e["on"] if on else e["off"]


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(v)


def toml_key(k):
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)


# ── the line edit ────────────────────────────────────────────────────────

_HEADER_RE = re.compile(r"^\s*\[\[?\s*([^\]]*?)\s*\]\]?\s*(#.*)?$")
_KEY_RE = re.compile(
    r"""^\s*((?:"(?:\\.|[^"\\])*"|'[^']*'|[A-Za-z0-9_-]+)(?:\s*\.\s*(?:"(?:\\.|[^"\\])*"|'[^']*'|[A-Za-z0-9_-]+))*)\s*="""
)


def _key_parts(text):
    """A TOML key as its dotted parts."""
    parts, i = [], 0
    for m in re.finditer(r"""\s*("(?:\\.|[^"\\])*"|'[^']*'|[A-Za-z0-9_-]+)\s*(\.|$)""", text):
        tok = m.group(1)
        if tok.startswith('"'):
            parts.append(json.loads(tok))
        elif tok.startswith("'"):
            parts.append(tok[1:-1])
        else:
            parts.append(tok)
        i = m.end()
    return parts if i == len(text) else None


def _line_key(line):
    m = _KEY_RE.match(line)
    return _key_parts(m.group(1).strip()) if m else None


def _table_of(line):
    m = _HEADER_RE.match(line)
    if not m:
        return None
    return _key_parts(m.group(1)) or [m.group(1)]


def edit(text, key, value, drop_prefix=None):
    """text with [mods] key set to value (None: the key removed), every
    other byte kept. The key is found however the file spells it (in
    [mods], as a top-level mods.<key>, or in a [mods.<id>] table) and
    edited where it is; a new key goes at the end of [mods], which is
    added when absent. drop_prefix: also remove every [mods] key that is
    it or starts with it plus a dot (--purge-config)."""
    lines = text.splitlines(keepends=True)
    nl = "\r\n" if "\r\n" in text else "\n"
    cur = []  # the table the line is in
    mods_at, mods_end = None, None
    targets, drops = [], []
    for i, line in enumerate(lines):
        t = _table_of(line.rstrip("\r\n"))
        if t is not None:
            if cur == [TABLE] and mods_end is None:
                mods_end = i
            cur = t
            if t == [TABLE]:
                mods_at, mods_end = i, None
            continue
        k = _line_key(line)
        if not k:
            continue
        full = cur + k
        if len(full) < 2 or full[0] != TABLE:
            continue
        rest = ".".join(full[1:])
        if rest == key:
            targets.append(i)
        elif drop_prefix is not None and (
            rest == drop_prefix or rest.startswith(drop_prefix + ".")
        ):
            drops.append(i)
    if mods_at is not None and mods_end is None:
        mods_end = len(lines)
    out = list(lines)
    if value is None:
        drops, targets = sorted(drops + targets), []
    elif targets:
        i = targets[0]
        drops = sorted(drops + targets[1:])
        # The line's own key spelling and any comment after the value stay.
        m = _KEY_RE.match(out[i])
        body = out[i][m.end() :].rstrip("\r\n")
        cm = re.search(r"""\s+#[^"']*$""", body)
        end = out[i][len(out[i].rstrip("\r\n")) :]
        out[i] = out[i][: m.end()] + " " + toml_value(value) + (cm.group(0) if cm else "") + end
    for i in reversed(drops):
        del out[i]
        if mods_end is not None and i < mods_end:
            mods_end -= 1
    if value is None or targets:
        return "".join(out)
    new_line = "%s = %s" % (toml_key(key), toml_value(value))
    if mods_at is None:
        body = "".join(out)
        if body and not body.endswith("\n"):
            body += nl
        if body.strip():
            body += nl
        return body + "[%s]%s%s%s" % (TABLE, nl, new_line, nl)
    # After the table's last non-blank line.
    at = mods_end
    while at - 1 > mods_at and not out[at - 1].strip():
        at -= 1
    if not out[at - 1].endswith("\n"):
        out[at - 1] += nl
    out.insert(at, new_line + nl)
    return "".join(out)


def get(doc, key):
    """[mods] key of a parsed config, flat ("a.b" as one key) or nested."""
    d = doc.get(TABLE)
    if not isinstance(d, dict):
        return None
    if key in d:
        return d[key]
    for part in key.split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def read_value(text, key):
    """The [mods] value of key in a config text, or None."""
    try:
        return get(tomllib.loads(text), key)
    except tomllib.TOMLDecodeError:
        return None


def write(path, key, value, seed=None, drop_prefix=None):
    """Set [mods] key = value in the config at path (None removes it),
    atomically with a .bak of what was there. A missing config starts from
    seed when given (the install's seed, as its launcher would copy it).
    Returns (path, whether it changed)."""
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        had = True
    else:
        text, had = "", False
        if seed and os.path.isfile(seed):
            with open(seed, encoding="utf-8", newline="") as f:
                text = f.read()
    new = edit(text, key, value, drop_prefix)
    try:
        doc = tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise CliError(
            "%s: the edit would leave it unreadable (%s); change [mods] %s by hand" % (path, e, key)
        ) from e
    got = get(doc, key)
    if got != value or (value is not None and type(got) is not type(value)):
        raise CliError("%s: could not set [mods] %s; change it by hand" % (path, key))
    if had and new == text:
        return path, False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if had:
        shutil.copyfile(path, path + ".bak")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    os.replace(tmp, path)
    return path, True


# ── where an install keeps its config ────────────────────────────────────


def _expand(p):
    return os.path.expanduser(os.path.expandvars(p))


def data_dir(target, m, environ=None):
    """The data folder of target's install on this computer ([data] and
    the target, as the launcher finds it); the native linux bundle's is
    its own install root (patch.linux_root)."""
    from ..package import patch

    env = os.environ if environ is None else environ
    d = m["data"]
    if target == "windows":
        p = d["windows"]
        if "%LOCALAPPDATA%" in p and env.get("LOCALAPPDATA"):
            p = p.replace("%LOCALAPPDATA%", env["LOCALAPPDATA"])
        return _expand(p)
    if target == "macos":
        return _expand(d["macos"])
    if target == "steamos":
        return patch.steamos_root(m)
    if target == "linux":
        return patch.linux_root(m)
    raise CliError("no install target %r (windows, macos, steamos, linux)" % target)


def config_path(target, m):
    return os.path.join(data_dir(target, m), "config", CONFIG_NAME)


def install_seed(target, m, app):
    """The seed the install of target on this computer ships, or None: the
    launcher copies it to config.toml at first start."""
    from ..package import patch

    root = None
    try:
        base = patch.host_base(target, app, m)
    except Exception:  # noqa: BLE001 (no install found is not an error here)
        base = None
    if base is not None and base.path:
        root = base.path
        if target == "macos":
            root = os.path.join(root, "Contents", "Resources")
    if root is None:
        return None
    p = os.path.join(root, SEED_NAME)
    return p if os.path.isfile(p) else None


def installed(target, m, app):
    """Whether this computer has an install of target (its data folder or
    its program)."""
    from ..package import patch

    try:
        if patch.host_base(target, app, m) is not None:
            return True
    except Exception:  # noqa: BLE001
        pass
    return os.path.isdir(data_dir(target, m))


def host_targets():
    """The install targets this host can hold."""
    return {
        "macos": ("macos",),
        "windows": ("windows",),
        "linux": ("steamos", "linux"),
    }.get(host.host_os(), ())
