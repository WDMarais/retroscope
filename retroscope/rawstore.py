"""Raw-record cache — the forge's own responses, kept whole, per PR (§9 records stage).

Stores exactly what the transport returned (the segmented fetch.get record), NOT
the forge-neutral ForgeRecord: to_record keeps only a subset of the forge payload,
and any view built later (a new metadata field, a work-kind lens) must be
recomputable offline without refetching. Everything downstream is a view.

    <root>/<forge>/<owner>-<repo>/<pr>.json
    {"forge", "repo", "pr", "fetched_at", "format", "resources": {metadata, activity, ...}}

`format` versions what the transport keeps. A closed PR is reused only when its
envelope is in the current format; an older one is refetched by `run` (analyse
still reads it, with whatever it holds).

The payload is de-anonymised (real logins), so directories are 0700 and files 0600;
anonymisation happens at analysis time. Only complete fetches are saved — a partial
one is refetched next run rather than frozen with a gap.
"""

from __future__ import annotations

import json
import os
import pathlib

# What each forge's transport keeps, versioned per forge.
# github 2: activity keeps /pulls/{pr}/commits and /issues/{pr}/timeline whole
#           (committer, force-push / merge / close actors); 1 (unmarked) held them trimmed.
# github 3: activity adds the head branch's Actions `workflow_runs` (§1h pushes).
# bitbucket 1: PR object; activity + commits, comments, diffstat lists (§1i).
FORMATS = {"github": 3, "bitbucket": 1}

# Metadata state of a closed PR, per forge.
_CLOSED = {"github": lambda state: state == "closed",
           "bitbucket": lambda state: state in ("MERGED", "DECLINED", "SUPERSEDED")}


class RawStore:
    def __init__(self, root):
        self.root = pathlib.Path(root)

    def _path(self, forge, owner, repo, pr):
        return self.root / forge / f"{owner}-{repo}" / f"{pr}.json"

    def load(self, forge, owner, repo, pr):
        """The saved envelope, or None if this PR was never (completely) fetched."""
        path = self._path(forge, owner, repo, pr)
        if not path.exists():
            return None
        return json.loads(path.read_text())

    def prs(self, forge, owner, repo):
        """Every cached PR number for a repo, ascending (in-flight .tmp files excluded)."""
        folder = self.root / forge / f"{owner}-{repo}"
        if not folder.is_dir():
            return []
        return sorted(int(p.stem) for p in folder.glob("*.json") if p.stem.isdigit())

    def save(self, forge, owner, repo, pr, resources, fetched_at):
        if resources.get("since") is not None:    # §12a: never a PR's cached record
            raise ValueError(f"{owner}/{repo}#{pr}: refusing to cache a payload narrowed "
                             f"with since={resources['since']}; only whole payloads are "
                             "saved")
        path = self._path(forge, owner, repo, pr)
        for d in (self.root, self.root / forge, path.parent):
            d.mkdir(mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)          # mkdir's mode is umask-filtered; enforce it
        envelope = {"forge": forge, "repo": f"{owner}/{repo}", "pr": pr,
                    "fetched_at": fetched_at, "format": FORMATS[forge],
                    "resources": resources}
        tmp = path.with_suffix(".json.tmp")      # write-then-rename: never half a file
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(envelope, fh)
        os.replace(tmp, path)


def is_settled(envelope):
    """A closed (merged or declined) PR's payload is reusable; an open one is not —
    its clocks are still running, so it is refetched to move the snapshot (§1f).
    Nor is one cached in an older format: it lacks data the current one keeps."""
    forge = envelope.get("forge", "github")
    state = (envelope["resources"].get("metadata") or {}).get("state")
    return envelope.get("format", 1) == FORMATS[forge] and _CLOSED[forge](state)
