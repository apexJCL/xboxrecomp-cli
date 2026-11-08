"""pad-setups/: a game repo's config/pad-setups/*.pad beside the exe
(openspec pad-recording-ui task 3.3b).

A setup is a pad recording the game repo ships (open the debug menu, pick
a stage) that the Recordings page plays before a player's recording. The
runtime reads them from <exe dir>/pad-setups/ (Contents/Resources on macOS,
where the payload goes) and trusts their !<action> steps, so only the
repo's own files go there: the build dir gets them after each build and
every package's payload at staging. They hold button presses, never game
data, and the public export publishes them.
"""

import os
import shutil

from .host import CliError

NAME = "pad-setups"
SOURCE = os.path.join("config", NAME)
# pad_script.h PAD_FILE_MAX: the runtime refuses a larger file.
FILE_MAX = 4 << 20


def sources(root):
    """The repo's setup files, sorted: regular *.pad files of
    config/pad-setups/ (one level, no links). [] without the folder."""
    src = os.path.join(root, SOURCE)
    if not os.path.isdir(src):
        return []
    out = []
    for name in sorted(os.listdir(src)):
        path = os.path.join(src, name)
        if name.startswith(".") or not name.lower().endswith(".pad"):
            continue
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        out.append(path)
    return out


def stage(root, folder):
    """Copy the repo's setups into folder/pad-setups/ with LF line ends,
    replacing what an earlier build left there; with none the folder is
    removed. A file over the runtime's cap stops the build, since the game
    would refuse it at Play. Returns the count staged."""
    dest = os.path.join(folder, NAME)
    files = sources(root)
    if os.path.isdir(dest) and not os.path.islink(dest):
        shutil.rmtree(dest)
    elif os.path.lexists(dest):
        os.remove(dest)
    if not files:
        return 0
    os.makedirs(dest)
    for path in files:
        if os.path.getsize(path) > FILE_MAX:
            raise CliError("%s: over %d MB, the game would refuse it" % (path, FILE_MAX >> 20))
        with open(path, "rb") as f:
            data = f.read().replace(b"\r\n", b"\n")
        with open(os.path.join(dest, os.path.basename(path)), "wb") as f:
            f.write(data)
    return len(files)
