"""setup --android: the dsp56300 JIT for aarch64-linux-android (the Android
port spec, D8). The crate's release has no Android archive, so this builds
the pinned source tag with the pinned Rust toolchain (rustup, user space)
and packs it in the release's layout, which the toolkit's dsp56300.cmake
then takes by path and sha256 (XBOXRECOMP_DSP56300_ARCHIVE and
XBOXRECOMP_DSP56300_SHA256). A failure is never an error: the APU's stub
mix plays, and the build says so."""

import hashlib
import os
import re
import shutil
import subprocess
import tarfile

from .. import fetch, host
from ..host import CliError
from . import sdk

RUSTUP = os.path.join("~", ".cargo", "bin", "rustup")


def archive_name(pins):
    return "dsp56300-%s-%s" % (pins["dsp56300_src"]["version"], pins["rust"]["target"])


def archive_path(pins, root=None):
    return os.path.join(root or host.g().third_party, "dsp56300", archive_name(pins) + ".tar.gz")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def archive(pins, root=None):
    """(path, sha256) of the built archive, or (None, None). The sha256 is
    the one recorded beside it when it was packed."""
    p = archive_path(pins, root)
    sha = host.read_text(p + ".sha256")
    if not os.path.isfile(p) or not sha:
        return None, None
    return p, sha.split()[0]


def stamp_text(pins):
    s = pins["dsp56300_src"]
    return "%s %s %s %s\n" % (
        s["version"],
        s["sha256"],
        pins["rust"]["toolchain"],
        pins["ndk"]["revision"],
    )


def cargo_env(sdk_root, pins, env=None):
    """The NDK's clang as the target's linker and C compiler (the FFI crate's
    build script compiles a C example with cc); the archiver beside it."""
    e = dict(os.environ if env is None else env)
    clang = sdk.ndk_clang(sdk_root, pins)
    tgt = pins["rust"]["target"]
    e["CARGO_TARGET_%s_LINKER" % tgt.upper().replace("-", "_")] = clang
    e["CC_%s" % tgt.replace("-", "_")] = clang
    e["AR_%s" % tgt.replace("-", "_")] = os.path.join(os.path.dirname(clang), "llvm-ar")
    # The workspace's rust-toolchain.toml names its own channel; the pin wins.
    e["RUSTUP_TOOLCHAIN"] = pins["rust"]["toolchain"]
    return e


def cargo_build_cmd(cargo, pins):
    """cargo rustc on the FFI crate's library: the same build as cargo build,
    with rustc arguments after a "--"."""
    return [
        cargo,
        "rustc",
        "--lib",
        "--release",
        "--locked",
        "--target",
        pins["rust"]["target"],
        "-p",
        pins["dsp56300_src"]["crate"],
    ]


NATIVE_LIBS = re.compile(r"native-static-libs:\s*(.*)$", re.M)


def native_libs(text):
    """rustc's --print native-static-libs note, as -l flags, or ""."""
    m = NATIVE_LIBS.search(text or "")
    return m.group(1).strip() if m else ""


def _rustup(env=None):
    p = os.path.expanduser(RUSTUP)
    return p if os.path.isfile(p) else shutil.which("rustup")


def build_dsp(pins, sdk_root, force=False, env=None):
    """Build and pack the archive unless one from this pin is in place.
    Returns (path, sha256), or (None, reason) when it could not be built."""
    path, sha = archive(pins)
    stamp = archive_path(pins) + ".stamp"
    if path and not force and host.read_text(stamp) == stamp_text(pins).strip():
        host.say("dsp56300 for %s: already built (%s)" % (pins["rust"]["target"], path))
        return path, sha
    rustup = _rustup(env)
    if not rustup:
        return None, (
            "no rustup: install it in user space from https://rustup.rs (rustup-init), "
            "then setup --android again; the APU plays the stub mix until then"
        )
    tc, tgt = pins["rust"]["toolchain"], pins["rust"]["target"]
    try:
        host.run([rustup, "toolchain", "install", tc, "--profile", "minimal"])
        host.run([rustup, "target", "add", tgt, "--toolchain", tc])
    except CliError as e:
        return None, "rustup could not install %s for %s: %s" % (tc, tgt, e)
    cargo = os.path.join(os.path.dirname(rustup), "cargo")
    work = os.path.join(host.g().third_party, "dsp56300-android-build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    s = pins["dsp56300_src"]
    arc = os.path.join(work, "src.tar.gz")
    fetch.download(s["url"], arc, s["sha256"], s.get("size"))
    src = os.path.join(work, "src")
    fetch.extract(arc, src)
    e = cargo_env(sdk_root, pins, env)
    e["CARGO_TARGET_DIR"] = os.path.join(work, "target")
    # One build that also prints the system libraries the staticlib needs
    # (rustc says so only when asked, and only for the crate it compiles).
    pr = subprocess.run(
        cargo_build_cmd(cargo, pins) + ["--", "--print", "native-static-libs"],
        cwd=src,
        env=e,
        capture_output=True,
        text=True,
    )
    if pr.returncode != 0:
        tail = "\n".join((pr.stderr or "").strip().splitlines()[-15:])
        return None, "cargo build for %s failed (exit %d):\n%s" % (tgt, pr.returncode, tail)
    lib = os.path.join(work, "target", tgt, "release", "libdsp56300_emu_ffi.a")
    if not os.path.isfile(lib):
        return None, "cargo built no %s" % lib
    libs = native_libs(pr.stderr + pr.stdout)
    if not libs:
        return None, "rustc gave no native-static-libs for %s" % tgt
    name = archive_name(pins)
    stage = os.path.join(work, name)
    os.makedirs(os.path.join(stage, "lib"))
    os.makedirs(os.path.join(stage, "include"))
    shutil.copy2(lib, os.path.join(stage, "lib"))
    shutil.copy2(
        os.path.join(src, "crates", "emu-ffi", "include", "dsp56300.h"),
        os.path.join(stage, "include"),
    )
    shutil.copy2(os.path.join(src, "LICENSE"), stage)
    with open(os.path.join(stage, "native-static-libs.txt"), "w", encoding="utf-8") as f:
        f.write(libs + "\n")
    out = archive_path(pins)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with tarfile.open(out + ".part", "w:gz") as t:
        t.add(stage, arcname=name)
    os.replace(out + ".part", out)
    sha = sha256_of(out)
    with open(out + ".sha256", "w", encoding="utf-8") as f:
        f.write("%s  %s\n" % (sha, os.path.basename(out)))
    with open(stamp, "w", encoding="utf-8") as f:
        f.write(stamp_text(pins))
    shutil.rmtree(work, ignore_errors=True)
    host.say("dsp56300 %s for %s -> %s (%s)" % (s["version"], tgt, out, libs))
    return out, sha
