"""saves-signing.toml: game.toml [saves] signing and [[saves.signed]] as the
runtime reads them beside the exe (openspec pad-recording-ui task 3.5c).

The menu's Saves page and the bug-report bundle re-sign a saves zip made
under other console keys by these recipes (toolkit src/enhance/saves_sign.c,
the C port of importer.resign). The game reads them only from beside its
exe, never from a zip, so the CLI writes the file into the build dir after
each build and into every package's payload.
"""

import os

NAME = "saves-signing.toml"
FORMAT = 1  # saves_sign.h SAVES_SIGN_FORMAT


def render(saves):
    """The file's text for a validated [saves] table, or None when the game
    has no [saves] (the runtime then skips every signed save under a keys
    mismatch, as for a game whose signing is not known). LF only."""
    if not saves:
        return None
    out = [
        "# Written by xbr from game.toml [saves]; the game reads it beside its",
        "# executable to re-sign imported saves. Do not edit: rebuild instead.",
        "format = %d" % FORMAT,
    ]
    signing = saves.get("signing", "")
    if signing:
        out.append('signing = "%s"' % signing)
    for r in saves.get("signed", []):
        out += [
            "",
            "[[signed]]",
            'glob = "%s"' % r["glob"],
            "size = %d" % r["size"],
            "data = [%d, %d]" % (r["data"][0], r["data"][1]),
            "digest = %d" % r["digest"],
            'key = "%s"' % r["key"],
        ]
    return "\n".join(out) + "\n"


def write(saves, folder):
    """Write the file into folder, or remove a stale one when the game has
    no [saves]. Returns the path written, or None."""
    path = os.path.join(folder, NAME)
    text = render(saves)
    if text is None:
        if os.path.isfile(path):
            os.remove(path)
        return None
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path
