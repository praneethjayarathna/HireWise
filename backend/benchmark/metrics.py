"""
Ranking metrics and paired significance tests for the HireWise evaluation.

All metrics operate on per-query ranked lists so that significance testing can
treat the query as the unit of resampling (the standard practice in IR).
"""
from __future__ import annotations

import math
import random
from typing import Dict, List, Sequence, Tuple

# Graded gains used for nDCG. MAP uses the binarisations below.
GAIN = {"Good Fit": 2.0, "Potential Fit": 1.0, "No Fit": 0.0}

# Two defensible ways to turn a 3-level label into binary relevance for MAP.
BINARISATIONS = {
    # Only an outright "Good Fit" counts as relevant.
    "strict": {"Good Fit": 1, "Potential Fit": 0, "No Fit": 0},
    # Anything a recruiter would not reject outright counts as relevant.
    "lenient": {"Good Fit": 1, "Potential Fit": 1, "No Fit": 0},
}


def average_precision(labels_in_rank_order: Sequence[int]) -> float:
    """AP for one query. `labels_in_rank_order` is binary relevance, best-first.

    Returns 0.0 when the query has no relevant document; such queries must be
    excluded by the caller rather than averaged in.
    """
    n_rel = sum(labels_in_rank_order)
    if n_rel == 0:
        return 0.0
    hits = 0
    precision_sum = 0.0
    for i, rel in enumerate(labels_in_rank_order, start=1):
        if rel:
            hits += 1
            precision_sum += hits / i
    return precision_sum / n_rel


def dcg(gains: Sequence[float], k: int | None = None) -> float:
    if k is not None:
        gains = gains[:k]
    return sum((2.0 ** g - 1.0) / math.log2(i + 1) for i, g in enumerate(gains, start=1))


def ndcg(gains_in_rank_order: Sequence[float], k: int | None = None) -> float:
    ideal = sorted(gains_in_rank_order, reverse=True)
    denom = dcg(ideal, k)
    if denom == 0.0:
        return 0.0
    return dcg(gains_in_rank_order, k) / denom


def rank_by(scores: Dict[str, float], labels: Dict[str, int | float]) -> List:
    """Order a query's candidates by descending score, returning their labels.

    Ties are broken deterministically by candidate id so that a system which
    emits constant scores cannot be flattered by input ordering.
    """
    order = sorted(scores.keys(), key=lambda cid: (-scores[cid], cid))
    return [labels[cid] for cid in order]


def per_query_ap(
    run: Dict[str, Dict[str, float]],
    qrels: Dict[str, Dict[str, str]],
    binarisation: str = "strict",
) -> Dict[str, float]:
    """AP for every query that has at least one relevant document."""
    table = BINARISATIONS[binarisation]
    out: Dict[str, float] = {}
    for qid, scores in run.items():
        rels = {cid: table[lab] for cid, lab in qrels[qid].items()}
        if sum(rels.values()) == 0:
            continue  # AP undefined - excluded, not scored as zero
        out[qid] = average_precision(rank_by(scores, rels))
    return out


def per_query_ndcg(
    run: Dict[str, Dict[str, float]],
    qrels: Dict[str, Dict[str, str]],
    k: int | None = 10,
) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for qid, scores in run.items():
        gains = {cid: GAIN[lab] for cid, lab in qrels[qid].items()}
        if sum(gains.values()) == 0:
            continue
        out[qid] = ndcg(rank_by(scores, gains), k)
    return out


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


# ---------------------------------------------------------------------------
# Paired significance testing over the shared query set
# ---------------------------------------------------------------------------

def paired_bootstrap(
    system: Dict[str, float],
    baseline: Dict[str, float],
    n_resamples: int = 10_000,
    seed: int = 20251214,
) -> Dict[str, float]:
    """Bootstrap CI for the absolute and relative improvement in MAP.

    Resamples queries with replacement, keeping system and baseline paired on
    the same query, so the interval reflects query-set variability.
    """
    qids = sorted(set(system) & set(baseline))
    if not qids:
        raise ValueError("system and baseline share no queries")
    rng = random.Random(seed)
    s_obs, b_obs = mean([system[q] for q in qids]), mean([baseline[q] for q in qids])

    abs_deltas: List[float] = []
    rel_deltas: List[float] = []
    n = len(qids)
    for _ in range(n_resamples):
        sample = [qids[rng.randrange(n)] for _ in range(n)]
        s = mean([system[q] for q in sample])
        b = mean([baseline[q] for q in sample])
        abs_deltas.append(s - b)
        rel_deltas.append((s - b) / b * 100.0 if b > 0 else float("nan"))

    abs_deltas.sort()
    rel_deltas = sorted(d for d in rel_deltas if not math.isnan(d))

    def pct(xs: List[float], p: float) -> float:
        if not xs:
            return float("nan")
        idx = min(len(xs) - 1, max(0, int(round(p / 100.0 * (len(xs) - 1)))))
        return xs[idx]

    return {
        "n_queries": n,
        "map_system": s_obs,
        "map_baseline": b_obs,
        "abs_delta": s_obs - b_obs,
        "abs_ci_low": pct(abs_deltas, 2.5),
        "abs_ci_high": pct(abs_deltas, 97.5),
        "rel_delta_pct": (s_obs - b_obs) / b_obs * 100.0 if b_obs > 0 else float("nan"),
        "rel_ci_low_pct": pct(rel_deltas, 2.5),
        "rel_ci_high_pct": pct(rel_deltas, 97.5),
    }


def paired_permutation_test(
    system: Dict[str, float],
    baseline: Dict[str, float],
    n_permutations: int = 10_000,
    seed: int = 20251214,
) -> float:
    """Two-sided p-value for H0: the two runs are exchangeable per query."""
    qids = sorted(set(system) & set(baseline))
    diffs = [system[q] - baseline[q] for q in qids]
    observed = abs(mean(diffs))
    rng = random.Random(seed)
    at_least = 0
    for _ in range(n_permutations):
        flipped = mean([d if rng.random() < 0.5 else -d for d in diffs])
        if abs(flipped) >= observed - 1e-12:
            at_least += 1
    return (at_least + 1) / (n_permutations + 1)
