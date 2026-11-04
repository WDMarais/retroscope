"""retroscope: forge-neutral PR review-process metrics.

Backends turn a forge's raw PR payload into a ForgeRecord; metrics compute per-PR
figures from it; aggregate rolls a cohort up into distributions. See spec.md and
ARCHITECTURE.md.
"""

__all__ = ["records", "config", "backends", "metrics", "aggregate", "identity",
           "strip", "discovery"]
