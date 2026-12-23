"""
Recalibrate HireWise's similarity thresholds for a different encoder.

Method - quantile preservation. A threshold is a decision boundary on a
similarity distribution. Fine-tuning moved that distribution, so a threshold
copied across unchanged no longer means what it meant. For each threshold we
therefore:

  1. Rebuild the exact population of similarity values that threshold is
     compared against in production (skill label vs resume sentence, canonical
     skill vs canonical skill, category anchor vs JD sentence, ...).
  2. Find the quantile the old threshold occupied under the base model - i.e.
     how selective it actually was.
  3. Read the value at that same quantile under the new model.

That keeps each gate's selectivity identical and needs no labels, which matters
because there is no ground truth for "should these two skills match".

Hard negatives are a second, overriding constraint: known confusions such as
Java/JavaScript must stay below MATCH_THRESHOLD whatever the quantile says. If
quantile preservation would admit one, the report says so.

Usage:
    HIREWISE_MODEL=all-mpnet-base-v2 python benchmark/calibrate_thresholds.py \
        --data <dir> --dump benchmark/calib_base.npz
    python benchmark/calibrate_thresholds.py --data <dir> --dump benchmark/calib_ft.npz
    python benchmark/calibrate_thresholds.py --compare benchmark/calib_base.npz \
        benchmark/calib_ft.npz
"""
from __future__ import annotations

import argparse
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Thresholds as they stand, grouped by the comparison they gate.
THRESHOLDS = {
    # project/cert TEXT vs skill NAME is sentence-vs-phrase, so it belongs with
    # skill_vs_text; only canonical-name vs canonical-name is skill_vs_skill.
    "skill_vs_text":      [("SKILL_THRESHOLD", 0.55),
                           ("proj_skill_floor", 0.25)],
    "skill_vs_skill":     [("MATCH_THRESHOLD", 0.70),
                           ("cert_skill_floor", 0.30)],
    "edu_vs_text":        [("EDU_THRESHOLD", 0.60)],
    "catanchor_vs_jd":    [("CONFIDENCE_THRESHOLD", 0.25)],
    "respanchor_vs_text": [("resp_anchor_gate", 0.35),
                           ("cert_qual_gate", 0.42),
                           ("proj_resp_gate", 0.45),
                           ("exp_pair_gate", 0.50)],
    "expanchor_vs_text":  [("exp_anchor_gate", 0.30)],
}

# Pairs that must NOT be treated as satisfying each other.
HARD_NEGATIVES = [
    ("Java", "JavaScript"), ("R", "Ruby"), ("C#", "C++"),
    ("AWS", "Azure"), ("Angular", "React"), ("MySQL", "MongoDB"),
    ("TypeScript", "Java"), ("PHP", "Python"),
]


def _unit(a: np.ndarray) -> np.ndarray:
    return a / (np.linalg.norm(a, axis=-1, keepdims=True) + 1e-10)


def dump(data_dir: str, out: str, n_resumes: int = 30, n_jds: int = 20) -> None:
    import dataset as ds
    from jobs import categorizer as cz
    from jobs import skills_extractor as sx
    from jobs.model_loader import get_model, model_id

    model = get_model()
    print(f"[calibrate] dumping distributions for {model_id()}", flush=True)

    queries = ds.load_queries([os.path.join(data_dir, "test.csv")])
    queries.sort(key=lambda q: q.qid)
    jds = [q.jd_text for q in queries[:n_jds]]
    resumes: list[str] = []
    for q in queries:
        for r in q.candidates.values():
            if len(resumes) < n_resumes:
                resumes.append(r)
    print(f"  sample: {len(jds)} JDs, {len(resumes)} resumes", flush=True)

    def sentences(text: str) -> list[str]:
        parts = re.split(r"[.!?\n]+", text.lower())
        return [p.strip() for p in parts if len(p.strip()) > 3]

    res_sents = [s for r in resumes for s in sentences(r)][:4000]
    jd_sents = [s for j in jds for s in sentences(j)][:2000]
    print(f"  sentences: {len(res_sents)} resume, {len(jd_sents)} JD", flush=True)

    res_emb = _unit(model.encode(res_sents, convert_to_numpy=True, show_progress_bar=False))
    jd_emb = _unit(model.encode(jd_sents, convert_to_numpy=True, show_progress_bar=False))

    bag = {}

    # 1. skill label vs resume text - per label, the max over sentences
    sx._build_skill_database()
    skill_emb = _unit(np.asarray(sx._skill_embeddings))
    bag["skill_vs_text"] = (skill_emb @ res_emb.T).max(axis=1)

    # 2. canonical skill vs canonical skill - the off-diagonal pairs
    canon = sorted({n for cat in sx.ALL_SKILL_CATEGORIES.values() for n in cat})
    canon_emb = _unit(model.encode(canon, convert_to_numpy=True, show_progress_bar=False))
    sim = canon_emb @ canon_emb.T
    iu = np.triu_indices(len(canon), k=1)
    bag["skill_vs_skill"] = sim[iu]
    bag["_canon"] = np.array(canon)
    bag["_hardneg"] = np.array([
        float(sim[canon.index(a), canon.index(b)])
        for a, b in HARD_NEGATIVES if a in canon and b in canon
    ])
    bag["_hardneg_names"] = np.array([
        f"{a}|{b}" for a, b in HARD_NEGATIVES if a in canon and b in canon
    ])

    # 3. education label vs resume text
    sx._build_education_semantic_db()
    edu_emb = _unit(np.asarray(sx._edu_embeddings))
    bag["edu_vs_text"] = (edu_emb @ res_emb.T).max(axis=1)

    # 4. category anchors vs JD sentences - per sentence, its best category
    anchors = _unit(cz._build_anchor_embeddings(model))
    bag["catanchor_vs_jd"] = (anchors @ jd_emb.T).max(axis=0)

    # 5/6. responsibility and experience anchors vs text
    for key, phrases in (("respanchor_vs_text", sx.RESPONSIBILITY_ANCHORS),
                         ("expanchor_vs_text", sx.EXPERIENCE_ANCHORS)):
        a = _unit(model.encode(list(phrases), convert_to_numpy=True, show_progress_bar=False))
        bag[key] = (a @ res_emb.T).max(axis=0)

    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    np.savez_compressed(out, model=np.array([model_id()]), **bag)
    for k, v in bag.items():
        if not k.startswith("_"):
            print(f"  {k:22s} n={len(v):6d}  mean {v.mean():.4f}  p50 {np.median(v):.4f}")
    print("wrote", out)


def compare(base_path: str, ft_path: str, out_md: str | None) -> None:
    b, f = np.load(base_path, allow_pickle=True), np.load(ft_path, allow_pickle=True)
    print(f"base      : {b['model'][0]}")
    print(f"fine-tuned: {f['model'][0]}\n")

    rows = []
    print(f"{'threshold':<22}{'old':>7}{'quantile':>10}{'new':>8}{'shift':>8}")
    print("-" * 55)
    for pop, items in THRESHOLDS.items():
        bv, fv = np.sort(b[pop]), np.sort(f[pop])
        for name, old in items:
            q = float((bv < old).mean())                      # selectivity under base
            new = float(np.quantile(fv, q)) if 0 < q < 1 else old
            new_r = round(new, 2)
            rows.append((name, old, q, new_r, pop))
            print(f"{name:<22}{old:>7.2f}{q*100:>9.1f}%{new_r:>8.2f}{new_r-old:>+8.2f}")

    # hard-negative constraint on MATCH_THRESHOLD
    match_new = next(r[3] for r in rows if r[0] == "MATCH_THRESHOLD")
    names = [str(x) for x in f["_hardneg_names"]]
    hb, hf = b["_hardneg"], f["_hardneg"]
    print("\nhard negatives (must stay BELOW MATCH_THRESHOLD)")
    print(f"{'pair':<26}{'base':>8}{'finetuned':>11}{'vs new':>9}")
    print("-" * 55)
    violations = []
    for nm, x, y in zip(names, hb, hf):
        flag = "OK" if y < match_new else "ADMITTED"
        if y >= match_new:
            violations.append((nm, float(y)))
        print(f"{nm:<26}{x:>8.4f}{y:>11.4f}{flag:>9}")

    if violations:
        needed = max(v for _, v in violations)
        print(f"\n  {len(violations)} hard negative(s) would be admitted at {match_new:.2f}.")
        print(f"  MATCH_THRESHOLD must exceed {needed:.4f} to exclude them -> "
              f"recommend {np.ceil((needed + 0.005) * 100) / 100:.2f}")
    else:
        print(f"\n  all hard negatives excluded at MATCH_THRESHOLD = {match_new:.2f}")

    bs_, fs_ = b["catanchor_vs_jd"].std(), f["catanchor_vs_jd"].std()
    ratio = float(fs_ / bs_)
    print(f"\ncategory-anchor scale: base sd {bs_:.4f} -> fine-tuned sd {fs_:.4f} "
          f"(x{ratio:.3f})")
    print("offsets on that scale rescale by the same factor:")
    for nm, old in (("MULTI_LABEL_MARGIN", 0.05), ("CONTEXT_BOOST", 0.15)):
        print(f"  {nm:<20}{old:>7.2f}  ->  {round(old * ratio, 2):>5.2f}")

    if out_md:
        with open(out_md, "w", encoding="utf-8") as fh:
            fh.write("| threshold | population | old | base quantile | recalibrated |\n")
            fh.write("|---|---|---|---|---|\n")
            for name, old, q, new, pop in rows:
                fh.write(f"| `{name}` | {pop} | {old:.2f} | {q*100:.1f}% | **{new:.2f}** |\n")
            fh.write("\n| hard negative | base | fine-tuned |\n|---|---|---|\n")
            for nm, x, y in zip(names, hb, hf):
                fh.write(f"| {nm.replace('|', ' / ')} | {x:.4f} | {y:.4f} |\n")
        print("\nwrote", out_md)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data")
    ap.add_argument("--dump")
    ap.add_argument("--compare", nargs=2, metavar=("BASE", "FT"))
    ap.add_argument("--report")
    a = ap.parse_args()
    if a.compare:
        compare(a.compare[0], a.compare[1], a.report)
    else:
        dump(a.data, a.dump)
