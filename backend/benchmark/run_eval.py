"""
HireWise vs lexical-baseline evaluation.

  python benchmark/run_eval.py --data <dir> [--splits test,train] [--domains it]
                               [--max-pool 20] [--systems tfidf,bm25,random,hirewise]
                               [--out benchmark/results]

HireWise scores are checkpointed to a JSONL cache keyed by (qid, rid), so an
interrupted run resumes instead of restarting. Baselines are cheap and are
recomputed each time.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dataset as ds  # noqa: E402
import metrics as mx  # noqa: E402
from baselines import BM25Baseline, RandomBaseline, TfidfBaseline  # noqa: E402


def load_cache(path: str) -> Dict[str, float]:
    cache: Dict[str, float] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cache[f"{rec['qid']}|{rec['rid']}"] = rec["score"]
    return cache


def score_hirewise(queries: List[ds.Query], cache_path: str) -> Dict[str, Dict[str, float]]:
    from hirewise_ranker import HireWiseRanker

    cache = load_cache(cache_path)
    ranker = HireWiseRanker()
    total = sum(len(q.candidates) for q in queries)
    done = 0
    started = time.time()
    run: Dict[str, Dict[str, float]] = {}

    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "a", encoding="utf-8") as sink:
        for q in queries:
            run[q.qid] = {}
            for rid, resume_text in q.candidates.items():
                key = f"{q.qid}|{rid}"
                if key in cache:
                    run[q.qid][rid] = cache[key]
                else:
                    score, breakdown = ranker.score(q.qid, q.jd_text, rid, resume_text)
                    run[q.qid][rid] = score
                    sink.write(json.dumps({
                        "qid": q.qid, "rid": rid, "score": score, "breakdown": breakdown,
                    }) + "\n")
                    sink.flush()
                done += 1
                if done % 10 == 0 or done == total:
                    el = time.time() - started
                    rate = done / el if el > 0 else 0
                    eta = (total - done) / rate / 60 if rate > 0 else 0
                    print(f"  hirewise {done}/{total}  {rate:.2f} pair/s  ETA {eta:.0f} min",
                          flush=True)
    return run


def score_lexical(queries: List[ds.Query], model) -> Dict[str, Dict[str, float]]:
    run: Dict[str, Dict[str, float]] = {}
    for q in queries:
        rids = list(q.candidates)
        scores = model.score_many(q.jd_text, [q.candidates[r] for r in rids])
        run[q.qid] = dict(zip(rids, scores))
    return run


def evaluate(runs, queries, binarisation):
    qrels = {q.qid: q.labels for q in queries}
    return {
        name: mx.per_query_ap(run, qrels, binarisation) for name, run in runs.items()
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="directory holding test.csv / train.csv")
    ap.add_argument("--splits", default="test")
    ap.add_argument("--domains", default="all",
                    help="comma list of it,non_it,mixed,unclear or 'all'")
    ap.add_argument("--min-pool", type=int, default=5)
    ap.add_argument("--max-pool", type=int, default=0, help="0 = no cap")
    ap.add_argument("--max-queries", type=int, default=0)
    ap.add_argument("--systems", default="tfidf,bm25,random")
    ap.add_argument("--out", default="benchmark/results")
    ap.add_argument("--threshold", type=float, default=15.0,
                    help="required relative MAP improvement, percent")
    ap.add_argument("--model-tag", default="",
                    help="names the HireWise arm (e.g. base, finetuned); keeps "
                         "each arm's score cache and run label separate")
    args = ap.parse_args()

    paths = [os.path.join(args.data, f"{s}.csv") for s in args.splits.split(",")]
    queries = ds.load_queries(paths, min_candidates=args.min_pool)

    if args.domains != "all":
        keep = set(args.domains.split(","))
        queries = [q for q in queries if q.domain in keep]
    queries.sort(key=lambda q: q.qid)        # deterministic
    if args.max_pool:
        for q in queries:
            if len(q.candidates) > args.max_pool:
                # keep a deterministic slice; identical pool for every system
                keep_ids = sorted(q.candidates)[: args.max_pool]
                q.candidates = {r: q.candidates[r] for r in keep_ids}
                q.labels = {r: q.labels[r] for r in keep_ids}
        queries = [q for q in queries if len(q.candidates) >= args.min_pool]
    if args.max_queries:
        queries = queries[: args.max_queries]

    print(ds.describe(queries))
    print()

    corpus = [q.jd_text for q in queries] + [
        t for q in queries for t in q.candidates.values()
    ]
    wanted = args.systems.split(",")
    runs: Dict[str, Dict[str, Dict[str, float]]] = {}

    if "tfidf" in wanted:
        print("scoring tfidf ...", flush=True)
        runs["tfidf"] = score_lexical(queries, TfidfBaseline(corpus))
    if "bm25" in wanted:
        print("scoring bm25 ...", flush=True)
        runs["bm25"] = score_lexical(queries, BM25Baseline(corpus))
    if "random" in wanted:
        print("scoring random ...", flush=True)
        runs["random"] = score_lexical(queries, RandomBaseline())
    if "hirewise" in wanted:
        mt = args.model_tag or "base"
        tag = f"{args.splits.replace(',', '-')}_{args.domains.replace(',', '-')}_{mt}"
        label = f"hirewise-{mt}"
        print(f"scoring {label} ...", flush=True)
        runs[label] = score_hirewise(
            queries, os.path.join(args.out, f"hirewise_scores_{tag}.jsonl")
        )
        try:
            import fast_model_loader
            print("  [cache]", fast_model_loader.cache_report(), flush=True)
        except Exception:
            pass

    os.makedirs(args.out, exist_ok=True)
    qrels = {q.qid: q.labels for q in queries}
    report: Dict[str, object] = {
        "config": vars(args),
        "n_queries": len(queries),
        "n_pairs": sum(len(q.candidates) for q in queries),
        "results": {},
    }

    for binar in ("strict", "lenient"):
        aps = {n: mx.per_query_ap(r, qrels, binar) for n, r in runs.items()}
        nds = {n: mx.per_query_ndcg(r, qrels, 10) for n, r in runs.items()}
        block: Dict[str, object] = {
            "n_scored_queries": len(next(iter(aps.values()))) if aps else 0,
            "MAP": {n: mx.mean(list(v.values())) for n, v in aps.items()},
            "nDCG@10": {n: mx.mean(list(v.values())) for n, v in nds.items()},
        }
        hw_keys = [k for k in aps if k.startswith("hirewise")]
        for hk in hw_keys:
            bs = mx.paired_bootstrap(aps[hk], aps["tfidf"])
            p = mx.paired_permutation_test(aps[hk], aps["tfidf"])
            bs["p_value"] = p
            bs["threshold_pct"] = args.threshold
            bs["meets_threshold_point_estimate"] = bs["rel_delta_pct"] >= args.threshold
            bs["meets_threshold_ci_lower_bound"] = bs["rel_ci_low_pct"] >= args.threshold
            block[f"{hk}_vs_tfidf"] = bs
        report["results"][binar] = block

        print(f"--- binarisation: {binar}  (queries scored: {block['n_scored_queries']}) ---")
        for n, v in sorted(block["MAP"].items(), key=lambda kv: -kv[1]):
            print(f"   MAP  {n:<10} {v:.4f}      nDCG@10 {block['nDCG@10'][n]:.4f}")
        for hk in [k for k in block if k.endswith("_vs_tfidf")]:
            b = block[hk]
            print(f"   {hk[:-9]} vs TF-IDF: {b['rel_delta_pct']:+.1f}% relative "
                  f"(95% CI {b['rel_ci_low_pct']:+.1f}% .. {b['rel_ci_high_pct']:+.1f}%), "
                  f"p={b['p_value']:.4f}")
            print(f"      >= {args.threshold:.0f}% point estimate: "
                  f"{b['meets_threshold_point_estimate']};  CI lower bound: "
                  f"{b['meets_threshold_ci_lower_bound']}")
        print()

    out_json = os.path.join(args.out, "report.json")
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print("wrote", out_json)


if __name__ == "__main__":
    main()
