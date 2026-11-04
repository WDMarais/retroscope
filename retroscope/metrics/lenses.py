"""Lenses — analysis-time grouping, one label per PR per lens (§5a).

Applied by compute_pr_metrics, never at ingest: the record carries only the work's
own facts (title, target branch, size, bot author), so changing a rule and
re-analysing re-labels the cohort offline. Rules are validated in `config.Lens`.
"""

from __future__ import annotations

import re


def work_facts(record, size_band):
    """The inputs a lens may read — what the work is, never how review went."""
    md = record.metadata
    return {"title": md.title, "target_branch": md.target_branch, "repo": md.repo,
            "size_band": size_band, "author_is_bot": md.author.is_bot}


def _matches(rule, facts):
    for key in ("title", "target_branch", "repo"):  # regex, search semantics
        pattern = getattr(rule, key)
        if pattern is not None and not (facts[key] and re.search(pattern, facts[key])):
            return False
    if rule.size_band is not None and facts["size_band"] not in rule.size_band:
        return False
    if rule.author_is_bot is not None and facts["author_is_bot"] != rule.author_is_bot:
        return False
    return True


def label(lens, facts):
    """Exactly one label: first matching rule, or the field's value; else default."""
    if lens.value is not None:
        return facts[lens.value] or lens.default
    return next((r.label for r in lens.rules if _matches(r, facts)), lens.default)


def apply(config, facts):
    return {name: label(lens, facts) for name, lens in config.lenses.items()}
