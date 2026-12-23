"""
Builds the three-way comparison from per-arm score caches.

Each HireWise arm writes its own JSONL cache (one per model), so this reads
them back, rescores the lexical baselines over exactly the same queries and
candidate pools, and reports MAP / nDCG with paired bootstrap CIs and
permutation p-values against TF-IDF.

  python combine.py --data <dir> --splits test,train --domains all --max-pool 12 \
      --arm base=results/hirewise_scores_..._base.jsonl \
      --arm finetuned=results/hirewise_scores_..._finetuned.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dataset as ds  # noqa: E402
import metrics as mx  # noqa: E402
from baselines import BM25Baseline, RandomBaseline, TfidfBaseline  # noqa: E402


def load_arm(path, queries):
    want = {q.qid: set(q.candidates) for q in queries}
    run = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r["qid"] in want and r["rid"] in want[r["qid"]]:
                run.setdefault(r["qid"], {})[r["rid"]] = r["score"]
    complete = {q: s for q, s in run.items() if len(s) == len(want[q])}
    missing = len(want) - len(complete)
    if missing:
        print(f"  ! {os.path.basename(path)}: {missing} of {len(want)} queries "
              f"incomplete - excluded", file=sys.stderr)
    return complete


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--splits", default="test")
    ap.add_argument("--domains", default="all")
    ap.add_argument("--min-pool", type=int, default=5)
    ap.add_argument("--max-pool", type=int, default=0)
    ap.add_argument("--arm", action="append", default=[], metavar="NAME=PATH")
    ap.add_argument("--threshold", type=float, default=15.0)
    ap.add_argument("--out", default="benchmark/results/three_way.json")
    args = ap.parse_args()

    paths = [os.path.join(args.data, f"{s}.csv") for s in args.splits.split(",")]
    queries = ds.load_queries(paths, min_candidates=args.min_pool)
    if args.domains != "all":
        keep = set(args.domains.split(","))
        queries = [q for q in queries if q.domain in keep]
    queries.sort(key=lambda q: q.qid)
    if args.max_pool:
        for q in queries:
            if len(q.candidates) > args.max_pool:
                ids = sorted(q.candidates)[: args.max_pool]
                q.candidates = {r: q.candidates[r] for r in ids}
                q.labels = {r: q.labels[r] for r in ids}
        queries = [q for q in queries if len(q.candidates) >= args.min_pool]

    print(ds.describe(queries), "\n")

    corpus = [q.jd_text for q in queries] + [t for q in queries for t in q.candidates.values()]
    runs = {}
    for name, model in (("tfidf", TfidfBaseline(corpus)), ("bm25", BM25Baseline(corpus)),
                        ("random", RandomBaseline())):
        runs[name] = {
            q.qid: dict(zip(list(q.candidates),
                            model.score_many(q.jd_text, list(q.candidates.values()))))
            for q in queries
        }
    for spec in args.arm:
        name, _, path = spec.partition("=")
        runs[f"hirewise-{name}"] = load_arm(path, queries)

    qrels = {q.qid: q.labels for q in queries}
    report = {"config": vars(args), "n_queries": len(queries), "results": {}}

    for binar in ("strict", "lenient"):
        aps = {n: mx.per_query_ap(r, qrels, binar) for n, r in runs.items()}
        nds = {n: mx.per_query_ndcg(r, qrels, 10) for n, r in runs.items()}
        block = {
            "MAP": {n: mx.mean(list(v.values())) for n, v in aps.items()},
            "nDCG@10": {n: mx.mean(list(v.values())) for n, v in nds.items()},
            "n_scored": {n: len(v) for n, v in aps.items()},
        }
        print(f"=== {binar} ===")
        for n, v in sorted(block["MAP"].items(), key=lambda kv: -kv[1]):
            print(f"   MAP {n:<20} {v:.4f}   nDCG@10 {block['nDCG@10'][n]:.4f}"
                  f"   (n={block['n_scored'][n]})")

        for hk in [k for k in aps if k.startswith("hirewise")]:
            common = sorted(set(aps[hk]) & set(aps["tfidf"]))
            if len(common) < 3:
                continue
            s = {q: aps[hk][q] for q in common}
            b = {q: aps["tfidf"][q] for q in common}
            bs = mx.paired_bootstrap(s, b)
            bs["p_value"] = mx.paired_permutation_test(s, b)
            bs["meets_point"] = bs["rel_delta_pct"] >= args.threshold
            bs["meets_ci"] = bs["rel_ci_low_pct"] >= args.threshold
            block[f"{hk}_vs_tfidf"] = bs
            print(f"   {hk} vs TF-IDF: {bs['rel_delta_pct']:+.1f}% "
                  f"(95% CI {bs['rel_ci_low_pct']:+.1f}%..{bs['rel_ci_high_pct']:+.1f}%), "
                  f"p={bs['p_value']:.4f}")
            print(f"      >= {args.threshold:.0f}%: point={bs['meets_point']} "
                  f"CI-lower={bs['meets_ci']}")

        # head-to-head between the two model arms
        arms = sorted(k for k in aps if k.startswith("hirewise"))
        if len(arms) == 2:
            common = sorted(set(aps[arms[0]]) & set(aps[arms[1]]))
            if len(common) >= 3:
                s = {q: aps[arms[1]][q] for q in common}
                b = {q: aps[arms[0]][q] for q in common}
                hh = mx.paired_bootstrap(s, b)
                hh["p_value"] = mx.paired_permutation_test(s, b)
                block["finetuned_vs_base"] = hh
                print(f"   {arms[1]} vs {arms[0]}: {hh['rel_delta_pct']:+.1f}% "
                      f"(95% CI {hh['rel_ci_low_pct']:+.1f}%..{hh['rel_ci_high_pct']:+.1f}%), "
                      f"p={hh['p_value']:.4f}")
        print()
        report["results"][binar] = block

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), indent=2)
    print("wrote", args.out)


if __name__ == "__main__":
    main()
