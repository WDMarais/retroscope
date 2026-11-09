"""Significant-push discriminator (LEAF, hoisted).

The single threshold shared by §2a stale-on-push, §2b approval rounds, and §3
reviewer re-arm: a push is *significant* when the lines it carries REACH
`min(5% of the PR's total lines, 50)`. The cross is inclusive (a cumulative that
reaches the threshold triggers — §2b boundary case), and a cumulative of 0 lines
never does (a 0-line PR has threshold 0). Hoisted to a leaf so latency/
approval_rounds/reaction all import it instead of depending on each other.
"""

from __future__ import annotations


def significant_threshold(pr_total_lines) -> float:
    return min(0.05 * pr_total_lines, 50)


def is_significant_push(cumulative_lines, pr_total_lines) -> bool:
    return cumulative_lines > 0 and cumulative_lines >= significant_threshold(pr_total_lines)
