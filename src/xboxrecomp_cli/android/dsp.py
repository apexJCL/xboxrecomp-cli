"""setup --android: the dsp56300 JIT for aarch64-linux-android (the Android
port spec, D8). The crate's release has no Android archive, so this builds
the pinned source tag with the pinned Rust toolchain (rustup, user space;
fetched by its pinned rustup-init when the host has none,
android-build-anywhere D5) and packs it in the release's layout, which the toolkit's dsp56300.cmake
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


def toolchain(pins, key=None):
    """The Rust toolchain to install and build with. On Windows it names
    the GNU host (1.99.1-x86_64-pc-windows-gnu): a rustup the player had
    with the MSVC host as default would otherwise pick the MSVC toolchain,
    whose build scripts need Visual Studio's linker, and the DSP dropped
    out with a warning."""
    key = key or sdk.host_key()
    tc = pins["rust"]["toolchain"]
    if key.startswith("windows-"):
        return "%s-%s" % (tc, pins["rustup"]["hosts"][key]["triple"])
    return tc


def cargo_env(sdk_root, pins, env=None, key=None):
    """The NDK's clang as the target's linker and C compiler (the FFI crate's
    build script compiles a C example with cc), given its --target, and the
    archiver beside it: the compiler itself on every host, never the
    per-API wrapper script (a .cmd on Windows; D5)."""
    e = dict(os.environ if env is None else env)
    clang = sdk.ndk_clang(sdk_root, pins, key)
    target = sdk.clang_target(pins)
    tgt = pins["rust"]["target"]
    up, low = tgt.upper().replace("-", "_"), tgt.replace("-", "_")
    e["CARGO_TARGET_%s_LINKER" % up] = clang
    e["CARGO_TARGET_%s_RUSTFLAGS" % up] = "-C link-arg=" + target
    e["CC_%s" % low] = clang
    e["CFLAGS_%s" % low] = target
    os_name = (key or sdk.host_key()).split("-")[0]
    e["AR_%s" % low] = os.path.join(os.path.dirname(clang), sdk.exe("llvm-ar", os_name))
    # The workspace's rust-toolchain.toml names its own channel; the pin wins.
    e["RUSTUP_TOOLCHAIN"] = toolchain(pins, key)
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


def cargo_home(env=None):
    env = os.environ if env is None else env
    return env.get("CARGO_HOME") or os.path.expanduser(os.path.join("~", ".cargo"))


def find_rustup(env=None):
    """rustup in CARGO_HOME (the wizard's tools folder sets it), then
    ~/.cargo, then PATH; None when there is none."""
    for d in (cargo_home(env), os.path.expanduser(os.path.dirname(os.path.dirname(RUSTUP)))):
        p = os.path.join(d, "bin", sdk.exe("rustup"))
        if os.path.isfile(p):
            return p
    return shutil.which("rustup")


def rustup_init_cmd(exe_path, triple):
    """rustup-init with no prompt, no PATH or profile edits and no
    toolchain yet (the pinned one is installed next)."""
    return [
        exe_path,
        "-y",
        "--no-modify-path",
        "--profile",
        "minimal",
        "--default-toolchain",
        "none",
        "--default-host",
        triple,
    ]


def install_rustup(pins, work, env=None):
    """The pinned rustup-init for this host, run into CARGO_HOME and
    RUSTUP_HOME (user space). On Windows the GNU host: its toolchain
    carries its own MinGW linker for build scripts, so no Visual Studio
    (D5). Returns rustup's path."""
    pin = sdk.host_pin(pins, "rustup")
    os.makedirs(work, exist_ok=True)
    init = os.path.join(work, sdk.exe("rustup-init"))
    host.say("rustup %s: %s" % (pins["rustup"]["version"], pin["url"]))
    fetch.download(pin["url"], init, pin["sha256"], pin.get("size"))
    os.chmod(init, 0o755)
    host.run(rustup_init_cmd(init, pin["triple"]), env=dict(os.environ if env is None else env))
    os.remove(init)
    p = find_rustup(env)
    if not p:
        raise CliError("rustup-init ran but no rustup is in %s" % cargo_home(env))
    return p


def _rustup(env=None):
    return find_rustup(env)


def host_dlltool_dir(clang, work, os_name=None):
    """On Windows, a folder holding dlltool.exe for cargo's PATH, else
    None. The host build scripts and proc macros link for
    x86_64-pc-windows-gnu, and windows-sys's raw-dylib imports make rustc
    run dlltool.exe from PATH. rustup puts none there, and the GNU one in
    the toolchain's self-contained folder needs an assembler it does not
    ship (the PC run: "program not found", then "CreateProcess"). The
    NDK's llvm-dlltool writes the import library itself; LLVM's tools
    take their mode from their file name, so a copy named dlltool.exe."""
    if (os_name or host.host_os()) != "windows":
        return None
    src = os.path.join(os.path.dirname(clang), "llvm-dlltool.exe")
    if not os.path.isfile(src):
        return None
    d = os.path.join(work, "host-bin")
    os.makedirs(d, exist_ok=True)
    shutil.copyfile(src, os.path.join(d, "dlltool.exe"))
    return d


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
        try:
            rustup = install_rustup(pins, os.path.join(host.g().third_party, "rustup-init"), env)
        except CliError as e:
            return None, "rustup could not be installed: %s" % e
    tc, tgt = toolchain(pins), pins["rust"]["target"]
    try:
        host.run([rustup, "toolchain", "install", tc, "--profile", "minimal"])
        host.run([rustup, "target", "add", tgt, "--toolchain", tc])
    except CliError as e:
        return None, "rustup could not install %s for %s: %s" % (tc, tgt, e)
    cargo = os.path.join(os.path.dirname(rustup), sdk.exe("cargo"))
    work = os.path.join(host.g().third_party, "dsp56300-android-build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    s = pins["dsp56300_src"]
    arc = os.path.join(work, "src.tar.gz")
    fetch.download(s["url"], arc, s["sha256"], s.get("size"))
    src = os.path.join(work, "src")
    fetch.extract(arc, src)
    e = cargo_env(sdk_root, pins, env)
    tools = host_dlltool_dir(e["CC_%s" % tgt.replace("-", "_")], work)
    if tools:
        e["PATH"] = tools + os.pathsep + e.get("PATH", "")
    e["CARGO_TARGET_DIR"] = os.path.join(work, "target")
    # One build that also prints the system libraries the staticlib needs
    # (rustc says so only when asked, and only for the crate it compiles).
    pr = subprocess.run(
        cargo_build_cmd(cargo, pins) + ["--", "--print", "native-static-libs"],
        cwd=src,
        env=e,
        capture_output=True,
        text=True,
        errors="replace",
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
