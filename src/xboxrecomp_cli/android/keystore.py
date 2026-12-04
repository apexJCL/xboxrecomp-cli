"""The debug keystore every Android build of every game is signed with
(the Android port spec, D7): ~/.android/debug.keystore, Android's standard
debug location, made with the JDK's keytool when missing. One per user,
never in a repo or a worktree: with one signing key an `adb install -r`
from any tree updates the installed app in place, and an update never
needs an uninstall, which would delete the app's files (the game files and
saves under Android/data/<package>/)."""

import os
import subprocess

from .. import host
from ..host import CliError
from . import sdk

ALIAS = "androiddebugkey"
PASSWORD = "android"  # Android's documented debug-key password, not a secret
DNAME = "CN=Android Debug,O=Android,C=US"


def path(env=None):
    env = os.environ if env is None else env
    return os.path.join(
        env.get("ANDROID_USER_HOME") or os.path.expanduser("~/.android"), "debug.keystore"
    )


def inside(p, root):
    """Whether p is inside root (a repo or worktree must never hold it)."""
    p, root = os.path.realpath(p), os.path.realpath(root)
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def keytool_cmd(java_home, p):
    return [
        os.path.join(java_home, "bin", sdk.exe("keytool")),
        "-genkeypair",
        "-keystore",
        p,
        "-storetype",
        "PKCS12",
        "-storepass",
        PASSWORD,
        "-keypass",
        PASSWORD,
        "-alias",
        ALIAS,
        "-keyalg",
        "RSA",
        "-keysize",
        "2048",
        "-validity",
        "10000",
        "-dname",
        DNAME,
    ]


def ensure(java_home, game_root=None, env=None, run=subprocess.run):
    """The keystore's path, made when missing. Refuses a path inside the
    game's tree."""
    p = path(env)
    root = game_root or host.g().root
    if inside(p, root):
        raise CliError(
            "the debug keystore %s would be inside %s: set ANDROID_USER_HOME "
            "outside the game's tree" % (p, root)
        )
    if os.path.isfile(p):
        host.say("debug keystore: %s (kept)" % p)
        return p
    os.makedirs(os.path.dirname(p), exist_ok=True)
    r = run(keytool_cmd(java_home, p), capture_output=True, text=True, errors="replace")
    if r.returncode != 0 or not os.path.isfile(p):
        raise CliError("keytool could not make %s: %s" % (p, (r.stderr or "").strip()))
    os.chmod(p, 0o600)
    host.say("debug keystore: %s (made now)" % p)
    return p
