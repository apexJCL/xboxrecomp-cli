"""The linux target's build inputs: the Steam Linux Runtime 3.0 (sniper)
sysroot and the pinned libvkd3d-shader, both made by the toolkit's
tools/linux scripts through `docker build --output` (no bind mounts), once
per pin, into third_party/.

The game is cross-built with the pinned llvm-mingw's clang and lld against
the sysroot (tools/linux/sniper-clang.cmake), the toolkit's design D4
alternative to a build under amd64 emulation in the SDK image (over 50
minutes on Apple Silicon against a few on the host). The binary links
sniper's glibc 2.31 and libgcc, as the SDK's gcc would, so it runs on the
Steam Deck's host and in the sniper runtime alike."""

import os
import re
import shutil
import subprocess

from . import host, toolkit
from .host import CliError

# The SDK image digest the toolkit's Dockerfile.sysroot pins; the sysroot's
# stamp holds it, so a moved pin makes a new sysroot instead of reusing one
# made from another image.
SYSROOT_FROM = re.compile(r"^FROM (\S+@sha256:([0-9a-f]{64}))", re.M)
VKD3D_VERSION = re.compile(r"^set\(XBOXRECOMP_VKD3D_SHADER_VERSION ([^)]+)\)$", re.M)
VKD3D_SHA256 = re.compile(r"^set\(XBOXRECOMP_VKD3D_SHADER_SHA256\n\s*([0-9a-f]{64})\)$", re.M)
STAMP = ".xbr-sysroot"


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def sysroot_pin(tk=None):
    """(image, digest) from the toolkit's Dockerfile.sysroot, or None for a
    toolkit without the linux tools."""
    text = _read(os.path.join(tk or toolkit.toolkit_dir(), "tools", "linux", "Dockerfile.sysroot"))
    m = SYSROOT_FROM.search(text or "")
    return (m.group(1), m.group(2)) if m else None


def vkd3d_pin(tk=None):
    """(version, sha256) from the toolkit's cmake/vkd3d_shader.cmake, or None."""
    text = _read(os.path.join(tk or toolkit.toolkit_dir(), "cmake", "vkd3d_shader.cmake")) or ""
    v, s = VKD3D_VERSION.search(text), VKD3D_SHA256.search(text)
    return (v.group(1), s.group(1)) if v and s else None


def sysroot_ok(path):
    """A sysroot the toolchain file takes: headers, glibc and the gcc the
    crt objects and libgcc come from."""
    return all(
        os.path.exists(os.path.join(path, *p.split("/")))
        for p in ("usr/include/stdio.h", "usr/lib/x86_64-linux-gnu/libc.so", "GCC_VERSIONS")
    )


def _no_toolkit(tk):
    """A CliError for a toolkit folder that does not exist (a worktree
    with no sibling checkout), or None."""
    tk = tk or toolkit.toolkit_dir()
    if not os.path.isdir(tk):
        return CliError("no toolkit at %s: set XBOXRECOMP_DIR to the toolkit checkout" % tk)
    return None


def sysroot_dir(env=None, tk=None):
    """SNIPER_SYSROOT (a sysroot made elsewhere, taken as is), else
    third_party/sysroot-sniper-<digest's first 12>."""
    env = os.environ if env is None else env
    if env.get("SNIPER_SYSROOT"):
        return env["SNIPER_SYSROOT"]
    pin = sysroot_pin(tk)
    if not pin:
        raise _no_toolkit(tk) or CliError(
            "the toolkit at %s has no tools/linux/Dockerfile.sysroot: the linux target needs "
            "a toolkit with the dxvk-native build" % (tk or toolkit.toolkit_dir())
        )
    return os.path.join(host.g().third_party, "sysroot-sniper-" + pin[1][:12])


def vkd3d_dir(env=None, tk=None):
    """XBOXRECOMP_VKD3D_SHADER_DIR, else third_party/vkd3d-<version>-sniper."""
    env = os.environ if env is None else env
    if env.get("XBOXRECOMP_VKD3D_SHADER_DIR"):
        return env["XBOXRECOMP_VKD3D_SHADER_DIR"]
    pin = vkd3d_pin(tk)
    if not pin:
        raise _no_toolkit(tk) or CliError(
            "the toolkit at %s has no vkd3d-shader pin (cmake/vkd3d_shader.cmake)"
            % (tk or toolkit.toolkit_dir())
        )
    return os.path.join(host.g().third_party, "vkd3d-%s-sniper" % pin[0])


def vkd3d_ok(path, tk=None):
    """The build matches the pin: its SOURCE file is the one vkd3d.sh
    writes, which the toolkit's configure checks too."""
    pin = vkd3d_pin(tk)
    have = _read(os.path.join(path, "SOURCE"))
    return bool(pin and have and have.strip() == "vkd3d %s\nsha256 %s" % pin)


def docker_status(run=subprocess.run):
    """None when docker is on PATH and its daemon answers, else why not."""
    exe = shutil.which("docker")
    if not exe:
        return "docker is not installed (Docker Desktop, OrbStack or colima)"
    try:
        r = run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return "docker does not answer"
    return None if r.returncode == 0 else "docker's daemon is not running"


def ensure(tk, env=None):
    """(sysroot, vkd3d dir): made now when missing, which needs docker. A
    SNIPER_SYSROOT or XBOXRECOMP_VKD3D_SHADER_DIR given is checked, never
    rebuilt."""
    env = os.environ if env is None else env
    root, vk = sysroot_dir(env, tk), vkd3d_dir(env, tk)
    if not sysroot_ok(root):
        if env.get("SNIPER_SYSROOT"):
            raise CliError(
                "SNIPER_SYSROOT=%s is not a sniper sysroot (tools/linux/sysroot.sh)" % root
            )
        _need_docker()
        host.say("linux: exporting the sniper sysroot to %s (once per image pin)" % root)
        partial = root + ".partial"
        shutil.rmtree(partial, ignore_errors=True)
        host.run(["sh", os.path.join(tk, "tools", "linux", "sysroot.sh"), partial])
        with open(os.path.join(partial, STAMP), "w", encoding="utf-8") as f:
            f.write("%s\n" % sysroot_pin(tk)[0])
        os.replace(partial, root)
    if not vkd3d_ok(vk, tk):
        if env.get("XBOXRECOMP_VKD3D_SHADER_DIR"):
            raise CliError(
                "XBOXRECOMP_VKD3D_SHADER_DIR=%s does not hold the pinned vkd3d %s "
                "(tools/linux/vkd3d.sh)" % (vk, (vkd3d_pin(tk) or ("?",))[0])
            )
        _need_docker()
        host.say("linux: building libvkd3d-shader into %s (once per pin)" % vk)
        host.run(["sh", os.path.join(tk, "tools", "linux", "vkd3d.sh"), vk])
    return root, vk


def _need_docker():
    why = docker_status()
    if why:
        raise CliError("the linux target makes its sysroot and vkd3d-shader in docker: " + why)


def cmake_args(tk, mingw_root, env=None):
    """The configure arguments of a linux build."""
    root, vk = ensure(tk, env)
    return [
        "-DCMAKE_TOOLCHAIN_FILE=" + toolchain_file(tk),
        "-DSNIPER_SYSROOT=" + root,
        "-DSNIPER_LLVM=" + os.path.join(mingw_root, "bin"),
        "-DXBOXRECOMP_DXVK_NATIVE=ON",
        "-DXBOXRECOMP_VKD3D_SHADER_DIR=" + vk,
        # Shared by every tree of the game, like the dsp56300 cache.
        "-DXBOXRECOMP_DXVK_NATIVE_CACHE=" + os.path.join(host.g().third_party, "dxvk-native"),
        # The bundle's lib/ beside the exe: DXVK, vkd3d-shader and the
        # libraries the Deck's host lacks (package/linux.py).
        "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
        "-DCMAKE_INSTALL_RPATH=$ORIGIN/lib",
    ]


def toolchain_file(tk):
    return os.path.join(tk, "tools", "linux", "sniper-clang.cmake")


def doctor_lines(tk, env=None):
    """(lines, blocked reason or None) for the linux target."""
    env = os.environ if env is None else env
    lines, why = [], None
    try:
        root, vk = sysroot_dir(env, tk), vkd3d_dir(env, tk)
    except CliError as e:
        return ["linux:      " + str(e)], str(e)
    have_root, have_vk = sysroot_ok(root), vkd3d_ok(vk, tk)
    lines.append("sysroot:    %s (%s)" % (root, "ok" if have_root else "missing; made by build"))
    lines.append("vkd3d:      %s (%s)" % (vk, "ok" if have_vk else "missing; made by build"))
    if have_root and have_vk:
        # Docker only makes these two; once built, a build never needs it,
        # and `docker info` can take seconds on a stopped daemon.
        return lines, None
    d = docker_status()
    lines.append("docker:     %s" % (d or "ok"))
    if d:
        why = "the sniper sysroot and vkd3d-shader need docker: " + d
    return lines, why
