"""The linux target: the ELF reader and the bundle's licence check
(package/elfcheck.py), lib/ staging (package/linux.py), the tar, and the
build inputs (linux_sdk.py)."""

import os
import struct
import tarfile

import pytest

from xboxrecomp_cli import credits, linux_sdk, manifest
from xboxrecomp_cli.host import CliError
from xboxrecomp_cli.package import elfcheck, linux, steamos

BASE = 0x400000


def elf(
    path,
    needed=(),
    soname=None,
    runpath=None,
    rpath=None,
    machine=elfcheck.EM_X86_64,
    versions=None,
):
    """A minimal x86-64 ELF: one PT_LOAD over the whole file and a
    PT_DYNAMIC naming these strings, with a DT_VERNEED table of versions
    ({library: [version names]}) when given."""
    versions = versions or {}
    strs, offs = b"\0", {}
    names = [*needed, soname, runpath, rpath]
    for lib_, vers in versions.items():
        names += [lib_, *vers]
    for s in names:
        if s is not None and s not in offs:
            offs[s] = len(strs)
            strs += s.encode() + b"\0"
    strtab = 64 + 2 * 56
    vn_off = (strtab + len(strs) + 7) & ~7
    vn = b""
    for i, (lib_, vers) in enumerate(versions.items()):
        last = i == len(versions) - 1
        size = 16 + 16 * len(vers)
        vn += struct.pack("<HHIII", 1, len(vers), offs[lib_], 16, 0 if last else size)
        for j, v in enumerate(vers):
            vn += struct.pack("<IHHII", 0, 0, 2 + j, offs[v], 0 if j == len(vers) - 1 else 16)
    dyn_off = vn_off + len(vn)
    tags = [(elfcheck.DT_NEEDED, offs[n]) for n in needed]
    for tag, s in (
        (elfcheck.DT_SONAME, soname),
        (elfcheck.DT_RUNPATH, runpath),
        (elfcheck.DT_RPATH, rpath),
    ):
        if s is not None:
            tags.append((tag, offs[s]))
    if versions:
        tags += [(elfcheck.DT_VERNEED, BASE + vn_off), (elfcheck.DT_VERNEEDNUM, len(versions))]
    tags += [(elfcheck.DT_STRTAB, BASE + strtab), (elfcheck.DT_NULL, 0)]
    dyn = b"".join(struct.pack("<qQ", t, v) for t, v in tags)
    size = dyn_off + len(dyn)
    head = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9)
    head += struct.pack("<HHIQQQIHHHHHH", 3, machine, 1, 0, 64, 0, 0, 64, 56, 2, 64, 0, 0)
    ph = struct.pack("<IIQQQQQQ", elfcheck.PT_LOAD, 5, 0, BASE, BASE, size, size, 0x1000)
    ph += struct.pack(
        "<IIQQQQQQ", elfcheck.PT_DYNAMIC, 6, dyn_off, BASE + dyn_off, 0, len(dyn), len(dyn), 8
    )
    body = head + ph + strs
    body += bytes(vn_off - len(body)) + vn + dyn
    with open(path, "wb") as f:
        f.write(body)
    return path


def test_read_dynamic(tmp_path):
    p = elf(tmp_path / "a", ["libc.so.6", "libfoo.so.1"], soname="liba.so.1", runpath="$ORIGIN")
    d = elfcheck.read_dynamic(p)
    assert d == {
        "needed": ["libc.so.6", "libfoo.so.1"],
        "soname": "liba.so.1",
        "rpath": None,
        "runpath": "$ORIGIN",
        "versions": {},
    }


def test_read_dynamic_versions(tmp_path):
    vers = {"libc.so.6": ["GLIBC_2.2.5", "GLIBC_2.31"], "libm.so.6": ["GLIBC_2.29"]}
    p = elf(tmp_path / "a", ["libc.so.6", "libm.so.6"], versions=vers)
    assert elfcheck.read_dynamic(p)["versions"] == vers


@pytest.mark.parametrize(
    "version, bad",
    [
        ("GLIBC_2.2.5", None),
        ("GLIBC_2.31", None),
        ("GLIBC_PRIVATE", None),
        ("GLIBC_2.32", "newer than sniper's GLIBC_2.31"),
        ("GLIBC_2.34", "newer than sniper's GLIBC_2.31"),
        ("GLIBCXX_3.4.21", "libstdc++ is not shipped"),
        ("CXXABI_1.3", "libstdc++ is not shipped"),
    ],
)
def test_version_problems(version, bad):
    out = elfcheck.version_problems("x.so", {"libc.so.6": [version]})
    assert (out == []) if bad is None else (bad in out[0] and version in out[0])


def test_read_dynamic_refuses(tmp_path):
    (tmp_path / "t").write_text("text")
    with pytest.raises(elfcheck.ElfError, match="not an ELF"):
        elfcheck.read_dynamic(tmp_path / "t")
    with pytest.raises(elfcheck.ElfError, match="not x86-64"):
        elfcheck.read_dynamic(elf(tmp_path / "arm", machine=183))


@pytest.mark.parametrize("keep", [3, 20, 100, 130])
def test_read_dynamic_truncated(tmp_path, keep):
    """A cut file (headers, program headers or a string with no end) is an
    ElfError, never struct.error, IndexError or ValueError."""
    p = elf(tmp_path / "a", ["libc.so.6"], soname="liba.so.1")
    data = p.read_bytes()
    if keep == 130:
        # Whole, but DT_NEEDED's string starts past the end of the file
        # (data.index's ValueError).
        strs = len(b"\0libc.so.6\0liba.so.1\0")
        dyn_off = (64 + 2 * 56 + strs + 7) & ~7
        data = data[: dyn_off + 8] + struct.pack("<Q", 1 << 20) + data[dyn_off + 16 :]
    else:
        data = data[: keep if keep != 100 else 64 + 56 + 8]
    p.write_bytes(data)
    with pytest.raises(elfcheck.ElfError):
        elfcheck.read_dynamic(p)


def test_resolve_surfaces_a_corrupt_library(tmp_path):
    exe, cache = fake_build(tmp_path)
    dx = tmp_path / "dxvk" / "dxvk-native-3.1.1-steamrt-sniper" / "usr" / "lib"
    (dx / "libdxvk_d3d11.so.0.30101").write_bytes(b"\x7fELF\x02\x01\x01")
    with pytest.raises(CliError, match="linux: .*libdxvk_d3d11"):
        linux.resolve(str(exe), cache)


@pytest.mark.parametrize(
    "path, ok",
    [
        ("$ORIGIN", True),
        ("$ORIGIN/../lib:${ORIGIN}", True),
        ("$ORIGIN:/home/ci/build/lib", False),
        ("/home/ci/build/lib:$ORIGIN", False),
        ("/usr/lib", False),
    ],
)
def test_origin_only(path, ok):
    assert elfcheck.origin_only(path) == ok


def test_check_mixed_runpath(tmp_path):
    """$ORIGIN first does not excuse a build host's path after it."""
    root = payload(
        tmp_path,
        ["libc.so.6", "libdep.so.1", "libsub.so.2"],
        {"libdep.so.1": ["libsub.so.2"], "libsub.so.2": []},
    )
    elf(
        root / "lib" / "libsub.so.2",
        [],
        soname="libsub.so.2",
        runpath="$ORIGIN:/home/ci/build/lib",
    )
    out = "\n".join(elfcheck.check(str(root), "game", BUNDLED))
    assert "lib/libsub.so.2: RUNPATH $ORIGIN:/home/ci/build/lib names a build host's path" in out


@pytest.mark.parametrize(
    "licence, bad",
    [
        ("GPL-2.0-only", True),
        ("GPL-3.0-or-later", True),
        ("AGPL-3.0-only", True),
        ("GPL-3.0-or-later WITH GCC-exception-3.1", False),
        ("LGPL-2.1-or-later", False),
        ("GPL-2.0-only OR MIT", False),
        ("Apache-2.0 AND OpenSSL", False),
        ("Zlib", False),
    ],
)
def test_gpl_only(licence, bad):
    assert elfcheck.gpl_only(licence) is bad


BUNDLED = {
    "libdep.so.1": {"license": "Zlib", "file": "dep.txt"},
    "libsub.so.2": {"license": "MIT", "file": "sub.txt"},
}


def payload(
    tmp_path, exe_needed, libs=None, licences=("dep.txt", "sub.txt"), runpath="$ORIGIN/lib"
):
    root = tmp_path / "p"
    (root / "lib").mkdir(parents=True)
    (root / "LICENSES").mkdir()
    elf(root / "game", exe_needed, runpath=runpath)
    for name, needed in (libs or {}).items():
        elf(root / "lib" / name, needed, soname=name)
    for n in licences:
        (root / "LICENSES" / n).write_text(n)
    return root


def test_check_clean(tmp_path):
    # libsub is needed by the exe as well (as DXVK's d3d11 and dxgi are),
    # so the loader has it by soname when libdep asks for it.
    root = payload(
        tmp_path,
        ["libc.so.6", "libdep.so.1", "libsub.so.2"],
        {"libdep.so.1": ["libsub.so.2", "libm.so.6"], "libsub.so.2": ["libc.so.6"]},
    )
    assert elfcheck.check(str(root), "game", BUNDLED) == []


def test_check_bundled_dependency_unreachable(tmp_path):
    """The exe's RUNPATH does not serve its libraries' own needs."""
    root = payload(
        tmp_path,
        ["libc.so.6", "libdep.so.1"],
        {"libdep.so.1": ["libsub.so.2"], "libsub.so.2": ["libc.so.6"]},
    )
    out = "\n".join(elfcheck.check(str(root), "game", BUNDLED))
    assert "lib/libdep.so.1 needs libsub.so.2, which the loader cannot find" in out
    # With $ORIGIN in its own RUNPATH the library finds it.
    elf(root / "lib" / "libdep.so.1", ["libsub.so.2"], soname="libdep.so.1", runpath="$ORIGIN")
    assert elfcheck.check(str(root), "game", BUNDLED) == []


def test_check_plugin(tmp_path):
    """A .so at the top (librashader.so, dlopened beside the exe) gets the
    library checks: its needs are host or bundled, a bundled one is
    reachable, and its symbol versions stay within sniper's."""
    root = payload(tmp_path, ["libc.so.6", "libdep.so.1"], {"libdep.so.1": []})
    plugin = root / "librashader.so"
    elf(plugin, ["libc.so.6", "libdep.so.1"], versions={"libc.so.6": ["GLIBC_2.31"]})
    assert elfcheck.check(str(root), "game", BUNDLED) == []
    elf(
        plugin,
        ["libc.so.6", "libsub.so.2", "libstdc++.so.6", "libdep.so.1"],
        versions={"libc.so.6": ["GLIBC_2.34"], "libstdc++.so.6": ["GLIBCXX_3.4.29"]},
        runpath="/opt/build",
    )
    out = "\n".join(elfcheck.check(str(root), "game", BUNDLED))
    assert "librashader.so needs libstdc++.so.6, which is neither a host library" in out
    assert "librashader.so needs libsub.so.2, which the loader cannot find in lib/" in out
    assert "librashader.so needs GLIBC_2.34 from libc.so.6, newer than sniper's" in out
    assert "librashader.so needs GLIBCXX_3.4.29" in out
    assert "librashader.so: RUNPATH /opt/build names a build host's path" in out
    # libsub shipped and reachable through the plugin's own $ORIGIN/lib.
    elf(plugin, ["libsub.so.2"], runpath="$ORIGIN/lib")
    elf(root / "lib" / "libsub.so.2", ["libc.so.6"], soname="libsub.so.2")
    assert elfcheck.check(str(root), "game", BUNDLED) == []


def test_check_versions_of_exe_and_libraries(tmp_path):
    root = payload(tmp_path, ["libc.so.6", "libdep.so.1"], {"libdep.so.1": []})
    elf(
        root / "game",
        ["libc.so.6", "libdep.so.1"],
        runpath="$ORIGIN/lib",
        versions={"libc.so.6": ["GLIBC_2.32"]},
    )
    elf(
        root / "lib" / "libdep.so.1",
        [],
        soname="libdep.so.1",
        versions={"libc.so.6": ["GLIBC_2.35"]},
    )
    out = "\n".join(elfcheck.check(str(root), "game", BUNDLED))
    assert "game needs GLIBC_2.32 from libc.so.6" in out
    assert "lib/libdep.so.1 needs GLIBC_2.35 from libc.so.6" in out


def test_check_problems(tmp_path):
    root = payload(
        tmp_path,
        ["libc.so.6", "libdep.so.1", "libmystery.so.3", "libgone.so.1"],
        {"libdep.so.1": [], "libextra.so.1": []},
        licences=(),
        runpath="/Users/me/build/lib",
    )
    bundled = dict(BUNDLED, **{"libgone.so.1": {"license": "MIT", "file": "g.txt"}})
    out = "\n".join(elfcheck.check(str(root), "game", bundled))
    assert "RUNPATH is '/Users/me/build/lib'" in out
    assert "libmystery.so.3, which is neither a host library" in out
    assert "libgone.so.1, missing from lib/" in out
    assert "lib/libextra.so.1: not in linux.BUNDLED" in out
    assert "lib/libdep.so.1: its licence LICENSES/dep.txt is not staged" in out


def test_check_gpl_only(tmp_path):
    root = payload(tmp_path, ["libreadline.so.8", "libdep.so.1"], {"libdep.so.1": []})
    host = dict(elfcheck.HOST, **{"libreadline.so.8": "GPL-3.0-or-later"})
    bundled = {"libdep.so.1": {"license": "GPL-2.0-only", "file": "dep.txt"}}
    out = "\n".join(elfcheck.check(str(root), "game", bundled, host=host))
    assert "libreadline.so.8, GPL-3.0-or-later: GPL-only" in out
    assert "lib/libdep.so.1: GPL-2.0-only is GPL-only" in out


def test_bundled_table_is_licensed():
    """Every library the bundle may ship has its licence file in the CLI,
    a credits.py entry, and no GPL-only licence; every host library has a
    licence on record."""
    names = {c["name"] for c in credits.THIRD_PARTY}
    for so, info in linux.BUNDLED.items():
        assert os.path.isfile(os.path.join(linux.LICENCES, info["file"])), so
        assert info["credit"] in names, so
        assert info["from"] in ("dxvk", "vkd3d", "sysroot"), so
        assert not elfcheck.gpl_only(info["license"]), so
        assert manifest.SPDX_RE.match(info["license"]), so
    assert not any(elfcheck.gpl_only(v) for v in elfcheck.HOST.values())
    assert not set(linux.BUNDLED) & set(elfcheck.HOST)


def fake_build(tmp_path):
    """A CMakeCache's view of a linux build and the libraries it names,
    as symlinks to versioned files, as the real trees have them."""
    dx = tmp_path / "dxvk" / "dxvk-native-3.1.1-steamrt-sniper" / "usr" / "lib"
    vk = tmp_path / "vkd3d"
    sr = tmp_path / "sysroot" / "usr" / "lib" / "x86_64-linux-gnu"
    for d in (dx, vk / "lib", sr):
        d.mkdir(parents=True)
    elf(dx / "libdxvk_d3d11.so.0.30101", ["libdxvk_dxgi.so.0", "libc.so.6"], "libdxvk_d3d11.so.0")
    elf(dx / "libdxvk_dxgi.so.0.30101", ["libc.so.6"], "libdxvk_dxgi.so.0")
    os.symlink("libdxvk_d3d11.so.0.30101", dx / "libdxvk_d3d11.so.0")
    os.symlink("libdxvk_dxgi.so.0.30101", dx / "libdxvk_dxgi.so.0")
    elf(vk / "lib" / "libvkd3d-shader.so.1.19.0", ["libm.so.6"], "libvkd3d-shader.so.1")
    os.symlink("libvkd3d-shader.so.1.19.0", vk / "lib" / "libvkd3d-shader.so.1")
    (vk / "SOURCE").write_text("vkd3d 2.1\nsha256 %s\n" % ("ab" * 32))
    elf(sr / "libcrypto.so.1.1", ["libdl.so.2"], "libcrypto.so.1.1")
    cache = {
        "XBOXRECOMP_DXVK_NATIVE_CACHE": str(tmp_path / "dxvk"),
        "XBOXRECOMP_VKD3D_SHADER_DIR": str(vk),
        "SNIPER_SYSROOT": str(tmp_path / "sysroot"),
    }
    exe = elf(
        tmp_path / "game",
        ["libdxvk_d3d11.so.0", "libvkd3d-shader.so.1", "libcrypto.so.1.1", "libc.so.6"],
        runpath="$ORIGIN/lib",
    )
    return exe, cache


def test_resolve_follows_needs(tmp_path):
    exe, cache = fake_build(tmp_path)
    got = linux.resolve(str(exe), cache)
    assert [n for n, _ in got] == [
        "libdxvk_d3d11.so.0",
        "libvkd3d-shader.so.1",
        "libcrypto.so.1.1",
        "libdxvk_dxgi.so.0",
    ]
    # The versioned file, not the link: the payload holds no symlinks.
    assert dict(got)["libdxvk_d3d11.so.0"].endswith("libdxvk_d3d11.so.0.30101")


def test_resolve_names_a_missing_library(tmp_path):
    exe, cache = fake_build(tmp_path)
    os.remove(tmp_path / "sysroot" / "usr" / "lib" / "x86_64-linux-gnu" / "libcrypto.so.1.1")
    with pytest.raises(CliError, match="libcrypto.so.1.1"):
        linux.resolve(str(exe), cache)


def test_stage_licences(tmp_path):
    exe, cache = fake_build(tmp_path)
    root = tmp_path / "p"
    (root / "LICENSES").mkdir(parents=True)
    libs = linux.resolve(str(exe), cache)
    with pytest.raises(CliError, match="LGPL-2.1.txt"):
        linux.stage_licences(str(root), libs, str(exe), cache)
    (root / "LICENSES" / linux.LGPL_TEXT).write_text("LGPL")
    linux.stage_licences(str(root), libs, str(exe), cache)
    got = sorted(os.listdir(root / "LICENSES"))
    assert got == sorted(
        [
            "BUNDLED-LIBRARIES.md",
            "LGPL-2.1.txt",
            "dxvk-copyright.txt",
            "openssl-1.1-copyright.txt",
            "vkd3d-copyright.txt",
        ]
    )
    md = (root / "LICENSES" / "BUNDLED-LIBRARIES.md").read_text()
    assert "https://dl.winehq.org/vkd3d/source/vkd3d-2.1.tar.xz (sha256 %s)" % ("ab" * 32) in md
    assert "lib/libdxvk_dxgi.so.0 (libdxvk_dxgi.so.0.30101) | DXVK | Zlib" in md


def test_linux_tar_modes(tmp_path):
    b = tmp_path / "payload"
    (b / "lib").mkdir(parents=True)
    for n in ("launch.sh", "game", "README.txt", "lib/libx.so.1"):
        (b / n).write_text(n)
    out = tmp_path / "dist"
    out.mkdir()
    dst = str(out / "Game-1-linux.tar")
    tar = steamos.wrap_steamos(
        str(b), "1", str(b / "game"), str(out), "Game-1-linux", dst=dst, execs={"launch.sh", "game"}
    )
    assert tar == dst
    with tarfile.open(tar) as t:
        ms = {m.name: m for m in t.getmembers()}
    assert ms["Game-1-linux/launch.sh"].mode == 0o755
    assert ms["Game-1-linux/game"].mode == 0o755
    assert ms["Game-1-linux/README.txt"].mode == 0o644
    assert ms["Game-1-linux/lib/libx.so.1"].mode == 0o644
    with open(tar, "rb") as f:
        first = f.read()
    steamos.wrap_steamos(
        str(b), "1", str(b / "game"), str(out), "Game-1-linux", dst=dst, execs={"launch.sh", "game"}
    )
    with open(tar, "rb") as f:
        assert f.read() == first


# ── linux_sdk: the pins and the configure arguments ──────────────────────


def fake_toolkit(tmp_path):
    tk = tmp_path / "tk"
    (tk / "tools" / "linux").mkdir(parents=True)
    (tk / "cmake").mkdir()
    (tk / "tools" / "linux" / "Dockerfile.sysroot").write_text(
        "# x\nFROM registry.example/sdk@sha256:%s AS sdk\nRUN true\n" % ("c" * 64)
    )
    (tk / "cmake" / "vkd3d_shader.cmake").write_text(
        "set(XBOXRECOMP_VKD3D_SHADER_VERSION 2.1)\nset(XBOXRECOMP_VKD3D_SHADER_SHA256\n"
        "    %s)\n" % ("ab" * 32)
    )
    return str(tk)


def test_pins(tmp_path):
    tk = fake_toolkit(tmp_path)
    assert linux_sdk.sysroot_pin(tk) == ("registry.example/sdk@sha256:" + "c" * 64, "c" * 64)
    assert linux_sdk.vkd3d_pin(tk) == ("2.1", "ab" * 32)
    assert linux_sdk.sysroot_pin(str(tmp_path)) is None


def test_vkd3d_ok(tmp_path):
    tk = fake_toolkit(tmp_path)
    exe, cache = fake_build(tmp_path)
    vk = cache["XBOXRECOMP_VKD3D_SHADER_DIR"]
    assert linux_sdk.vkd3d_ok(vk, tk)
    (tmp_path / "vkd3d" / "SOURCE").write_text("vkd3d 2.0\nsha256 %s\n" % ("ab" * 32))
    assert not linux_sdk.vkd3d_ok(vk, tk)


def test_given_dirs_are_checked_not_rebuilt(tmp_path):
    tk = fake_toolkit(tmp_path)
    env = {"SNIPER_SYSROOT": str(tmp_path / "nothing")}
    with pytest.raises(CliError, match="is not a sniper sysroot"):
        linux_sdk.ensure(tk, env)


def test_cmake_args(tmp_path, monkeypatch):
    tk = fake_toolkit(tmp_path)
    monkeypatch.setattr(linux_sdk, "ensure", lambda tk, env=None: ("/sr", "/vk"))
    args = linux_sdk.cmake_args(tk, "/mingw")
    assert "-DSNIPER_SYSROOT=/sr" in args and "-DXBOXRECOMP_VKD3D_SHADER_DIR=/vk" in args
    assert "-DSNIPER_LLVM=" + os.path.join("/mingw", "bin") in args
    assert "-DXBOXRECOMP_DXVK_NATIVE=ON" in args
    assert "-DCMAKE_INSTALL_RPATH=$ORIGIN/lib" in args
    assert any(a.endswith("sniper-clang.cmake") for a in args)


# ── stage_linux end to end, and the linux lines of incr, doctor, setup ───


def test_stage_linux_end_to_end(tmp_path):
    """The payload stage_linux makes passes elfcheck and check_staged: the
    exe and lib/ executable, launch.sh rendered with LF, the licences."""
    from xboxrecomp_cli import package
    from xboxrecomp_cli.package import plib

    exe, cache = fake_build(tmp_path)
    # As the real exe: dxgi needed directly, so d3d11 finds it by soname.
    elf(
        exe,
        [
            "libdxvk_d3d11.so.0",
            "libdxvk_dxgi.so.0",
            "libvkd3d-shader.so.1",
            "libcrypto.so.1.1",
            "libc.so.6",
        ],
        runpath="$ORIGIN/lib",
    )
    lib = plib()
    pay = tmp_path / "payload"
    (pay / "LICENSES").mkdir(parents=True)
    (pay / "LICENSES" / linux.LGPL_TEXT).write_text("LGPL")
    linux.stage_linux(str(pay), str(exe), cache, lib)
    name = linux.g().exe_name
    assert os.stat(pay / name).st_mode & 0o777 == 0o755
    assert sorted(os.listdir(pay / "lib")) == [
        "libcrypto.so.1.1",
        "libdxvk_d3d11.so.0",
        "libdxvk_dxgi.so.0",
        "libvkd3d-shader.so.1",
    ]
    sh = (pay / "launch.sh").read_bytes()
    assert b"\r\n" not in sh and b"@EXE@" not in sh
    assert ('exec "$HERE/%s"' % name).encode() in sh
    assert b'LD_LIBRARY_PATH="$HERE/lib' in sh
    assert "BUNDLED-LIBRARIES.md" in os.listdir(pay / "LICENSES")
    package.check_staged(str(pay), lib)


def test_stage_linux_refuses_without_vkd3d_source(tmp_path):
    exe, cache = fake_build(tmp_path)
    pay = tmp_path / "payload"
    (pay / "LICENSES").mkdir(parents=True)
    (pay / "LICENSES" / linux.LGPL_TEXT).write_text("LGPL")
    libs = linux.resolve(str(exe), cache)
    for text in (None, "vkd3d 2.1\n"):
        src = tmp_path / "vkd3d" / "SOURCE"
        if text is None:
            src.unlink(missing_ok=True)
        else:
            src.write_text(text)
        with pytest.raises(CliError, match="no valid SOURCE"):
            linux.stage_licences(str(pay), libs, str(exe), cache)


def test_stage_inputs_linux_surfaces_a_missing_library(tmp_path, monkeypatch):
    """The stage key reads lib/'s sources: a library gone from the build
    stops package with resolve's message, not a stale key."""
    from xboxrecomp_cli import package
    from xboxrecomp_cli.package import incr, plib

    exe, cache = fake_build(tmp_path)
    monkeypatch.setattr(package, "linux_cache", lambda: cache)
    got = incr.stage_inputs("linux", "1", False, None, "", plib(), "sha", exe=str(exe))
    assert set(got["libs"]) == {
        "libdxvk_d3d11.so.0",
        "libdxvk_dxgi.so.0",
        "libvkd3d-shader.so.1",
        "libcrypto.so.1.1",
    }
    os.remove(tmp_path / "sysroot" / "usr" / "lib" / "x86_64-linux-gnu" / "libcrypto.so.1.1")
    with pytest.raises(CliError, match="libcrypto.so.1.1"):
        incr.stage_inputs("linux", "1", False, None, "", plib(), "sha", exe=str(exe))


@pytest.fixture
def linux_game(monkeypatch):
    from xboxrecomp_cli import host

    m = host.g().m
    monkeypatch.setitem(m["build"], "targets", list(m["build"]["targets"]) + ["linux"])
    monkeypatch.setitem(m["package"], "targets", list(m["package"]["targets"]) + ["linux"])


@pytest.mark.parametrize("built", [True, False])
def test_doctor_lines_skip_docker_once_built(tmp_path, monkeypatch, built):
    tk = fake_toolkit(tmp_path)
    fake_build(tmp_path)
    sr = tmp_path / "sysroot"
    (sr / "usr" / "include").mkdir(parents=True)
    (sr / "usr" / "include" / "stdio.h").write_text("")
    (sr / "usr" / "lib" / "x86_64-linux-gnu" / "libc.so").write_text("")
    if built:
        (sr / "GCC_VERSIONS").write_text("12")
    env = {"SNIPER_SYSROOT": str(sr), "XBOXRECOMP_VKD3D_SHADER_DIR": str(tmp_path / "vkd3d")}
    calls = []
    monkeypatch.setattr(linux_sdk, "docker_status", lambda: calls.append(1) or "not running")
    lines, why = linux_sdk.doctor_lines(tk, env)
    if built:
        assert calls == [] and why is None
        assert not any(x.startswith("docker:") for x in lines)
    else:
        assert calls == [1] and "need docker: not running" in why
        assert "docker:     not running" in lines


def test_doctor_lines_name_a_missing_toolkit(tmp_path):
    lines, why = linux_sdk.doctor_lines(str(tmp_path / "nowhere"), {})
    assert "no toolkit at" in why and "XBOXRECOMP_DIR" in why


def test_doctor_report_linux(linux_game, monkeypatch):
    from xboxrecomp_cli import doctor, host

    monkeypatch.setattr(host, "host_os", lambda: "windows")
    _, targets, blocked = doctor.doctor_report()
    assert "linux" not in targets
    assert "macOS or Linux host" in blocked["linux"]

    monkeypatch.setattr(host, "host_os", lambda: "linux")
    monkeypatch.setattr(
        linux_sdk, "doctor_lines", lambda tk, env=None: (["sysroot:    /sr (ok)"], "why not")
    )
    lines, targets, blocked = doctor.doctor_report()
    assert "sysroot:    /sr (ok)" in lines
    assert blocked["linux"] == "why not"


def test_setup_host_blockers_linux(monkeypatch):
    from xboxrecomp_cli import host, setup

    monkeypatch.setattr(host, "host_os", lambda: "windows")
    got = setup.host_blockers("linux", importing=True)
    assert any("macOS or Linux host" in x for x in got)
    monkeypatch.setattr(host, "host_os", lambda: "macos")
    monkeypatch.setattr(linux_sdk, "doctor_lines", lambda tk, env=None: ([], "docker: down"))
    assert "docker: down" in setup.host_blockers("linux", importing=True)
    monkeypatch.setattr(linux_sdk, "doctor_lines", lambda tk, env=None: ([], None))
    assert setup.host_blockers("linux", importing=True) == []


def test_linux_bundle_refuses_without_librashader(tmp_path):
    """With the enhancements layer the README names librashader.so, so a
    build whose configure could not download it must not package; without
    the layer nothing reads it."""
    from xboxrecomp_cli import package

    exe = tmp_path / "bin" / "game"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    out = tmp_path / "payload"
    out.mkdir()
    with pytest.raises(CliError, match="no librashader.so beside"):
        package.stage_present_shaders(str(out), "linux", str(exe), enhance=True)
    package.stage_present_shaders(str(out), "linux", str(exe), enhance=False)
    assert os.listdir(out) == []
    (exe.parent / "librashader.so").write_bytes(b"so")
    package.stage_present_shaders(str(out), "linux", str(exe), enhance=True)
    assert (out / "librashader.so").read_bytes() == b"so"


def test_doctor_android_block_is_the_games_not_linuxs(linux_game, monkeypatch):
    """With the game's own problems, android is blocked by those, never by
    the linux block's sysroot reason that came before it."""
    from xboxrecomp_cli import doctor, host

    m = host.g().m
    monkeypatch.setitem(m["build"], "targets", list(m["build"]["targets"]) + ["android"])
    monkeypatch.setitem(m["package"], "targets", list(m["package"]["targets"]) + ["android"])
    monkeypatch.setattr(host, "host_os", lambda: "linux")
    monkeypatch.setattr(linux_sdk, "doctor_lines", lambda tk, env=None: ([], "why not"))
    from xboxrecomp_cli.android import sdk as android_sdk

    monkeypatch.setattr(android_sdk, "host_key", lambda os_name=None: "linux-x86_64")
    monkeypatch.setattr(android_sdk, "doctor_lines", lambda: [])
    _, _, blocked = doctor.doctor_report()
    assert doctor.PROBLEMS
    assert blocked["android"] == "; ".join(doctor.PROBLEMS)
