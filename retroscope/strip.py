"""Strip command — forge-agnostic, profile-driven (§10).

Operates on the forge-neutral record and returns a plain dict (never a model): a
strip result is an export shape, deliberately looser than the typed contract. A
profile is either a named preset ("blind_review") or a custom `{"keep": [...]}`
spec whose entries are dotted field paths ("description", "comments.content").
Author names are kept by default (contextual value when weighting review signal);
`strip_authors=True` drops them. Bot comments are excluded in EVERY profile —
that exclusion is unconditional, not a keep-list entry.
"""

from __future__ import annotations

# blind_review as a keep-list: description + the neutral comment fields that
# carry review signal (author, body, and the inline anchor path/flag). Metadata
# identity, approval/timing activity, timestamps and diffstat are absent by
# omission — the strip is a keep-list, so anything unlisted is gone.
BLIND_REVIEW_KEEP = ["description", "comments.author", "comments.content",
                     "comments.path", "comments.is_inline"]


def strip_record(record, profile="blind_review", strip_authors=False):
    """Return a stripped dict per the profile (preset name or {keep:[...]} spec)."""
    keep = _resolve_profile(profile)
    if strip_authors:
        keep = [k for k in keep if k != "comments.author"]

    # model_dump so we project plain data, not model attributes; a ForgeRecord or
    # an already-dumped dict both work (defensive: callers hold either).
    data = record.model_dump() if hasattr(record, "model_dump") else dict(record)
    return _project(data, keep)


def _resolve_profile(profile) -> list[str]:
    if profile == "blind_review":
        return list(BLIND_REVIEW_KEEP)
    if isinstance(profile, dict):
        return list(profile.get("keep", []))
    raise ValueError(
        f"unknown strip profile {profile!r}; pass 'blind_review' or a "
        f"{{'keep': [dotted-field, ...]}} spec")


def _project(data: dict, keep: list[str]) -> dict:
    comment_fields = [k.split(".", 1)[1] for k in keep if k.startswith("comments.")]
    out: dict = {}

    # description lives on metadata; surface it at top level when kept and present.
    if "description" in keep:
        desc = (data.get("metadata") or {}).get("description")
        if desc is not None:
            out["description"] = desc

    # comments are emitted whenever the keep-list mentions them; bot comments are
    # dropped here, unconditionally, in every profile.
    if comment_fields or "comments" in keep:
        out["comments"] = [_project_comment(c, comment_fields)
                           for c in data.get("comments", []) if not _is_bot(c)]
    return out


def _project_comment(c: dict, fields: list[str]) -> dict:
    proj: dict = {}
    for f in fields:
        if f == "author":
            # collapse the Person to a display name string (never the identity dict)
            person = c.get("author") or {}
            proj["author"] = person.get("name") or person.get("id")
        elif f in c:
            proj[f] = c[f]
    return proj


def _is_bot(c: dict) -> bool:
    return bool(c.get("is_bot")) or bool((c.get("author") or {}).get("is_bot"))
