"""Live Bitbucket Cloud REST transport (skeleton)."""

from __future__ import annotations

DEFAULT_TIMEOUT_SECONDS = 30.0


class BitbucketTransport:
    def __init__(self, workspace, repo, pr_number, token=None,
                 timeout=DEFAULT_TIMEOUT_SECONDS):
        raise NotImplementedError

    def fetch(self, resource):
        raise NotImplementedError


def search_pr_numbers(workspace, repo, created_from, created_to, token=None,
                      timeout=DEFAULT_TIMEOUT_SECONDS):
    raise NotImplementedError
