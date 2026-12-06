"""The launcher listings, made from game.toml so no game keeps a copy:

  recomplauncher.json   at the top of each wizard release archive
                        (RecompLauncher, recomplauncher.com), from
                        [wizard.launcher]
  .decompbuddy.json     at the public repo's root (DecompBuddy), from
                        [public.decompbuddy]

Both tables are optional: every key has a default from the rest of the
manifest. The validators are stdlib and cover what these documents can
hold; each launcher ignores a file that breaks its rules, so a bad one is
refused here, at load, export and doctor.
"""

import json
import re

RL_FILE = "recomplauncher.json"
RL_SCHEMA_URL = "https://recomplauncher.com/schema/recomplauncher.json"
DB_FILE = ".decompbuddy.json"

# Whether `wizard build` puts the manifest in the archives: the wizard has
# the headless --prepare and --play it names (openspec launcher-manifests,
# phase 2), but the flip waits for the disc check and a release-candidate
# run under RecompLauncher's developer tools. While it is off, the file is
# printed and checked only: a launcher would otherwise run steps nobody
# has run under it yet.
WIZARD_HEADLESS = False
# The wizard assets that carry the file. Linux's wizard builds the
# steamos target (a Proton build), which --play cannot start yet (D4); its
# tar.gz, when it carries the file, takes it in the builder image, whose
# gzip -n -9 makes every byte of that asset (D4's tar bytes).
RL_ASSETS = ("macos", "windows")

# The order the launcher tries them in: the first that exists in the
# installed archive runs, and each archive holds one.
# RecompLauncher Beta 54 and earlier run no .app bundle, so the binary
# inside it follows the bundle.
PROGRAMS = (
    "{slug}-wizard.exe",
    "{slug}-wizard.app",
    "{slug}-wizard.app/Contents/MacOS/{slug}-wizard",
    "{slug}-wizard",
)
# The build stamp phase 2 writes last (and removes first), so a build cut
# short never reads as done.
DONE = "{data}/build.json"
SAVES = "{data}/saves"

TARGET_WORDS = {
    "windows": "Windows",
    "steamos": "the Steam Deck",
    "linux": "Linux",
    "macos": "macOS",
}
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")
CRC32 = re.compile(r"^[0-9a-fA-F]{8}$")
INPUT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
EXTENSION = re.compile(r"^[A-Za-z0-9]+$")
# DecompBuddy's hosts for the two links.
DISCORD = re.compile(r"^https://(discord\.gg/|discord\.com/invite/)[A-Za-z0-9-]+/?$")
YOUTUBE = re.compile(
    r"^https://(www\.|m\.)?(youtube\.com/(watch\?v=|embed/|shorts/|@|channel/|playlist\?list=)"
    r"|youtu\.be/)\S+$"
)
MD_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
MD_HEADING = re.compile(r"(?m)^\s*#{1,6}\s")
DB_LIMITS = {"title": 80, "description": 600, "install_notes": 1500}


def owner_repo(url):
    """owner/name of an https or ssh repo URL, its case kept (RecompLauncher
    matches it against the listing); "" when it names none."""
    u = url.strip().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    m = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?[^/]+/(.+)$", u) or re.match(
        r"^(?:[^@/:]+@)?[^/:]+:(?!//)(.+)$", u
    )
    if not m:
        return ""
    parts = [p for p in m.group(1).split("/") if p]
    return "/".join(parts[-2:]) if len(parts) >= 2 else ""


def _targets(m):
    ts = m.get("wizard", {}).get("targets") or m.get("package", {}).get("targets", [])
    words = []
    for t in ts:
        w = TARGET_WORDS.get(t, t)
        if w not in words:
            words.append(w)
    if len(words) > 1:
        return ", ".join(words[:-1]) + " and " + words[-1]
    return words[0] if words else ""


# ── recomplauncher.json ──────────────────────────────────────────────────


def rl_wanted(m):
    """Whether the game has a wizard release to carry the file: a public
    [wizard] (a private one is built from --source only)."""
    w = m.get("wizard")
    return bool(w) and not w.get("private") and bool(w.get("repo"))


def _launcher(m):
    return m["wizard"].get("launcher") or {"label": "", "help": "", "dumps": []}


def rl_document(m):
    """The recomplauncher.json [wizard.launcher] and the rest of the
    manifest say: one input (the player's XISO or extracted folder), the
    wizard as the one program that builds (prepare) and then plays
    (start)."""
    name, slug = m["game"]["name"], m["game"]["slug"]
    lw = _launcher(m)
    progs = [p.format(slug=slug) for p in PROGRAMS]
    game = {
        "id": "game",
        "label": lw["label"]
        or "Your %s disc: an Xbox disc image (.iso) or its extracted folder" % name,
    }
    if lw["help"]:
        game["help"] = lw["help"]
    # Every Xbox disc has default.xbe: this tells an Xbox disc from another
    # file, and the setup step refuses another game by its certificate
    # title ID (wrong-input). The schema's `ids` reads Xbox 360 xex IDs
    # only, so the [xbe] title_id is not offered there.
    game["formats"] = [{"type": "file", "extensions": ["iso", "xiso"]}, {"type": "folder"}]
    game["check"] = {"xdvdfs": "default.xbe", "file": "default.xbe"}
    if lw["dumps"]:
        game["dumps"] = [
            {k: d[k] for k in ("name", "size", "crc32") if k in d and d[k] != ""}
            for d in lw["dumps"]
        ]
    doc = {"$schema": RL_SCHEMA_URL, "format": 1, "name": name}
    repo = owner_repo(m["wizard"]["repo"])
    if repo:
        doc["repo"] = repo
    doc["inputs"] = [game]
    doc["prepare"] = {
        "program": progs,
        # The copy as one argument (--game=...), so keeps_copy can be set
        # later without changing the args: the schema refuses it with a bare
        # {input:game}.
        "args": ["--prepare", "--game={input:game}", "--data", "{data}"],
        "label": "Build %s from your disc" % name,
        "done": [DONE],
    }
    doc["start"] = {
        "program": progs,
        "args": ["--play", "--data", "{data}", "--no-update-check"],
    }
    doc["saves"] = [SAVES]
    return doc


def rl_text(m):
    return json.dumps(rl_document(m), indent=2, ensure_ascii=False) + "\n"


def _strs(v, min_items=0):
    return isinstance(v, list) and len(v) >= min_items and all(isinstance(x, str) for x in v)


def _program(errors, where, v):
    if not isinstance(v, dict):
        errors.append("%s: an object" % where)
        return
    for k in v:
        if k not in ("program", "args", "label", "done", "env", "keeps_copy", "options"):
            errors.append("%s.%s: unknown key" % (where, k))
    if not _strs(v.get("program"), 1) or not all(v["program"]):
        errors.append("%s.program: a non-empty list of paths" % where)
    for k in ("args", "done"):
        if k in v and not _strs(v[k]):
            errors.append("%s.%s: a list of strings" % (where, k))
    if "label" in v and not isinstance(v["label"], str):
        errors.append("%s.label: a string" % where)
    if "keeps_copy" in v:
        if not isinstance(v["keeps_copy"], bool):
            errors.append("%s.keeps_copy: true or false" % where)
        elif v["keeps_copy"] and any(a == "{input:game}" for a in v.get("args", [])):
            errors.append("%s.args: with keeps_copy the copy is one argument (--game=...)" % where)
    if "env" in v:
        env = v["env"]
        if not (
            isinstance(env, dict)
            and all(
                re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k) and isinstance(x, str)
                for k, x in env.items()
            )
        ):
            errors.append("%s.env: names to strings" % where)


def _dumps(errors, where, v):
    if not isinstance(v, list):
        errors.append("%s: a list" % where)
        return
    for i, d in enumerate(v):
        w = "%s[%d]" % (where, i)
        if not isinstance(d, dict):
            errors.append("%s: an object" % w)
            continue
        for k in d:
            if k not in ("name", "size", "crc32"):
                errors.append("%s.%s: unknown key" % (w, k))
        if not (isinstance(d.get("name"), str) and d["name"]):
            errors.append("%s.name: required, a non-empty string" % w)
        if "size" in d and not (
            isinstance(d["size"], int) and not isinstance(d["size"], bool) and d["size"] >= 0
        ):
            errors.append("%s.size: a whole number of bytes" % w)
        if not (isinstance(d.get("crc32"), str) and CRC32.match(d["crc32"])):
            errors.append("%s.crc32: required, 8 hex digits (from Redump)" % w)


def _input(errors, where, v):
    if not isinstance(v, dict):
        errors.append("%s: an object" % where)
        return
    known = ("id", "label", "help", "role", "optional", "formats", "check", "dumps")
    for k in v:
        if k not in known:
            errors.append("%s.%s: unknown key" % (where, k))
    if not (isinstance(v.get("id"), str) and INPUT_ID.match(v["id"])):
        errors.append("%s.id: required, 1 to 64 of A-Z a-z 0-9 _ -" % where)
    if not (isinstance(v.get("label"), str) and v["label"]):
        errors.append("%s.label: required, a non-empty string" % where)
    if "help" in v and not isinstance(v["help"], str):
        errors.append("%s.help: a string" % where)
    if "role" in v and v["role"] not in (
        "game",
        "disc",
        "dlc",
        "update",
        "key",
        "runtime",
        "other",
    ):
        errors.append("%s.role: not a role the schema knows" % where)
    fmts = v.get("formats", [])
    if not isinstance(fmts, list):
        errors.append("%s.formats: a list" % where)
        fmts = []
    for i, f in enumerate(fmts):
        w = "%s.formats[%d]" % (where, i)
        if not isinstance(f, dict) or f.get("type") not in ("file", "folder"):
            errors.append("%s.type: file or folder" % w)
            continue
        ext = f.get("extensions", [])
        if not (_strs(ext) and all(EXTENSION.match(e) for e in ext) and len(set(ext)) == len(ext)):
            errors.append("%s.extensions: unique names without the dot" % w)
    if "check" in v:
        c = v["check"]
        if not isinstance(c, dict):
            errors.append("%s.check: an object" % where)
        else:
            for k, x in c.items():
                if k in ("file", "xdvdfs", "iso9660"):
                    if not (isinstance(x, str) and x):
                        errors.append("%s.check.%s: a file name" % (where, k))
                elif k == "ids":
                    if not (_strs(x) and all(re.fullmatch(r"[A-Za-z0-9._-]{3,16}", s) for s in x)):
                        errors.append("%s.check.ids: IDs of 3 to 16 characters" % where)
                elif k == "nup_build_id":
                    if not (isinstance(x, str) and re.fullmatch(r"[0-9A-Fa-f]{8,64}", x)):
                        errors.append("%s.check.nup_build_id: 8 to 64 hex digits" % where)
                else:
                    errors.append("%s.check.%s: unknown key" % (where, k))
    if "dumps" in v:
        _dumps(errors, where + ".dumps", v["dumps"])


def rl_validate(doc):
    """The problems with a recomplauncher.json document, by the parts of the
    schema (format 1) these files use; other top-level keys are named
    unknown, as the schema refuses them."""
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    errors = []
    known = (
        "$schema format name repo game start prepare config folders exit_codes settings"
        " groups saves games looks mods actions system inputs"
    ).split()
    for k in doc:
        if k not in known:
            errors.append("%s: unknown key" % k)
    if doc.get("format") != 1:
        errors.append("format: required, 1")
    if "$schema" in doc and doc["$schema"] != RL_SCHEMA_URL:
        errors.append("$schema: %s" % RL_SCHEMA_URL)
    for k in ("name",):
        if k in doc and not (isinstance(doc[k], str) and doc[k]):
            errors.append("%s: a non-empty string" % k)
    if "repo" in doc and not (
        isinstance(doc["repo"], str) and re.fullmatch(r"[^/\s]+/[^/\s]+", doc["repo"])
    ):
        errors.append("repo: owner/name")
    inputs = doc.get("inputs", [])
    if not isinstance(inputs, list) or len(inputs) > 32:
        errors.append("inputs: a list of at most 32")
        inputs = []
    ids = []
    for i, v in enumerate(inputs):
        _input(errors, "inputs[%d]" % i, v)
        if isinstance(v, dict):
            ids.append(v.get("id"))
    if len(ids) != len(set(ids)):
        errors.append("inputs: ids repeat")
    for k in ("prepare", "start"):
        if k in doc:
            _program(errors, k, doc[k])
            for a in doc[k].get("args", []) if isinstance(doc[k], dict) else []:
                for ref in re.findall(r"\{input:([^}]*)\}", a if isinstance(a, str) else ""):
                    if ref not in ids:
                        errors.append("%s.args: {input:%s} names no input" % (k, ref))
    if "start" in doc and isinstance(doc["start"], dict):
        extra = set(doc["start"]) - {"program", "args", "env"}
        for k in sorted(extra):
            errors.append("start.%s: unknown key" % k)
    if "saves" in doc and not _strs(doc["saves"]):
        errors.append("saves: a list of paths")
    return errors


def rl_check_text(text):
    try:
        doc = json.loads(text)
    except ValueError as e:
        return ["not JSON: %s" % e]
    return rl_validate(doc)


def rl_problems(m):
    """[wizard.launcher]'s load-time rules: what the file would say, checked."""
    if not m.get("wizard") or not m["wizard"].get("launcher"):
        return []
    errors = []
    lw = m["wizard"]["launcher"]
    _dumps(errors, "wizard.launcher.dumps", lw["dumps"])
    if errors or not rl_wanted(m):
        return errors
    return ["wizard.launcher: " + e for e in rl_validate(rl_document(m))]


# ── .decompbuddy.json ────────────────────────────────────────────────────


def db_wanted(m):
    """Whether the public tree carries a .decompbuddy.json: every game with
    [public]. The table only adds to the defaults."""
    return "public" in m


def _decompbuddy(m):
    return m["public"].get("decompbuddy") or {
        k: "" for k in ("title", "description", "art", "install_notes", "discord", "video")
    }


def default_description(m):
    t = _targets(m)
    return "A native port of %s (original Xbox)%s, made by static recompilation." % (
        m["game"]["name"],
        " for " + t if t else "",
    )


def default_install_notes(m):
    name = m["game"]["name"]
    if m.get("wizard") and not m["wizard"].get("private"):
        how = (
            "Download the %s build wizard for your system from the releases page and run it."
            " It builds the game on your computer from your own %s disc: an Xbox disc image"
            " (.iso) or its extracted folder." % (name, name)
        )
    else:
        how = (
            "The game is built on your computer from your own %s disc: an Xbox disc image"
            " (.iso) or its extracted folder. The README has the steps." % name
        )
    return how + " No game files are included or downloaded: you need your own copy."


def db_document(m):
    """The .decompbuddy.json [public.decompbuddy] and the rest of the
    manifest say; empty links and art are left out."""
    d = _decompbuddy(m)
    doc = {
        "title": d["title"] or m["game"]["name"],
        "description": d["description"] or default_description(m),
    }
    if d["art"]:
        doc["art"] = d["art"]
    doc["install_notes"] = d["install_notes"] or default_install_notes(m)
    for k in ("discord", "video"):
        if d[k]:
            doc[k] = d[k]
    return doc


def db_text(m):
    return json.dumps(db_document(m), indent=2, ensure_ascii=False) + "\n"


def _plain(errors, k, v):
    if "<" in v or ">" in v:
        errors.append("%s: plain text, no < or >" % k)
    if MD_LINK.search(v):
        errors.append("%s: plain text, no markdown links" % k)
    if MD_HEADING.search(v):
        errors.append("%s: plain text, no markdown headings" % k)


def db_validate(doc):
    """The problems with a .decompbuddy.json document: DecompBuddy drops a
    file that breaks any rule, so each is named here."""
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    errors = []
    known = ("title", "description", "art", "install_notes", "discord", "video")
    for k in doc:
        if k not in known:
            errors.append("%s: unknown key" % k)
    for k in known:
        if k in doc and not isinstance(doc[k], str):
            errors.append("%s: a string" % k)
    for k, limit in DB_LIMITS.items():
        v = doc.get(k)
        if isinstance(v, str):
            if not v.strip():
                errors.append("%s: empty (leave it out)" % k)
            # The site counts JavaScript string length: UTF-16 code units,
            # so a character outside the BMP counts twice.
            n = len(v.encode("utf-16-le")) // 2
            if n > limit:
                errors.append("%s: %d characters, %d at most" % (k, n, limit))
            _plain(errors, k, v)
    if isinstance(doc.get("title"), str) and "\n" in doc["title"]:
        errors.append("title: one line")
    art = doc.get("art")
    if isinstance(art, str):
        if (
            not art
            or art.startswith("/")
            or "\\" in art
            or ".." in art.split("/")
            or "://" in art
            or not art.lower().endswith(IMAGE_EXT)
        ):
            errors.append("art: an image's path in the repo (%s)" % ", ".join(IMAGE_EXT))
    if isinstance(doc.get("discord"), str) and not DISCORD.match(doc["discord"]):
        errors.append("discord: https://discord.gg/<code> or https://discord.com/invite/<code>")
    if isinstance(doc.get("video"), str) and not YOUTUBE.match(doc["video"]):
        errors.append("video: a YouTube link (https://www.youtube.com/... or https://youtu.be/...)")
    return errors


def db_check_text(text):
    try:
        doc = json.loads(text)
    except ValueError as e:
        return ["not JSON: %s" % e]
    return db_validate(doc)


def db_problems(m):
    """[public.decompbuddy]'s load-time rules."""
    if "public" not in m:
        return []
    return ["public.decompbuddy: " + e for e in db_validate(db_document(m))]
