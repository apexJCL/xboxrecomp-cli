"""new: a starter game in an empty directory, so that porting a third game
starts with one command instead of copying files out of another game.

  xbr new DIR [--slug S] [--name N] [--xbe DUMP] [--offline] ...

It writes the manifest with every pin filled in, the bootstrap and its two
wrappers, the tools pyproject.toml, .gitignore, .gitattributes, README.md,
CHANGELOG.md, the release workflow, packaging/config.default.toml with the
toolkit's option defaults, and the toolkit's templates/new-game/ with the
game's constants patched in; then, when the network, git and uv allow, it
clones the toolkit at the pin and writes config/setup-pins.json and uv.lock.
Whatever cannot be done is named as the command that finishes it. It never
overwrites a file and never copies, moves or links a dump: --xbe reads a
header (from a disc image, a dump folder or the XBE), and the dump goes into
game_files/ through `import` or by the developer's own hand.

This module runs before a game is loaded (main.py dispatches `new` first);
once game.toml is written it loads the scaffold as the current game and
uses the same code setup and pins refresh use.
"""

import argparse
import datetime
import json
import os
import re
import stat
import subprocess
import sys
from importlib import metadata

from . import (
    adx,
    cli_dir,
    config_defaults,
    dump,
    gitpin,
    host,
    manifest,
    pins,
    toolkit,
    wrapper,
    xbe,
)
from .host import CliError

# The toolkit every game the CLI builds pins: the fork's integration branch.
TOOLKIT_URL = "https://github.com/apexJCL/xboxrecomp.git"
TOOLKIT_BRANCH = "blinx2/portability"
# The llvm-mingw release the games pin today; `pins refresh` fetches its
# hashes, and a game moves it in game.toml.
LLVM_MINGW = "20260922"
ZERO = "0" * 40
TEMPLATE_DIR = os.path.join("templates", "new-game")

# ── the files ────────────────────────────────────────────────────────────
#
# @KEY@ placeholders, as the packaging templates use. Every path a template
# names comes from the manifest written first, so the files agree with it.

GAME_TOML = """\
# game.toml: what xboxrecomp-cli needs to know about @NAME@. The CLI reads
# it on every command; every key and its default is in the CLI's
# docs/manifest.md. Written by `xbr new`; the CLI never writes it again.
schema = 1

[game]
name = "@NAME@"
slug = "@SLUG@"
@ENV_HEADER_LINE@
[xbe]
path = "game_files/default.xbe"
# The certificate's title ID: `package` refuses a dump with another one.
title_id = @TITLE_ID@
# Known dumps (sha256 of default.xbe); empty accepts any dump.
sha256 = []

[cli]
# The xboxrecomp-cli ./@SLUG@ runs: the bootstrap clones it at this release
# tag (or commit) when it finds none; with both, the commit locks the tag.
# `@SLUG@ pins refresh` prints the newest release.
@CLI_PIN@url = "@CLI_URL@"

[toolkit]
# `@SLUG@ setup` clones it into external/xboxrecomp at this commit. A
# release tag pins it too: tag = "..." (branch is then optional).
url = "@TOOLKIT_URL@"
branch = "@TOOLKIT_BRANCH@"
commit = "@TOOLKIT_COMMIT@"

[toolchain]
# The llvm-mingw release the windows target cross-compiles with, on every host.
llvm_mingw = "@LLVM_MINGW@"

[pipeline]
# Stamped into every generated file: fixed for the life of the game.
game_name = "@NAME@"
gen = "src/recomp/gen"
out = "analysis"
# Function starts the disassembler missed (ICALL failures at runtime).
seeds = ["config/seed_functions.json"]
# The toolkit's icall_feedback database belongs to another game: off.
icall_seeds = false
exclude_manual = "src/recomp_manual.c"

[pipeline.disasm]
# Every code section: without the XDK sections (D3D, DSOUND, XGRPH, ...)
# there are no function boundaries there, and their internal calls become
# stubs. A title whose XBE flags data sections executable sets
# text_only = true and names its code sections in extra_sections.
text_only = false

[build]
# The CMake target and file name: build-win/@EXE@.exe
exe = "@EXE@"
# windows builds on every host (llvm-mingw); macos builds on a Mac (Apple
# clang). Drop one to stop `build` offering it.
targets = ["windows", "macos"]
# The enhancements layer (the menu, render scale, present shaders; stock
# until a player changes them) and the APU's DSP JIT (the toolkit's default
# where it has an archive for the target).
stock_cmake = ["-DXBOXRECOMP_ENHANCE=ON", "-DXBOXRECOMP_APU_DSP=ON"]

# How much memory one generated-code compile job takes sets how many run
# at once. Unset, it is estimated (140 MiB per MB of the largest gen/
# file); after a build, `@SLUG@ doctor` shows the measured peak on its
# `build jobs` line, and that figure goes here.
# [build.resources]
# gen_job_mib = 1200
# tool_mib = 1700        # the largest single pipeline tool (disasm)
# tool_step = "disasm"

[data]
game_files = "game_files"

# Packaging (a private bundle with your own dump inside) is opt-in:
# [package]
# app = "@APP@"
# targets = ["windows", "steamos"]
# with packaging/launch.env.default.windows and packaging/windows/README.part.
# See docs/manifest.md, [package].

# The public repo (opt-in): `@SLUG@ public init`, then each round
# `@SLUG@ public export` and the push it prints; the private notes, the
# patterns and the rewrite rules stay out of it. See the CLI's
# docs/layout.md.
# [public]
# url = "git@github.com:OWNER/@SLUG@-recomp.git"
# author = "Your Name <you@users.noreply.github.com>"
# What the public repo says about itself to recomp.fyi: `public export`
# writes its .recomp.json from these keys (the CLI's docs/manifest.md,
# [public.recomp]). Only facts the repo vouches for; no unchecked IDs.
# [public.recomp]
# status = "exploring"
# The DecompBuddy listing: every export writes .decompbuddy.json from
# these keys and their defaults (docs/manifest.md, [public.decompbuddy]).
# Plain text, https links only.
# [public.decompbuddy]
# description = "A native port of @NAME@ (original Xbox), built from your own disc."
# art = "docs/images/cover.png"

# The player's build wizard (needs [package]): `@SLUG@ wizard build` makes
# its Windows, macOS and Linux downloads for a release tag, and
# .github/workflows/release-wizard.yml attaches them to the release. See
# the CLI's docs/wizard.md.
# [wizard]
# repo = "https://github.com/OWNER/@SLUG@-recomp.git"   # [public] url, https form
# icon = "packaging/wizard-icon.png"
# [[wizard.option]]
# key = "scale"
# label = "Render scale"
# kind = "range"
# min = 1
# max = 4
# default = 1
# config = "render.scale"
# [[wizard.option]]
# key = "fullscreen"
# label = "Fullscreen"
# kind = "bool"
# default = false
# config = "present.fullscreen"
# # RecompLauncher's recomplauncher.json in each wizard archive
# # (docs/manifest.md, [wizard.launcher]).
# [wizard.launcher]
# help = "Point it at the disc image you made from your own copy."
# # Redump's name, size and crc32 for each verified dump; never a guess.
# # [[wizard.launcher.dumps]]
"""

# Files `new` copies from this CLI's templates/new-game/, @KEY@ filled.
CLI_TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "new-game")
WORKFLOW = ".github/workflows/release-wizard.yml"


def workflow_text(values):
    with open(os.path.join(CLI_TEMPLATES, *WORKFLOW.split("/")), encoding="utf-8") as f:
        return fill(f.read(), values)


# The release workflow publishes a tag's section of this file as the
# release notes and stops the run when the tag has none.
CHANGELOG = """\
# Changelog

What changed for players in each release, newest first, in the style of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). A release tag's
section is its GitHub release notes: before tagging v1.0.0, add
`## [1.0.0] - YYYY-MM-DD` with the changes (Added, Changed, Fixed,
Removed). .github/workflows/release-wizard.yml stops when the tag has none.

## [Unreleased]
"""


PYPROJECT = """\
# The Python environment for the toolkit's tools and the build. ./@SLUG@
# (@SLUG@.py, standard library only) runs xboxrecomp-cli at the commit
# game.toml pins; `@SLUG@ setup` makes .venv/ from uv.lock (`uv sync
# --locked`) for cmake, ninja, capstone and pefile, and with --dev the
# tests and ruff. `@SLUG@ pins refresh` rewrites the lock.

[project]
name = "@SLUG@"
version = "0"
description = "@NAME@ static recompilation: the tools environment (the CLI is xboxrecomp-cli)"
requires-python = ">=3.9"
dependencies = [
  "cmake",
  "ninja",
  # The lifter decodes with capstone: a different version could change gen/.
  "capstone==5.0.9",
  "pefile==2024.8.26",
]

[dependency-groups]
dev = ["pytest", "ruff"]

# The gates every game runs the same way: `uv run pytest scripts` and
# `uv run ruff check . && uv run ruff format --check .` (checks.yml too).
[tool.ruff]
line-length = 100
target-version = "py39"
extend-exclude = ["@GEN@", "external", "third_party", ".venv*", "@OUT@", "build*", "dist", "_local"]

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B"]
ignore = [
  "E501",     # format wraps code; long strings and comments are left to review
  "UP031",    # %-formatting is fine; the unsafe fix can change a tuple argument's meaning
]

[tool.pytest.ini_options]
testpaths = ["scripts"]

[tool.uv]
package = false   # a plain environment: nothing here is installed as a project
# Wheels only: nothing builds from an sdist at install time.
no-build = true
"""

GITIGNORE = """\
# Written by `xbr new`. Game data, generated code, the toolchain and the
# bundles never enter git. The top-level entries are anchored (/x), and the
# ones a worktree holds as symlinks to the main checkout's are bare: a
# trailing-slash line matches a directory only.

# Your dump, and the analysis the pipeline writes beside it; `import`
# builds the dump beside it first and keeps the old one there until the
# new one is in place.
/@GAME_FILES@
/@GAME_FILES@.partial/
/@GAME_FILES@.old/

# Generated code and its key (`@SLUG@ package` regenerates when it differs).
/@GEN@/
/@GEN_PARENT@/gen.key.json
/@GEN_PARENT@/.gen-regenerating

# The pipeline's intermediates.
/@OUT@/

# Builds, and the packaging build trees (anchored: a change named
# openspec/changes/build-*/ is not one).
/@WINDOWS_DIR@/
/@MACOS_DIR@/
/build-*/
/build-logs/

# `@SLUG@ setup`: the pinned venvs, the toolchain, the toolkit and CLI clones.
/.venv*
/third_party
/external
/.xbr-pin
# `@SLUG@ package`'s stage records in a folder outside git (in a repo
# they live in the git directory).
/.xbr/

# `@SLUG@ package`: private bundles holding the game. Never commit them.
/dist/
*.dmg
*.exe
*.pdb
*.nsi
*.tar

# The bench host. Bare: a symlink to the workspace's one store.
bench-logs
/scripts/bench.env

# Game data, captures and game output, anywhere in the tree.
*.xbe
*.iso
*.xiso
*.xpr
*.xwb
*.adx
*.sfd
*.ipk
*.wav
*.bmp
*.png
# Screenshots of your own build for the README are the one exception.
!docs/images/*.png
*.ico
*.icns
*.ppm
*.raw
*.sav
*.xsv
UDATA/
TDATA/
saves/

*.pack
*.xtd
hud-pack.toml
textures-pack.toml
enhance-textures.local.toml
*.xmv
*.rws
*.awd
CACHE/

# Work that belongs outside the repo: worktrees live in the workspace's
# wt/ (doctor still reports one here), A/B and probe output in its runs/.
/wt/
_local/
runs/

# Backups: a tracked game.toml.bak-<date> is how one gets in.
*.bak
*.bak-*

# Per-user agent settings.
.claude/settings.local.json
CLAUDE.local.md

*.log
__pycache__/
.ruff_cache/
.DS_Store

# --- this game ---
"""

GITATTRIBUTES = """\
# Line endings that must survive a Windows checkout (core.autocrlf=true):
# the shell wrapper and the files a bundle carries to Linux and macOS run
# there, and a CR breaks them. cmd.exe wants CRLF. The pipeline rewrites
# config/*.json with LF; a CRLF checkout of them would read as modified.
*.sh      text eol=lf
*.py      text eol=lf
*.in      text eol=lf
*.toml    text eol=lf
*.json    text eol=lf
@SLUG@    text eol=lf
*.cmd     text eol=crlf
"""

SH_WRAPPER = """\
#!/bin/sh
# @SLUG@: the project CLI (@SLUG@.py). Python 3.9 or newer.
exec python3 "$(dirname "$0")/@SLUG@.py" "$@"
"""

# Written with CRLF (cmd.exe misreads an if block ending in a bare LF).
CMD_WRAPPER = """\
@echo off
rem @SLUG@: the project CLI (@SLUG@.py). Python 3.9 or newer.
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0@SLUG@.py" %*
) else (
    python "%~dp0@SLUG@.py" %*
)
exit /b %errorlevel%
"""

# openspec/: the design record (proposals, designs, specs), exported with
# the tree when the game has [public].
OPENSPEC_CONFIG = """\
schema: spec-driven

context: |
  Project: static recompilation of the original Xbox game @NAME@ (title
  @TITLE_ID@) into a native executable, built on the xboxrecomp toolkit and
  driven by xboxrecomp-cli (./@SLUG@).
  Layout: src/main.c is the host entry point; src/recomp_manual.c holds
  hand-written overrides; @GEN@/ is generated by `@SLUG@ analyze` and
  `@SLUG@ recomp` and is never hand-edited (missed functions are seeded in
  config/seed_functions.json); @GAME_FILES@/ holds the user's own dump and is
  never committed.
  Constraints: no game data, frames, audio or saves are ever committed.
"""

MIT = """\
MIT License

Copyright (c) @YEAR@ @NAME@ static recompilation contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
LICENSES = {"mit": MIT}
CHECKS = ".github/workflows/checks.yml"
GITIGNORE_TEST = "scripts/test_gitignore.py"


def cli_template(rel, values):
    with open(os.path.join(CLI_TEMPLATES, *rel.split("/")), encoding="utf-8") as f:
        return fill(f.read(), values)


README = """\
# @NAME@ static recompilation

A port of the original Xbox game *@NAME@* to native code with the
[xboxrecomp](https://github.com/apexJCL/xboxrecomp) toolkit, driven by
[xboxrecomp-cli](https://github.com/apexJCL/xboxrecomp-cli). Started with
`xbr new`.

**No game data here, and none ever will be.** Put your own dump of the disc
(`default.xbe` and the game's files) in `game_files/`; git ignores it.

```sh
./@SLUG@ setup      # once: .venv, llvm-mingw, the toolkit (each download sha256-pinned)
./@SLUG@ all        # analyze (parse, disasm, funcid, abi), recomp, build
./@SLUG@ doctor     # what this machine has, and what is next
```

Windows: `@SLUG@` (the `@SLUG@.cmd` wrapper) or `py -3 @SLUG@.py`, from a
short checkout path such as `C:\\g\\@SLUG@`, with
`git config --global core.longpaths true`.

The first build is `@WINDOWS_DIR@/@EXE@.exe`, cross-compiled with llvm-mingw on
any host, or `@MACOS_DIR@/@EXE@` with Apple clang on a Mac (Metal). It will
crash the first time: that is where the port starts.
`src/recomp_manual.c` takes hand-written overrides, `config/seed_functions.json`
the function starts the disassembler missed, and `./@SLUG@ analyze` then
`./@SLUG@ recomp` regenerate `src/recomp/gen/` (never edit it by hand).
The CLI's `docs/porting.md` has the loop; `game.toml` has every setting,
documented in the CLI's `docs/manifest.md`.

## Mods and enhancements

F10 on the keyboard opens a menu over the game. Every mod is off, or at the
Xbox's setting, unless the table says otherwise.

| Mod | Menu page | What it does | Default |
|---|---|---|---|
| **Profile** | Shaders | A post-processing shader over the picture: a CRT look, or FSR upscaling. | Off |
"""

# The template's commented fence-mirror line, which `new` replaces with the
# game's own when it finds D3D's fence wait in the dump.
FENCE_EXAMPLE = "/* xbox_Nv2aMirrorFence(0x00000000, 0x2C, 0x30); */"
FENCE_DOC = 'see docs/porting.md "The D3D fence"'

# What `new` patches in the toolkit's template: (file, old, new, what to do
# by hand if the template changed, every occurrence?). A patch for one
# place must match exactly once; one marked for every occurrence (the
# game's name, which the template prints and comments) needs at least one.
# A patch whose new text names a value this game does not have (the fence
# line, when the dump did not give it) is skipped.
ALL = True
TEMPLATE_PATCHES = (
    (
        "CMakeLists.txt",
        "project(your_game_recomp C)",
        "project(@EXE@ C)",
        "set project() to @EXE@ (the exe name game.toml builds)",
    ),
    ("CMakeLists.txt", "YOUR_GAME_NAME", "@NAME@", "", ALL),
    (os.path.join("src", "main.c"), "YOUR_GAME_NAME", "@NAME@", "", ALL),
    (
        os.path.join("src", "main.c"),
        "#define YOUR_GAME_ENTRY_POINT   0x00000000",
        "#define YOUR_GAME_ENTRY_POINT   0x@ENTRY@",
        "set YOUR_GAME_ENTRY_POINT to 0x@ENTRY@ (the XBE entry point)",
    ),
    (
        os.path.join("src", "main.c"),
        '#define YOUR_GAME_XBE_PATH      "game\\\\Your Game Title\\\\default.xbe"',
        '#define YOUR_GAME_XBE_PATH      "@XBE_PATH@"',
        "set YOUR_GAME_XBE_PATH to @XBE_PATH@",
    ),
    (
        os.path.join("src", "main.c"),
        '#define YOUR_GAME_DIR            "game\\\\Your Game Title"',
        '#define YOUR_GAME_DIR            "@GAME_FILES@"',
        "set YOUR_GAME_DIR to @GAME_FILES@",
    ),
    (
        os.path.join("src", "main.c"),
        " *   Title ID:    0x00000000",
        " *   Title ID:    0x@TITLE_ID_HEX@",
        "",
    ),
    (
        os.path.join("src", "main.c"),
        " *   Entry point: 0x00000000",
        " *   Entry point: 0x@ENTRY@",
        "",
    ),
    (
        os.path.join("src", "main.c"),
        FENCE_EXAMPLE,
        "@FENCE_LINE@",
        "add `@FENCE_CALL@` after xbox_MemoryLayoutInit yourself",
    ),
    (
        "CMakeLists.txt",
        adx.CMAKE_ANCHOR,
        "@ENV_CMAKE@",
        "after add_subdirectory(xboxrecomp), define RECOMP_ENV_HAVE_GAME_KEYS on the "
        "recomp_env target and add src/env to its include directories (PUBLIC), "
        "so @ENV_HEADER@ is read",
    ),
)
# A declaration the template lacks and Clang (llvm-mingw) requires; MSVC
# only warned. Added after the entry point's declaration when the file has
# none. The toolkit's own fix makes this a no-op.
DISPATCH_DECL = (
    "extern void xbe_entry_point(void);\n",
    "extern void xbe_entry_point(void);\n\n"
    "/* Flat dispatch table builder (recomp_dispatch.c): declared here because\n"
    " * main.c does not include recomp_types.h, and Clang rejects the implicit\n"
    " * declaration MSVC only warned about. */\n"
    "extern int recomp_dispatch_init(void);\n",
)

# The two-host template's host sections. Without one, src/main.c is the
# Win32-only template (toolkit blinx2-v0.3.0 and older).
WIN32_SECTION = "#if defined(_WIN32)"
WIN32_ONLY_NOTE = "has the Win32-only template: `build macos` will not compile"


def fill(text, values):
    for k, v in values.items():
        text = text.replace("@%s@" % k, str(v))
    return text


def write(path, text, crlf=False, executable=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        raise CliError("%s exists; new never overwrites a file" % path)
    with open(path, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
        f.write(text)
    if executable:
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


# ── the pins ─────────────────────────────────────────────────────────────


def installed_commit():
    """The commit uv installed this package from (PEP 610 direct_url.json,
    what `uvx --from git+URL` records), or ''."""
    try:
        text = metadata.distribution("xboxrecomp-cli").read_text("direct_url.json")
        return (json.loads(text or "{}").get("vcs_info") or {}).get("commit_id", "") or ""
    except Exception:  # noqa: BLE001  (no distribution, no file, not JSON: the same answer)
        return ""


def resolve_cli_commit(override="", offline=False):
    """(commit, how): the checkout this runs from, else the installed
    distribution's, else the remote's main, else zeros."""
    if override:
        return override, "--cli-commit"
    head, dirty = cli_dir.tree_state()
    if head:
        return head, "this checkout" + (" (uncommitted changes)" if dirty else "")
    c = installed_commit()
    if c:
        return c, "the installed distribution"
    if not offline:
        c = pins.remote_head(pins.CLI_URL, pins.CLI_BRANCH)
        if c:
            return c, "%s %s" % (pins.CLI_URL, pins.CLI_BRANCH)
    return ZERO, "unresolved: fill in [cli] commit"


def resolve_cli_pin(tag="", commit="", offline=False):
    """(tag, commit, how) for [cli]: --cli-tag (its commit from
    --cli-commit, else the remote's tag, else none offline), --cli-commit,
    this checkout (with the release tag on its HEAD, if any), the installed
    distribution (no tag), else the remote's newest release, else
    resolve_cli_commit's answer."""
    if tag:
        if not gitpin.tag_ok(tag):
            raise CliError("--cli-tag %r is not a plain tag name" % tag)
        why = ""
        if not commit and not offline:
            tags = gitpin.remote_tags(pins.CLI_URL)
            if tags is None:
                why = "%s unreachable; " % pins.CLI_URL
            elif tag not in tags:
                raise CliError("--cli-tag %s is not on %s" % (tag, pins.CLI_URL))
            commit = (tags or {}).get(tag, "")
        return tag, commit, "--cli-tag" + ("" if commit else " (%sno commit to lock it)" % why)
    head, _ = cli_dir.tree_state()
    if not commit and head:
        t = gitpin.version_tag_at(cli_dir.cli_dir(), pins.CLI_TAG_PREFIX)
        if t:
            c, how = resolve_cli_commit()
            how += ", release " + t
            if not offline:
                # A release tagged here but not pushed: a fresh clone of the
                # game could not find it.
                tags = gitpin.remote_tags(pins.CLI_URL)
                if tags is None:
                    how += " (%s unreachable: is the tag pushed?)" % pins.CLI_URL
                elif tags.get(t) != c:
                    how += " (local only: push the tag to %s before the game)" % pins.CLI_URL
            return t, c, how
    if not commit and not head and not installed_commit() and not offline:
        new = gitpin.newest_with_prefix(gitpin.remote_tags(pins.CLI_URL) or {}, pins.CLI_TAG_PREFIX)
        if new:
            return new[0], new[1], "%s, the newest release" % pins.CLI_URL
    c, how = resolve_cli_commit(commit, offline)
    return "", c, how


def cli_pin_lines(tag, commit):
    """game.toml's [cli] pin lines, before url."""
    return "".join('%s = "%s"\n' % (k, v) for k, v in (("tag", tag), ("commit", commit)) if v)


def git_branch(d):
    r = subprocess.run(
        ["git", "-C", d, "rev-parse", "--abbrev-ref", "HEAD"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    return r.stdout.decode(errors="replace").strip() if r.returncode == 0 else ""


def toolkit_checkout(root, environ=None):
    """A toolkit checkout the game would use as it is: $XBOXRECOMP_DIR,
    else ../xboxrecomp beside the game (toolkit.toolkit_dir's order,
    without external/, which does not exist yet)."""
    environ = os.environ if environ is None else environ
    if environ.get("XBOXRECOMP_DIR"):
        return os.path.abspath(environ["XBOXRECOMP_DIR"])
    beside = os.path.abspath(os.path.join(root, "..", "xboxrecomp"))
    return beside if os.path.isdir(os.path.join(beside, "tools")) else ""


def resolve_toolkit_commit(root, url, branch, override="", offline=False):
    if override:
        return override, "--toolkit-commit"
    d = toolkit_checkout(root)
    if d and host.git_head(d):
        on = git_branch(d)
        return host.git_head(d), d + ("" if on in (branch, "") else " (not on %s)" % branch)
    if not offline:
        c = pins.remote_head(url, branch)
        if c:
            return c, "%s %s" % (url, branch)
    return ZERO, "unresolved: fill in [toolkit] commit"


# ── the scaffold ─────────────────────────────────────────────────────────


def clean_name(title, slug):
    """A certificate title as a TOML basic string the bootstrap's line
    parser reads: no backslash, quote or control character (LINE_KEYS
    forbids escapes), else the slug."""
    return re.sub(r'[\\\x00-\x1f\x7f"]', " ", title).strip() or slug


def slug_from(path):
    s = re.sub(r"[^a-z0-9-]+", "-", os.path.basename(os.path.abspath(path)).lower()).strip("-")
    return s or "game"


def read_xbe_bytes(path, off, n):
    """Up to n bytes of default.xbe at file offset off, from the XBE itself,
    a dump folder or a disc image (any extension, judged as import judges
    it), so a porter holding only the .iso can start a game; the image is
    read in place."""
    if os.path.isfile(path):
        with open(path, "rb") as f:
            if f.read(4) == b"XBEH":
                f.seek(off)
                return f.read(n)
    # Import's own reader: the same lookup its title check makes later, and
    # the same words for an archive or a .cue.
    with dump.Source(path, "default.xbe") as src:
        return src.xbe_read(off, n, "default.xbe")


def read_xbe_header(path):
    """The first 64 KiB of default.xbe: the header and certificate."""
    return read_xbe_bytes(path, 0, 0x10000)


def find_fence(path):
    """(Fence or None, why not, [(library, version)]): D3D's fence wait in
    the dump's D3D section, or in every executable section when it has
    none, with exactly one match."""
    head = xbe.headers(lambda off, n: read_xbe_bytes(path, off, n))
    secs = xbe.sections(head)
    try:
        libs = xbe.libraries(head)
    except xbe.XbeError:
        libs = []
    d3d = [s for s in secs if s.name == "D3D"]
    scan = d3d or [s for s in secs if s.flags & xbe.SECTION_EXECUTABLE]
    found = []
    for s in scan:
        code = read_xbe_bytes(path, s.raw_off, s.raw_size)
        if len(code) < s.raw_size:
            # A short dump: a missing match there says nothing about D3D.
            return (
                None,
                "%s section truncated (%d of %d bytes)"
                % (
                    s.name,
                    len(code),
                    s.raw_size,
                ),
                libs,
            )
        found += xbe.find_d3d_fences(code, s.va)
    if len(found) == 1:
        return found[0], "", libs
    where = "D3D" if d3d else "the executable sections"
    if not found:
        why = "no match in D3D" if d3d else "no D3D section"
    else:
        why = "%d matches in %s" % (len(found), where)
    return None, why, libs


def fence_values(path, h):
    """What the fence detection gives main.c and the summary: ({FENCE_LINE,
    FENCE_CALL} or {}, the D3D fence note's start, the libraries note or
    '')."""
    if not h:
        return {}, "D3D fence: not found (no XBE read)", ""
    try:
        fence, why, libs = find_fence(path)
    except (OSError, ValueError, CliError) as e:
        return {}, "D3D fence: not found (%s)" % e, ""
    lib_note = "XDK libraries: " + ", ".join("%s %s" % lib for lib in libs) if libs else ""
    if not fence:
        return {}, "D3D fence: not found (%s)" % why, lib_note
    call = "xbox_Nv2aMirrorFence(0x%08X, 0x%02X, 0x%02X)" % (fence.device, fence.put, fence.get)
    d3d = next(("%s %s" % lib for lib in libs if lib[0].startswith("D3D8")), "section D3D")
    note = (
        "D3D fence: device pointer 0x%08X (+0x%02X submitted, +0x%02X completed), from the "
        "fence wait at 0x%08X in %s" % (fence.device, fence.put, fence.get, fence.wait, d3d)
    )
    line = "%s;   /* from D3D's fence wait at 0x%08X */" % (call, fence.wait)
    return {"FENCE_LINE": line, "FENCE_CALL": call}, note, lib_note


def fence_note(start, v, main_c):
    """The D3D fence note's end: what main.c ended up with (main_c is its
    text, None when the template was not copied)."""
    if "FENCE_LINE" not in v:
        if main_c is None:
            return "%s; add the line yourself when you copy the template, %s" % (start, FENCE_DOC)
        if FENCE_EXAMPLE in main_c:
            return "%s; main.c keeps the commented example, %s" % (start, FENCE_DOC)
        return "%s; the template has no example line, add the line yourself, %s" % (
            start,
            FENCE_DOC,
        )
    if main_c is None:
        return "%s; add `%s` after xbox_MemoryLayoutInit when you copy the template" % (
            start,
            v["FENCE_CALL"],
        )
    if v["FENCE_LINE"] in main_c:
        return start + "; main.c carries the mirror line"
    return start + "; the template has no example line to replace (see below)"


def adx_values(path, h):
    """What CRI ADX detection gives game.toml, the template and the summary:
    ({ENV_HEADER_LINE, ENV_HEADER[, ENV_CMAKE]}, the note or ''). ENV_CMAKE
    is there only for an ADX title: `new` then writes the env header with
    the guest lock and scheduler defaults, its CMake wiring and its doc."""
    v = {"ENV_HEADER_LINE": "", "ENV_HEADER": adx.ENV_HEADER}
    if not h:
        return v, ""
    try:
        f = adx.scan(lambda off, n: read_xbe_bytes(path, off, n))
    except (OSError, ValueError, CliError) as e:
        return v, "CRI ADX: not looked for (%s)" % e
    if not adx.found(f):
        return v, adx.describe(f)
    v["ENV_HEADER_LINE"] = (
        "# This game's recomp_env rows and defaults (CRI ADX: the guest lock and\n"
        "# scheduler), documented in docs/env.md.\n"
        'env_header = "%s"\n' % adx.ENV_HEADER
    )
    v["ENV_CMAKE"] = adx.CMAKE_TEXT
    return v, "%s; %s defaults GUEST_LOCK and GUEST_SCHED to 1 (CRI's priority lock, %s)" % (
        adx.describe(f),
        adx.ENV_HEADER,
        adx.ENV_DOC,
    )


def xbe_values(path, asked=False):
    """What the dump's header gives the manifest and main.c, or {} with the
    reason when there is no readable XBE. A dump named by --xbe (asked) that
    cannot be read is an error: written as title ID 0, import would refuse
    that same dump afterwards."""
    try:
        if not path or not os.path.exists(path):
            raise CliError("%s: no such file or folder" % path)
        h = xbe.read_header(read_xbe_header(path))
    except (OSError, ValueError, CliError) as e:
        if asked:
            raise CliError("--xbe %s" % e) from e
        return (
            {},
            "no XBE read (%s): title_id is 0 and the entry point 0x00000000 until you "
            "fill them in, and import refuses every dump until then; --xbe takes your "
            "disc image" % e,
        )
    return h, "%s: title %r, title ID 0x%08X, entry point 0x%08X (%s)" % (
        path,
        h["title"],
        h["title_id"],
        h["entry"],
        h["kind"],
    )


def check_dir(root):
    """Absent, empty, or holding only game_files/ (the dump put there
    first): nothing of ours is overwritten either way."""
    if os.path.exists(root):
        if not os.path.isdir(root):
            raise CliError("%s exists and is not a directory" % root)
        if set(os.listdir(root)) - {"game_files", ".DS_Store"}:
            raise CliError(
                "%s is not empty; new writes into an empty or absent directory "
                "(game_files/ with your dump may already be there)" % root
            )


def patch_template(src, dst, values):
    """Copy the toolkit's templates/new-game into the game and patch the
    places it marks for editing. Returns the edits left to make by hand
    (a template that changed): the copy lands either way."""
    notes = []
    for rel in (
        "CMakeLists.txt",
        os.path.join("src", "main.c"),
        os.path.join("src", "recomp_manual.c"),
    ):
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        if not os.path.isfile(s):
            notes.append("the toolkit template has no %s: copy one from another game" % rel)
            continue
        with open(s, encoding="utf-8", newline="") as f:
            text = f.read()
        for file, old, new, hint, *every in TEMPLATE_PATCHES:
            if file != rel or any(k not in values for k in re.findall(r"@(\w+)@", new)):
                continue
            n = text.count(old)
            if n == 1 or (every and n):
                text = text.replace(old, fill(new, values))
            elif hint:
                notes.append("%s: %s (the template changed)" % (rel, fill(hint, values)))
        if rel.endswith("main.c") and "recomp_dispatch_init(void)" not in text:
            if text.count(DISPATCH_DECL[0]) == 1:
                text = text.replace(*DISPATCH_DECL)
            else:
                notes.append("src/main.c: declare `extern int recomp_dispatch_init(void);`")
        if rel.endswith("main.c") and WIN32_SECTION not in text:
            # An older toolkit checkout (XBOXRECOMP_DIR, ../xboxrecomp): the
            # Windows build still works, so a note, not an error.
            notes.append(
                "the toolkit at %s %s until the toolkit pin moves past blinx2-v0.3.0, "
                "or drop macos from build.targets"
                % (values.get("TOOLKIT_COMMIT", "?")[:12], WIN32_ONLY_NOTE)
            )
        write(d, text)
    return notes


def scaffold(root, a):
    """Write the files; return (values, notes, fence) for the summary:
    fence is the D3D fence note's start and the libraries note."""
    slug = a.slug or slug_from(root)
    if not manifest.SLUG.match(slug):
        raise CliError("slug %r: lower-case letters, digits and '-' only (--slug)" % slug)
    check_dir(root)
    xbe_path = a.xbe or os.path.join(root, "game_files", "default.xbe")
    h, xbe_note = xbe_values(xbe_path, asked=bool(a.xbe))
    fence_v, fence_start, lib_note = fence_values(xbe_path, h)
    adx_v, adx_note = adx_values(xbe_path, h)
    name = clean_name(a.name or h.get("title") or "", slug)
    cli_tag, cli_commit, cli_how = resolve_cli_pin(a.cli_tag, a.cli_commit, a.offline)
    tk_commit, tk_how = resolve_toolkit_commit(
        root, a.toolkit_url, a.toolkit_branch, a.toolkit_commit, a.offline
    )
    exe = slug.replace("-", "_") + "_recomp"
    v = {
        "NAME": name,
        "SLUG": slug,
        "EXE": exe,
        "APP": re.sub(r"[^A-Za-z0-9]", "", name.title()) or slug,
        "TITLE_ID": "0x%08X" % h.get("title_id", 0),
        "TITLE_ID_HEX": "%08X" % h.get("title_id", 0),
        "ENTRY": "%08X" % h.get("entry", 0),
        "CLI_PIN": cli_pin_lines(cli_tag, cli_commit),
        "CLI_URL": pins.CLI_URL,
        "TOOLKIT_URL": a.toolkit_url,
        "TOOLKIT_BRANCH": a.toolkit_branch,
        "TOOLKIT_COMMIT": tk_commit,
        "LLVM_MINGW": a.llvm_mingw,
        "GAME_FILES": "game_files",
        "XBE_PATH": "game_files/default.xbe",
        "GEN": "src/recomp/gen",
        "GEN_PARENT": "src/recomp",
        "OUT": "analysis",
        "WINDOWS_DIR": "build-win",
        "MACOS_DIR": "build",
        **fence_v,
        **adx_v,
    }
    notes = [
        xbe_note,
        "cli %s: %s" % (gitpin.describe({"tag": cli_tag, "commit": cli_commit}), cli_how),
    ]
    notes.append("toolkit commit %s: %s" % (tk_commit[:12], tk_how))
    if adx_note:
        notes.append(adx_note)

    def j(*p):
        return os.path.join(root, *p)

    # Validated before the first write: a manifest the CLI would refuse
    # must not be left on disk for the retry to find "not empty".
    text = fill(GAME_TOML, v)
    manifest.parse_text(text, "game.toml")
    write(j("game.toml"), text)
    G = manifest.use(manifest.load(root))
    write(j(slug + ".py"), wrapper.template_text())
    write(j(slug), fill(SH_WRAPPER, v), executable=True)
    write(j(slug + ".cmd"), fill(CMD_WRAPPER, v), crlf=True)
    write(j("pyproject.toml"), fill(PYPROJECT, v))
    write(j(".gitignore"), fill(GITIGNORE, v))
    write(j(".gitattributes"), fill(GITATTRIBUTES, v))
    write(j("README.md"), fill(README, v))
    write(j("CHANGELOG.md"), CHANGELOG)
    write(j(*WORKFLOW.split("/")), workflow_text(v))
    write(j(*CHECKS.split("/")), cli_template(CHECKS, v))
    write(j(*GITIGNORE_TEST.split("/")), cli_template(GITIGNORE_TEST, v))
    # The option defaults, so a game starts from the toolkit's rather than
    # from another game's copy and its drift.
    write(j("packaging", config_defaults.NAME), config_defaults.template_text(name))
    if a.license:
        write(
            j("LICENSE"), fill(LICENSES[a.license], dict(v, YEAR=str(datetime.date.today().year)))
        )
    if not a.no_openspec:
        write(j("openspec", "config.yaml"), fill(OPENSPEC_CONFIG, v))
        for d in ("specs", "changes"):
            write(j("openspec", d, ".gitkeep"), "")
    if "ENV_CMAKE" in v:
        write(j(*adx.ENV_HEADER.split("/")), adx.HEADER_TEXT)
        write(j(*adx.ENV_DOC.split("/")), adx.DOC_TEXT)
    write(j("config", "seed_functions.json"), "[]\n")
    os.makedirs(G.game_files, exist_ok=True)
    os.makedirs(G.gen, exist_ok=True)
    return v, notes, (fence_start, lib_note)


def finish(root, v, a, notes, fence=("", "")):
    """The toolkit clone, the template copy, the pins and the lock: each
    one needs the network, git or uv, and each failure becomes the command
    that does it later. fence is scaffold's (D3D fence note start,
    libraries note), finished here once main.c is known."""
    slug = v["SLUG"]
    cmd = slug if host.host_os() == "windows" else "./" + slug
    later = []
    # A checkout the game would use ($XBOXRECOMP_DIR, ../xboxrecomp) needs
    # no network; clone_toolkit leaves it as it is too.
    tk = toolkit.toolkit_dir()
    if not os.path.isdir(os.path.join(tk, "tools")):
        tk = ""
        if a.offline:
            later.append("'%s setup' clones the toolkit (offline now)" % cmd)
        else:
            try:
                tk = toolkit.clone_toolkit()
            except CliError as e:
                later.append("'%s setup' clones the toolkit (%s)" % (cmd, e))
    template_notes, main_c = [], None
    if tk:
        template_notes = patch_template(os.path.join(tk, TEMPLATE_DIR), root, v)
        main_path = os.path.join(root, "src", "main.c")
        if os.path.isfile(main_path):
            with open(main_path, encoding="utf-8") as f:
                main_c = f.read()
    if fence[0]:
        notes.append(fence_note(fence[0], v, main_c))
    if fence[1]:
        notes.append(fence[1])
    notes += template_notes
    if tk and "ENV_CMAKE" in v:
        # The defaults name two toolkit rows: a toolkit without them would
        # not compile the header, so say it now rather than at the build.
        env_h = None
        try:
            with open(os.path.join(tk, "src", "platform", "recomp_env.h"), encoding="utf-8") as f:
                env_h = f.read()
        except OSError:
            pass
        gap = adx.toolkit_gap(env_h)
        if gap:
            notes.append(
                "%s: %s at this pin; drop the rows it lacks or move the pin to the fork"
                % (adx.ENV_HEADER, gap)
            )
    if not tk:
        later.append(
            "then copy external/xboxrecomp/%s/ (CMakeLists.txt, src/) here and set "
            "project(%s C), YOUR_GAME_ENTRY_POINT 0x%s, YOUR_GAME_XBE_PATH %s, "
            "YOUR_GAME_DIR %s, and declare recomp_dispatch_init in src/main.c"
            % (TEMPLATE_DIR, v["EXE"], v["ENTRY"], v["XBE_PATH"], v["GAME_FILES"])
        )
        if "ENV_CMAKE" in v:
            later.append(
                "and in CMakeLists.txt, after add_subdirectory(xboxrecomp): "
                "target_compile_definitions(recomp_env PUBLIC RECOMP_ENV_HAVE_GAME_KEYS) and "
                "target_include_directories(recomp_env PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src/env)"
            )
    if a.offline:
        later.append(
            "'%s pins refresh' writes config/setup-pins.json and uv.lock (offline now)" % cmd
        )
    else:
        try:
            pins.pins_refresh()
        except (CliError, OSError, ValueError) as e:
            later.append(
                "'%s pins refresh' writes config/setup-pins.json and uv.lock (%s)" % (cmd, e)
            )
    return later


def summary(root, v, notes, later):
    slug = v["SLUG"]
    cmd = slug if host.host_os() == "windows" else "./" + slug
    host.say()
    host.say("== new: %s in %s ==" % (v["NAME"], root))
    for n in notes:
        host.say("  " + n)
    if later:
        host.say("left to do (no network, git or uv for it now):")
        for n in later:
            host.say("  - " + n)
    host.say("next:")
    host.say(
        "  1. cd %s && %s import PATH with your disc image or folder, or put the files "
        "in %s/" % (root, cmd, v["GAME_FILES"])
    )
    host.say("  2. %s setup" % cmd)
    # This host's default build (build.default_build_target): its own target.
    win_out = "%s/%s.exe" % (v["WINDOWS_DIR"], v["EXE"])
    if host.host_os() != "macos":
        host.say("  3. %s all        -> %s" % (cmd, win_out))
    elif any(WIN32_ONLY_NOTE in n for n in notes):
        # `all` would build macos, which this template cannot (the note above).
        host.say(
            "  3. %s analyze && %s recomp && %s build windows -> %s" % (cmd, cmd, cmd, win_out)
        )
    else:
        host.say("  3. %s all        -> %s/%s" % (cmd, v["MACOS_DIR"], v["EXE"]))
    host.say("Commit the directory when you like: the dump, gen/ and the toolchain are ignored.")


def make_parser(prog):
    ap = argparse.ArgumentParser(
        prog="%s new" % prog,
        description="a starter game in DIR: manifest, bootstrap, tools environment, "
        "the toolkit's template with your game's constants, the toolkit clone and pins",
    )
    ap.add_argument("dir", help="the game's directory (absent, or empty)")
    ap.add_argument("--slug", help="the command name, [a-z0-9-] (default: DIR's name)")
    ap.add_argument("--name", help="the game's name (default: the XBE certificate's title)")
    ap.add_argument(
        "--xbe",
        metavar="DUMP",
        help="read the title, title ID and entry point from your disc image (.iso, "
        ".xiso), dump folder or default.xbe (default: DIR/game_files/default.xbe "
        "if it is there); read in place, never copied",
    )
    ap.add_argument("--toolkit-url", default=TOOLKIT_URL)
    ap.add_argument("--toolkit-branch", default=TOOLKIT_BRANCH)
    ap.add_argument(
        "--toolkit-commit", default="", help="default: a checkout beside DIR, else the branch head"
    )
    ap.add_argument("--cli-commit", default="", help="default: the commit this CLI runs from")
    ap.add_argument(
        "--cli-tag",
        default="",
        help="pin this CLI release tag (default: the release this CLI runs at, if any)",
    )
    ap.add_argument("--llvm-mingw", default=LLVM_MINGW, help="the llvm-mingw release tag")
    ap.add_argument(
        "--license",
        choices=sorted(LICENSES),
        help="write LICENSE (default: none; packaging needs one, and the choice is the owner's)",
    )
    ap.add_argument(
        "--no-openspec",
        action="store_true",
        help="no openspec/ design record (only for a game that will have no [public])",
    )
    ap.add_argument(
        "--offline",
        action="store_true",
        help="write the files only: no clone, no pins, no lock (each is named as a later step)",
    )
    return ap


def main(argv, prog="xbr"):
    a = make_parser(prog).parse_args(argv)
    root = os.path.abspath(a.dir)
    try:
        v, notes, fence = scaffold(root, a)
        later = finish(root, v, a, notes, fence)
    except (CliError, manifest.ManifestError) as e:
        print("%s new: %s" % (prog, e), file=sys.stderr)
        return 1
    summary(root, v, notes, later)
    return 0
