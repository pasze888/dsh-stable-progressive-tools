"""Offline mechanism, statistics, and cost metrics for stable-ptc A/B runs."""

from .costs import ingest_l1, ingest_l2, ingest_l3, reconcile_costs
from .mechanism import collect_mechanism, prefix_stability
from .stats import analyze_ab, mcnemar_exact

__all__ = [
    "analyze_ab", "collect_mechanism", "ingest_l1", "ingest_l2", "ingest_l3",
    "mcnemar_exact", "prefix_stability", "reconcile_costs",
]
