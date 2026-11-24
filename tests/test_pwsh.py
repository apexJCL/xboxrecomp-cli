"""pwsh: the one PowerShell quoting the scripts sent to the PC share."""

import shutil
import subprocess

import pytest

from xboxrecomp_cli import pwsh
from xboxrecomp_cli.bench import hosts
from xboxrecomp_cli.benchdb import clean, pull

PWSH = shutil.which("pwsh") or shutil.which("powershell")

AWKWARD = [
    "plain",
    "it's",
    "a\u2018b\u2019c\u201ad\u201be",
    "''",
    "$(Get-Date) `n @x",
    "C:\\dir\\file name.iso",
]


def test_quote_doubles_every_single_quote():
    assert pwsh.quote("it's") == "'it''s'"
    for q in "\u2018\u2019\u201a\u201b":
        assert pwsh.quote("a%sb" % q) == "'a%s%sb'" % (q, q)
    assert pwsh.escape("x'y") == "x''y"
    assert pwsh.quote(3) == "'3'"


def test_the_old_copies_use_it():
    s = "a\u2019b"
    assert hosts.ps_quote(s) == pull.ps_quote(s) == clean.ps_quote(s) == pwsh.quote(s)


def test_native_arg_problem():
    assert pwsh.native_arg_problem("ok arg") is None
    assert "empty" in pwsh.native_arg_problem("")
    assert "double quote" in pwsh.native_arg_problem('a"b')
    assert "trailing backslash" in pwsh.native_arg_problem("C:\\dir\\")
    assert pwsh.native_arg_problem("C:\\dir\\x") is None


@pytest.mark.skipif(not PWSH, reason="no pwsh or powershell on PATH")
def test_powershell_reads_them_back():
    script = "\n".join(
        ["[Console]::OutputEncoding = [Text.Encoding]::UTF8"]
        + ["[Console]::WriteLine(%s)" % pwsh.quote(s) for s in AWKWARD]
    )
    p = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", "-"],
        input=script,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines()[-len(AWKWARD) :] == AWKWARD
