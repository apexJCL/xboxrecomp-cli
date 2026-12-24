"""fetch's certificate handling: Windows' curl after Python's certificate
check fails, the advice when every source fails on TLS, the default
timeout, a file already in place, and setup's makensis skip. No network:
urlopen and curl are fakes."""

import hashlib
import io
import os
import ssl
import subprocess
import urllib.error
import urllib.request

import pytest

from xboxrecomp_cli import fetch, setup
from xboxrecomp_cli.host import CliError

NSIS_SF = "https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/nsis-3.13.zip/download"
PAYLOAD = b"nsis zip"
GOOD = hashlib.sha256(PAYLOAD).hexdigest()


class _Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _expired(req, **kw):
    raise urllib.error.URLError(
        ssl.SSLCertVerificationError(1, "certificate verify failed: certificate has expired")
    )


class FakeCurl:
    """subprocess.Popen for curl: writes body to the --output path, err to
    its stderr file, and exits with rc. results: (rc, err) per call, the
    last one repeating."""

    def __init__(self, body=PAYLOAD, rc=0, err=b""):
        self.body, self.results, self.calls = body, [(rc, err)], []

    def __call__(self, cmd, **kw):
        assert kw["stderr"] not in (None, subprocess.PIPE)  # a pipe could stall curl
        rc, err = self.results[min(len(self.calls), len(self.results) - 1)]
        self.calls.append(list(cmd))
        with open(cmd[cmd.index("--output") + 1], "wb") as f:
            f.write(self.body)
        kw["stderr"].write(err)

        class P:
            returncode = None

            def poll(self):
                self.returncode = rc
                return rc

            def kill(self):
                pass

            def wait(self):
                return rc

        return P()


@pytest.fixture
def curl(monkeypatch):
    c = FakeCurl()
    monkeypatch.setattr(fetch, "os_curl", lambda: r"C:\Windows\System32\curl.exe")
    monkeypatch.setattr(fetch.subprocess, "Popen", c)
    return c


def test_cert_failure_retries_through_os_curl(d, monkeypatch, curl):
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "nsis-3.13.zip")
    fetch.download(NSIS_SF, dest, GOOD, len(PAYLOAD))
    assert os.listdir(d) == ["nsis-3.13.zip"]
    # The first source worked through curl: no mirror was tried.
    assert len(curl.calls) == 1
    cmd = curl.calls[0]
    assert cmd[-1] == NSIS_SF
    assert cmd[cmd.index("--proto") + 1] == "=https"
    assert cmd[cmd.index("--proto-redir") + 1] == "=https"
    assert "--fail" in cmd and "--location" in cmd and "--globoff" in cmd
    # --disable only works first: it keeps a player's _curlrc out.
    assert cmd[1] == "--disable"
    assert fetch.CURL_REVOKE_FLAG in cmd


def test_old_curl_retries_without_the_revoke_flag(d, monkeypatch, curl):
    """curl before 7.70 calls --ssl-revoke-best-effort unknown (exit 2):
    the same source is asked again without it."""
    curl.results = [(2, b"curl: option --ssl-revoke-best-effort: is unknown"), (0, b"")]
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "x.zip")
    fetch.download("https://example.invalid/x.zip", dest, GOOD)
    assert len(curl.calls) == 2
    assert fetch.CURL_REVOKE_FLAG in curl.calls[0]
    assert fetch.CURL_REVOKE_FLAG not in curl.calls[1]
    assert curl.calls[1][1] == "--disable"


def test_any_curl_failure_but_network_or_http_is_tls(d, monkeypatch, curl):
    """Python already failed TLS on the source: an exit curl does not pin
    on the network or HTTP keeps the advice."""
    curl.results = [(2, b"curl: option --bogus: is unknown")]
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "x.zip")
    with pytest.raises(CliError) as e:
        fetch.download("https://example.invalid/x.zip", dest, GOOD)
    assert "certificate check" in str(e.value)
    assert len(curl.calls) == 2  # "unknown" earns one retry, no more
    for rc in (6, 7, 28):
        curl.calls.clear()
        curl.results = [(rc, b"curl: (%d) network" % rc)]
        with pytest.raises(CliError) as e:
            fetch.download("https://example.invalid/x.zip", dest, GOOD)
        assert "certificate check" not in str(e.value), rc
        assert len(curl.calls) == 1


def test_curl_bytes_still_checked_against_the_pin(d, monkeypatch, curl):
    curl.body = b"a proxy's page"
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "x.zip")
    with pytest.raises(CliError, match="checksum mismatch"):
        fetch.download("https://example.invalid/x.zip", dest, GOOD)
    assert os.listdir(d) == []


def test_other_errors_do_not_call_curl(d, monkeypatch, curl):
    """A network or HTTP failure is the source's: the next mirror, not
    curl, and no certificate advice."""

    def refused(req, **kw):
        raise urllib.error.URLError(ConnectionRefusedError(111, "refused"))

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    dest = os.path.join(d, "x.zip")
    with pytest.raises(CliError) as e:
        fetch.download("https://example.invalid/x.zip", dest, GOOD)
    assert curl.calls == []
    assert "certificate check" not in str(e.value)


def test_curl_tls_failure_names_both_and_advises(d, monkeypatch, curl):
    curl.results = [(60, b"curl: (60) schannel: CertGetCertificateChain trust error")]
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "nsis-3.13.zip")
    with pytest.raises(CliError) as e:
        fetch.download(NSIS_SF, dest, GOOD, manual="unzip it by hand")
    msg = str(e.value)
    assert len(curl.calls) == len(fetch.sources(NSIS_SF))
    assert "certificate has expired" in msg and "CertGetCertificateChain" in msg
    assert "clock" in msg and "antivirus" in msg and "unzip it by hand" in msg
    assert os.listdir(d) == []


def test_curl_http_failure_is_not_tls(d, monkeypatch, curl):
    curl.results = [(22, b"curl: (22) The requested URL returned error: 404")]
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    with pytest.raises(CliError) as e:
        fetch.download("https://example.invalid/x.zip", os.path.join(d, "x.zip"), GOOD)
    assert "404" in str(e.value) and "certificate check" not in str(e.value)


def test_no_os_curl_advises_with_the_default_manual_step(d, monkeypatch):
    """Off Windows (or with no System32 curl) a certificate failure goes
    to the next source; all failing gives the advice, naming where to
    save the file by hand."""
    monkeypatch.setattr(fetch, "os_curl", lambda: None)
    monkeypatch.setattr(urllib.request, "urlopen", _expired)
    dest = os.path.join(d, "x.zip")
    with pytest.raises(CliError) as e:
        fetch.download("https://example.invalid/x.zip", dest, GOOD)
    msg = str(e.value)
    assert "certificate check" in msg and dest in msg and "https://example.invalid/x.zip" in msg


def test_os_curl_is_system32_only_and_windows_only(d, monkeypatch):
    monkeypatch.setattr(fetch.host, "host_os", lambda system=None: "linux")
    assert fetch.os_curl() is None
    monkeypatch.setattr(fetch.host, "host_os", lambda system=None: "windows")
    monkeypatch.setenv("SystemRoot", d)
    assert fetch.os_curl() is None
    exe = os.path.join(d, "System32", "curl.exe")
    os.makedirs(os.path.dirname(exe))
    open(exe, "wb").close()
    assert fetch.os_curl() == exe


def test_cert_error_unwraps_urlerror():
    inner = ssl.SSLCertVerificationError(1, "x")
    assert fetch.cert_error(urllib.error.URLError(inner)) is inner
    assert fetch.cert_error(inner) is inner
    assert fetch.cert_error(urllib.error.URLError("certificate has expired")) is None
    assert fetch.cert_error(ssl.SSLError(1, "wrong version")) is None


def test_every_download_has_a_timeout(d, monkeypatch):
    seen = []

    def urlopen(req, timeout=None):
        seen.append(timeout)
        return _Body(PAYLOAD)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    fetch.download("https://example.invalid/a", os.path.join(d, "a"), GOOD)
    fetch.download("https://example.invalid/b", os.path.join(d, "b"), GOOD, timeout=5)
    assert seen == [fetch.DEFAULT_TIMEOUT, 5]


def test_file_already_pinned_is_used_without_network(d, monkeypatch):
    def no_net(req, **kw):
        raise AssertionError("network used")

    monkeypatch.setattr(urllib.request, "urlopen", no_net)
    dest = os.path.join(d, "nsis-3.13.zip")
    with open(dest, "wb") as f:
        f.write(PAYLOAD)
    fetch.download(NSIS_SF, dest, GOOD, len(PAYLOAD))
    # A wrong file there is fetched over, not trusted.
    with open(dest, "wb") as f:
        f.write(b"other")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, **kw: _Body(PAYLOAD))
    fetch.download(NSIS_SF, dest, GOOD, len(PAYLOAD))
    with open(dest, "rb") as f:
        assert f.read() == PAYLOAD


def test_setup_nsis_pinned_first_path_makensis_only_as_fallback(monkeypatch):
    """The pinned NSIS is fetched even with a makensis on PATH; the PATH
    one stands in only when that fetch fails, and is named."""
    fetched, said = [], []
    pins = {"nsis": {"version": "3.13"}}
    monkeypatch.setattr(setup.host, "step", lambda msg: None)
    monkeypatch.setattr(setup.host, "say", lambda msg="": said.append(msg))
    monkeypatch.setattr(setup.shutil, "which", lambda name: r"C:\tools\makensis.exe")

    def ok(pins, force):
        fetched.append(force)
        return r"C:\b\third_party\nsis-3.13"

    monkeypatch.setattr(setup.fetch, "fetch_nsis", ok)
    setup.step_nsis(pins, False)
    assert fetched == [False]
    assert any("nsis-3.13" in m and "makensis.exe" in m for m in said)

    def fails(pins, force):
        raise CliError("nsis-3.13.zip: no source worked")

    said.clear()
    monkeypatch.setattr(setup.fetch, "fetch_nsis", fails)
    setup.step_nsis(pins, False)
    assert any("no source worked" in m for m in said)
    assert any(r"C:\tools\makensis.exe" in m and "3.13" in m for m in said)
    # No makensis anywhere: the fetch error stands.
    monkeypatch.setattr(setup.shutil, "which", lambda name: None)
    with pytest.raises(CliError, match="no source worked"):
        setup.step_nsis(pins, False)
