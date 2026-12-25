"""The top-level help, as text: what `<game> --help` prints.

Standard library only and Python 3.9 syntax: the game's bootstrap runs this
file with the host's Python when uv is missing, so a fresh host still sees
the command list. main.py prints the same text, so the help reads the same
whichever Python runs it (argparse's own layout changes between versions).

  python3 helptext.py GAME_ROOT SLUG
"""

import os
import re
import sys

DOC = """\
@slug@: set up, generate, build and package @name@ on this host.

Commands:
  @slug@ /path/to/dump                  your disc image (.iso) or the folder
                                        with default.xbe: checks it is @name@,
                                        puts its files in place, then the same
                                        as the line below (a game with no
                                        [package] only imports: no package
                                        options such as --hud-pack)
  @slug@                                package for this computer (macos on a
                                        Mac, steamos on Linux, windows on
                                        Windows): sets up, generates and builds
                                        whatever is missing or out of date
  @slug@ package windows|steamos|macos  the same, for a given target: dist/
  @slug@ import PATH [--replace]        only the import (--check compares, writes
                                        nothing)
  @slug@ saves import --from PATH       your saves from a folder or zip (another
                                        install, a console or Cxbx copy, the menu's
                                        export); backs up first (saves list shows)
  @slug@ report inspect|replay ZIP      a bug report from the menu: what it holds;
                                        its recordings replayed on its saves
  @slug@ mods list|add|enable|disable   mod packages: add a folder, zip or git
                                        URL (built in at the next package);
                                        switch mods on or off (docs/mods.md)
  @slug@ doctor                         what this host has, and what it can package
  @slug@ fingerprint [PATH]             whether your dump's code is the one the
                                        port was made from (modded data or code)
  @slug@ enhance hud [--font FONT]      your HUD texture pack from your own dump
                                        (dist/enhance/hud/; package --hud-pack
                                        puts it in your bundle; never share it)
  @slug@ enhance overlay [--seeds A,T]  the menu's game colours from your dump:
                                        prints the hex for review (theme.toml
                                        in dist/enhance/overlay/; copy it to
                                        enhance/overlay/ beside config/)
  @slug@ enhance hud --import DIR       a pack from your edited <hash>.png files
                                        (dist/enhance/import/; --from-dumps DIR
                                        upscales a dump's textures instead)
  @slug@ enhance textures export --dump DIR
                                        a dump's textures as <hash>.png, to edit
  @slug@ enhance textures inventory [--dump DIR]
                                        every texture, from your dump and sources
  @slug@ enhance textures estimate [--preset P]
                                        what a texture pack would cost
  @slug@ enhance textures build [--preset P]
                                        your texture pack from your own dump
                                        (dist/enhance/textures/; package
                                        --texture-pack bundles it; never share it)
  @slug@ enhance textures compare       every upscaler, side by side, on a few
                                        of your textures
  @slug@ enhance textures pick CLASS UPSCALER
                                        a class's upscaler, in the config
  @slug@ enhance textures backend [install torch]
                                        the local upscalers; prints the plugin's
                                        install line, downloads nothing
  @slug@ enhance serve [--backend NAME] an upscaler of this machine as a service
                                        for another's builds (127.0.0.1 unless
                                        --host; a token off loopback)
  @slug@ enhance preview [--no-browser] a local page: upscalers, coverage, crops,
                                        a run's misses; saves the config
  @slug@ clean --bundles|--build|--all  free space: lists what it would delete
                                        (deletes with --yes)
  @slug@ setup [--dev] [--no-toolkit]   fetch the pinned toolchain into this tree

Developer commands:
  @slug@ analyze | recomp | all         the pipeline (parse disasm funcid abi names
                                        recomp; ghidra is optional)
  @slug@ build [windows|macos|linux]    compile @windows_dir@/, @macos_dir@/ or
                                        build-linux/ (linux: DXVK-native)
  @slug@ pins refresh                   maintainers: re-pin the downloads
  @slug@ wizard build [--tag TAG]       the player's build wizard for a release
                                        (dist/wizard/; config, check)
  @slug@ public init|export|pr|audit    maintainers: the public repo (one commit
                                        per round; docs/layout.md)
  @slug@ match PATH [--release ID]      maintainers: the port's names in another
                                        release (config/releases/; docs/names.md)
  @slug@ xbsdb [--check]                maintainers: XDK library names from
                                        XbSymbolDatabase (docs/xbsdb.md)
  @slug@ xdklib [--lib DIR] [--check]   maintainers: XDK library names from your
                                        XDK's .lib files (docs/xdklib.md)
  @slug@ derive [--peer DIR] [--check]  maintainers: derived names with a tier
                                        for unnamed code (docs/derive.md)
  @slug@ hud-map <action>               the HUD table: capture, propose, review,
                                        emit, check (frames stay on this machine)
  @slug@ frames compact DIR...          frame dumps to lossless PNG, each checked
                                        before its BMP goes (--dry-run: the bytes
                                        it would save)
  @slug@ workflow --check               the CI workflows against the CLI's
                                        templates
  @slug@ wt new NAME REPO...            an agent's worktree set under the
                                        workspace's wt/ (xbr wt new --help)
  @slug@ disc list | run [-- CMD]       the disc image from its backup in a temp
                                        dir for import or CMD, then removed
  @slug@ new DIR                        start another game: a manifest, bootstrap
                                        and template in DIR (xbr new --help)
  @slug@ bench <command>                drive the Proton bench host (@slug@ bench --help)

`@slug@ <command> --help` for the options. Windows: `@slug@.cmd`, or
`py -3 @slug@.py`. Docs: docs/packaging.md.
"""


OUTSIDE = """\
usage: @prog@ [--game DIR] command ...

@prog@: the xboxrecomp toolchain. There is no game.toml here, so the one
command that runs is `new`:

  @prog@ new DIR [--xbe DUMP]
      start a game in DIR; DUMP is your disc image (.iso, .xiso), dump
      folder or default.xbe, read in place for the title, title ID and
      entry point
  @prog@ new --help
      its options

Inside a game (or with --game DIR) `@prog@ --help` lists that game's
commands. After `new`: `./SLUG import DUMP`, `./SLUG setup` and `./SLUG all`
in DIR (its README.md).
"""


def outside_help(prog="xbr"):
    """What --help prints where no game.toml is: the game's own help names
    the game, so it cannot be rendered before there is one."""
    return OUTSIDE.replace("@prog@", prog)


def render(slug, name, windows_dir="build-win", macos_dir="build"):
    """DOC for this game: its first line is the description, the rest the
    epilog argparse prints under the options."""
    text = DOC
    for k, v in (
        ("slug", slug),
        ("name", name),
        ("windows_dir", windows_dir),
        ("macos_dir", macos_dir),
    ):
        text = text.replace("@%s@" % k, v)
    return text


def top_help(slug, name, windows_dir="build-win", macos_dir="build"):
    """The whole `--help` output."""
    doc = render(slug, name, windows_dir, macos_dir)
    first, rest = doc.split("\n\n", 1)
    return (
        "usage: %s [-h] command ...\n\n%s\n\npositional arguments:\n  command\n\n"
        "options:\n  -h, --help  show this help message and exit\n\n%s"
    ) % (slug, first, rest)


def line_value(text, table, key):
    """`key = "..."` inside [table], as the bootstrap reads [cli]."""
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            cur = line.strip("[]").strip()
            continue
        if cur != table:
            continue
        m = re.match(r'^%s\s*=\s*"([^"\\]*)"\s*(#.*)?$' % re.escape(key), line)
        if m:
            return m.group(1)
    return None


def main(argv):
    root, slug = argv[0], argv[1]
    with open(os.path.join(root, "game.toml"), encoding="utf-8") as f:
        text = f.read()
    name = line_value(text, "game", "name") or slug
    dirs = [line_value(text, "build", k) for k in ("windows_dir", "macos_dir")]
    sys.stdout.write(top_help(slug, name, dirs[0] or "build-win", dirs[1] or "build"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
