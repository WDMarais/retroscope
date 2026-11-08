"""Spec §12b: the forge credentials file a fetching `run` falls back on.

Order: --token, then the environment, then $RETROSCOPE_HOME/credentials.toml. The
tests stop each run at its first request (the cohort search) and read the
credentials the real transport would send there.
"""

import os

import pytest

from retroscope import run
from retroscope.transports import bitbucket_http, github_http
from retroscope.transports.errors import ForgeError

pytestmark = pytest.mark.credentials

CREDENTIAL_VARS = ("GITHUB_TOKEN", "BITBUCKET_TOKEN", "BITBUCKET_EMAIL")


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("RETROSCOPE_HOME", str(tmp_path))
    for var in CREDENTIAL_VARS:
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def _write(home, text, mode=0o600):
    path = home / "credentials.toml"
    path.write_text(text)
    path.chmod(mode)
    return path


@pytest.fixture
def sent(monkeypatch):
    """What the first request would authenticate with; the request then stops the
    run, so nothing is fetched."""
    seen = []

    def github(self, url):
        seen.append(self.token)
        raise ForgeError("stop")

    def bitbucket(self, url):
        seen.append(self._headers().get("Authorization"))
        raise ForgeError("stop")

    monkeypatch.setattr(github_http.GitHubTransport, "_request", github)
    monkeypatch.setattr(bitbucket_http.BitbucketTransport, "_request", bitbucket)
    return seen


def _run(*argv, forge="github"):
    repo = "ws/r" if forge == "bitbucket" else "o/r"
    return run.main(["run", repo, "--forge", forge, "--created",
                     "2026-10-01..2026-10-31", *argv])


def test_file_token_used_when_flag_and_environment_unset(home, sent):
    _write(home, '[github]\ntoken = "from-file"\n')
    assert _run() == 1                      # stopped at the search
    assert sent == ["from-file"]


def test_environment_wins_over_file(home, sent, monkeypatch):
    _write(home, '[github]\ntoken = "from-file"\n')
    monkeypatch.setenv("GITHUB_TOKEN", "from-env")
    _run()
    assert sent == ["from-env"]


def test_flag_wins_and_file_is_not_read(home, sent):
    _write(home, '[github]\ntoken = "from-file"\n', mode=0o644)   # refused if read
    assert _run("--token", "from-flag") == 1
    assert sent == ["from-flag"]


def test_bitbucket_token_and_email_give_basic_auth(home, sent):
    _write(home, '[bitbucket]\ntoken = "tok"\nemail = "me@example.com"\n')
    _run(forge="bitbucket")
    assert sent[0].startswith("Basic ")


def test_bitbucket_token_without_email_is_bearer(home, sent):
    _write(home, '[bitbucket]\ntoken = "tok"\n')
    _run(forge="bitbucket")
    assert sent == ["Bearer tok"]


def test_no_file_runs_unauthenticated(home, sent):
    _run()
    assert sent == [None]


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620])
def test_file_open_to_others_refused_before_any_request(home, sent, capsys, mode):
    path = _write(home, '[github]\ntoken = "from-file"\n', mode=mode)
    assert _run() == 2
    assert sent == []
    err = capsys.readouterr().err
    assert f"chmod 600 {path}" in err and "from-file" not in err


@pytest.mark.parametrize("text, names", [
    ("[github\ntoken = 1", None),                       # not TOML
    ('[gitlab]\ntoken = "x"\n', "gitlab"),               # unknown section
    ('[github]\ntokn = "x"\n', "tokn"),                  # unknown key
    ("[github]\ntoken = 123\n", "token"),                # not a string
])
def test_bad_file_refused_naming_file_and_key(home, sent, capsys, text, names):
    path = _write(home, text)
    assert _run() == 2
    assert sent == []
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and str(path) in err[0]
    if names:
        assert names in err[0]


def test_environment_unchanged_after_run(home, sent):
    _write(home, '[github]\ntoken = "from-file"\n'
                 '[bitbucket]\ntoken = "tok"\nemail = "me@example.com"\n')
    _run()
    assert sent == ["from-file"]
    assert not any(os.environ.get(v) for v in CREDENTIAL_VARS)


@pytest.mark.parametrize("argv", [
    ["analyse", "o/r", "--created", "2026-10-01..2026-10-31"],
])
def test_offline_commands_never_read_the_file(home, capsys, argv):
    _write(home, '[github]\ntoken = "from-file"\n', mode=0o644)   # refused if read
    run.main(argv)
    assert "chmod" not in capsys.readouterr().err


def test_token_never_written(home, monkeypatch):
    _write(home, '[github]\ntoken = "secret-from-file"\n')

    def empty_search(self, url):
        assert self.token == "secret-from-file"
        return {"total_count": 0, "items": []}, {}
    monkeypatch.setattr(github_http.GitHubTransport, "_request", empty_search)
    out = home / "out.json"
    run.main(["run", "o/r", "--created", "2026-10-01..2026-10-31", "--out", str(out),
              "--save", "t"])
    written = [p for p in home.rglob("*") if p.is_file() and p.name != "credentials.toml"]
    assert written, "the run wrote nothing to check"
    assert not any("secret-from-file" in p.read_text() for p in written)
