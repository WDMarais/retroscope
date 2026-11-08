"""§12b forge credentials file: `$RETROSCOPE_HOME/credentials.toml`.

The file supplies the environment variables the transports already read
(GITHUB_TOKEN, BITBUCKET_TOKEN, BITBUCKET_EMAIL), only where the environment leaves
them unset, and only for the duration of one fetching run (`overlay`). It must be
private to its owner: a file open to group or others is refused, not used.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tomllib

FILENAME = "credentials.toml"

# (section, key) -> the environment variable the transport reads
_VARS = {
    ("github", "token"): "GITHUB_TOKEN",
    ("bitbucket", "token"): "BITBUCKET_TOKEN",
    ("bitbucket", "email"): "BITBUCKET_EMAIL",
}


class CredentialsError(ValueError):
    """The credentials file is unusable; the message names the file and the fix."""


def load(path) -> dict:
    """{environment variable: value} from the file at `path`; {} when there is none.
    Raises CredentialsError when the file is open to others or malformed."""
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return {}
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise CredentialsError(f"{path} is open to other users; chmod 600 {path}")
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise CredentialsError(f"{path}: not valid TOML ({exc})") from None
    values = {}
    for section, table in data.items():
        if not isinstance(table, dict) or not any(s == section for s, _ in _VARS):
            raise CredentialsError(f"{path}: unknown section [{section}]; expected "
                                   f"[github] or [bitbucket]")
        for key, value in table.items():
            var = _VARS.get((section, key))
            if var is None:
                known = ", ".join(k for s, k in _VARS if s == section)
                raise CredentialsError(f"{path}: unknown key {key!r} in [{section}]; "
                                       f"expected {known}")
            if not isinstance(value, str):
                raise CredentialsError(f"{path}: [{section}] {key} must be a string")
            values[var] = value
    return values


@contextlib.contextmanager
def overlay(values, environ=None):
    """Set each of `values` the environment leaves unset, restoring it on exit."""
    environ = os.environ if environ is None else environ
    added = {k: v for k, v in values.items() if not environ.get(k)}
    before = {k: environ.get(k) for k in added}
    environ.update(added)
    try:
        yield
    finally:
        for k, v in before.items():
            if v is None:
                environ.pop(k, None)
            else:
                environ[k] = v
