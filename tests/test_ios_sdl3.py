"""setup --ios: SDL3 built static for iPadOS from the pinned tarball, one
prefix per SDK, skipped when its stamp matches, refused without Xcode."""

import os

import pytest

from xboxrecomp_cli import ios_sdl3
from xboxrecomp_cli.host import CliError

PIN = {"version": "3.4.18", "sha256": "ab" * 32, "url": "https://example.invalid/SDL3.tar.gz"}


def test_xcode_from_developer_dir(d):
    x = os.path.join(d, "Xcode-beta.app", "Contents", "Developer")
    os.makedirs(os.path.join(x, "Platforms"))
    assert ios_sdl3.xcode_dir({"DEVELOPER_DIR": x}) == x


def test_command_line_tools_do_not_qualify(d):
    clt = os.path.join(d, "CommandLineTools")
    os.makedirs(os.path.join(clt, "Platforms"))
    seen = []

    def isdir(p):
        seen.append(p)
        return p.startswith(clt)

    with pytest.raises(CliError, match="needs Xcode"):
        ios_sdl3.xcode_dir({"DEVELOPER_DIR": clt}, isdir=isdir)
    # The fallback was asked for too.
    assert any(p.startswith(ios_sdl3.XCODE) for p in seen)


def test_falls_back_to_applications_xcode():
    def isdir(p):
        return p == os.path.join(ios_sdl3.XCODE, "Platforms")

    assert ios_sdl3.xcode_dir({}, isdir=isdir) == ios_sdl3.XCODE


def test_installed_needs_config_and_matching_stamp(d):
    assert not ios_sdl3.installed("iphoneos", PIN, root=d)
    p = ios_sdl3.prefix_dir("iphoneos", root=d)
    cfg = os.path.join(p, "lib", "cmake", "SDL3")
    os.makedirs(cfg)
    open(os.path.join(cfg, "SDL3Config.cmake"), "w", encoding="utf-8").close()
    assert not ios_sdl3.installed("iphoneos", PIN, root=d)  # no stamp
    with open(os.path.join(p, ios_sdl3.STAMP), "w", encoding="utf-8") as f:
        f.write(ios_sdl3.stamp_text(PIN))
    assert ios_sdl3.installed("iphoneos", PIN, root=d)
    # A moved pin (another tarball) builds again.
    assert not ios_sdl3.installed("iphoneos", dict(PIN, sha256="cd" * 32), root=d)
    # The other SDK has its own prefix.
    assert not ios_sdl3.installed("iphonesimulator", PIN, root=d)


def test_prefix_layout(d):
    assert ios_sdl3.prefix_dir("iphonesimulator", root=d) == os.path.join(
        d, "external", "sdl3-ios", "iphonesimulator"
    )


def test_configure_is_static_ios_for_the_sdk():
    cmd = ios_sdl3.configure_cmd("cmake", "src", "b", "pre", "iphonesimulator")
    for want in (
        "-DCMAKE_SYSTEM_NAME=iOS",
        "-DCMAKE_OSX_SYSROOT=iphonesimulator",
        "-DCMAKE_OSX_ARCHITECTURES=arm64",
        "-DCMAKE_OSX_DEPLOYMENT_TARGET=17.0",
        "-DCMAKE_INSTALL_PREFIX=pre",
        "-DSDL_STATIC=ON",
        "-DSDL_SHARED=OFF",
    ):
        assert want in cmd


def test_no_pin_names_the_fix(monkeypatch):
    monkeypatch.setattr(ios_sdl3.host, "host_os", lambda: "macos")
    monkeypatch.setattr(ios_sdl3.host, "prog", lambda: "mygame")
    with pytest.raises(CliError, match=r"\[toolchain\] sdl3.*mygame pins refresh"):
        ios_sdl3.setup_ios({})


def test_refused_off_macos(monkeypatch):
    monkeypatch.setattr(ios_sdl3.host, "host_os", lambda: "linux")
    with pytest.raises(CliError, match="macOS host"):
        ios_sdl3.setup_ios({"sdl3": PIN})
