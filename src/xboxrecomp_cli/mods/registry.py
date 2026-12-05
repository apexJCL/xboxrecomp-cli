"""The mods folder and its registry (drop-in mods D3).

Third-party packages live outside the game tree, so a clone with mods stays
clean: by default in $(git rev-parse --git-dir)/xbr/mods/, beside the
CLI's build records; --mods-dir or XBR_MODS_DIR name another (the wizard
passes mods/ in its settings folder, so deleting the build folder keeps
them). One folder per clone, whoever asks: the first call that names one
records it in <git-dir>/xbr/mods-dir.toml, every later call without a name
uses it, and a call naming another is refused unless it says
--mods-dir-move.

<mods-dir>/registry.toml holds, per id: in_build, origin (path, zip, git),
source (the path, or the URL), ref and commit for git, the content sha256,
the time added, and removed (the package is gone but an install may still
hold it). The CLI alone writes it, atomically.
"""

import datetime
import json
import os
import tomllib

from .. import buildstate
from ..host import CliError, Refusal

ENV = "XBR_MODS_DIR"
DIR_RECORD = "mods-dir.toml"
REGISTRY = "registry.toml"
SCHEMA = 1
ORIGINS = ("path", "zip", "git")


def state_dir(root):
    return buildstate.state_dir(root)


def default_dir(root):
    return os.path.join(state_dir(root), "mods")


def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        # JSON's string escapes are TOML's basic-string escapes for every
        # character json.dumps writes (with ensure_ascii).
        return json.dumps(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError("no TOML form for %r" % (v,))


def toml_key(k):
    return k if k and all(c.isalnum() or c in "_-" for c in k) else json.dumps(k)


def _write_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def recorded_dir(root):
    """The folder recorded for this clone, or None."""
    p = os.path.join(state_dir(root), DIR_RECORD)
    try:
        with open(p, "rb") as f:
            v = tomllib.load(f).get("path")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return v if isinstance(v, str) and v else None


def record_dir(root, path):
    _write_atomic(
        os.path.join(state_dir(root), DIR_RECORD),
        "# The mods folder of this clone (`mods` commands, package, build).\n"
        "path = %s\n" % _toml_value(path),
    )


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def resolve_dir(root, flag=None, move=False):
    """(the mods folder, how it was chosen) for the clone at root. A named
    folder (flag, else XBR_MODS_DIR) is recorded on first use; one other
    than the recorded folder is refused unless move."""
    named = flag or os.environ.get(ENV) or ""
    rec = recorded_dir(root)
    if named:
        named = os.path.abspath(os.path.expanduser(named))
        if rec and not _same(rec, named) and not move:
            raise Refusal(
                "this clone's mods folder is %s; %s names %s. Pass --mods-dir-move to use "
                "the new one from now on (the packages in the old one stay there)"
                % (rec, "--mods-dir" if flag else ENV, named),
                "mods_dir",
            )
        if not rec or not _same(rec, named):
            record_dir(root, named)
        return named, "--mods-dir" if flag else ENV
    if rec:
        return rec, "recorded"
    return default_dir(root), "default"


def now():
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Registry:
    """registry.toml of one mods folder: {id: row}."""

    def __init__(self, mods_dir):
        self.dir = mods_dir
        self.path = os.path.join(mods_dir, REGISTRY)
        self.rows = {}
        try:
            with open(self.path, "rb") as f:
                doc = tomllib.load(f)
        except FileNotFoundError:
            return
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise CliError("%s: %s" % (self.path, e)) from e
        if doc.get("schema", SCHEMA) > SCHEMA:
            raise CliError("%s: schema %s needs a newer CLI" % (self.path, doc.get("schema")))
        mods = doc.get("mods", {})
        if isinstance(mods, dict):
            self.rows = {k: dict(v) for k, v in mods.items() if isinstance(v, dict)}

    def folder(self, mid):
        return os.path.join(self.dir, mid)

    def get(self, mid):
        return self.rows.get(mid)

    def ids(self):
        return sorted(self.rows)

    def in_build(self):
        """Ids whose row says in_build and not removed."""
        return [
            k
            for k in self.ids()
            if self.rows[k].get("in_build", True) and not self.rows[k].get("removed")
        ]

    def put(self, mid, **row):
        self.rows[mid] = dict(row)

    def save(self):
        out = [
            "# The mods of this folder, written by the game's `mods` commands; "
            "do not edit (docs/mods.md).",
            "schema = %d" % SCHEMA,
        ]
        for k in self.ids():
            out += ["", "[mods.%s]" % toml_key(k)]
            for f, v in self.rows[k].items():
                if v is None:
                    continue
                out.append("%s = %s" % (toml_key(f), _toml_value(v)))
        _write_atomic(self.path, "\n".join(out) + "\n")
