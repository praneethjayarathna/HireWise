# HireWise backend

Django + SBERT resume screening API.

## Setup

```bash
python -m venv venv && source venv/Scripts/activate   # Windows: venv\Scripts\activate
pip install -r ../requirements.txt
python manage.py migrate
python manage.py runserver
```

## The fine-tuned SBERT checkpoint

The app encodes with a fine-tuned `all-mpnet-base-v2` checkpoint that lives in
`backend/fine-tuned-sbert/`. It is **~419 MB and is not in git** — GitHub's free
Git-LFS tier covers 1 GB of storage and 1 GB of bandwidth per month, which two
clones would exhaust. The Hugging Face Hub holds the canonical copy.

**First time, on the machine that has the checkpoint:**

```bash
echo "HIREWISE_MODEL_REPO=<your-username>/hirewise-sbert" >> .env
hf auth login                                    # needs a write token
python scripts/model_setup.py push --private
```

**Everywhere else (including Colab):**

```bash
echo "HIREWISE_MODEL_REPO=<your-username>/hirewise-sbert" >> .env
python scripts/model_setup.py pull
python scripts/model_setup.py status             # confirm it landed
```

`.env` is git-ignored, so the repository id is set per machine.

### If the checkpoint is missing

`jobs/model_loader.py` falls back to stock `all-mpnet-base-v2` and emits a
`RuntimeWarning`. The app still boots, but **scores will not match**: the
similarity thresholds in `jobs/skills_extractor.py` are calibrated for the
fine-tuned distribution, which differs from the base model's in both directions
(short-phrase similarity sits higher, phrase-to-sentence similarity lower).
Treat a run without the checkpoint as unmeasured, not merely approximate.

### Choosing a different encoder

`HIREWISE_MODEL` overrides the checkpoint for one process — a Hub id or a local
path. The evaluation harness uses it to score the stock model as a comparison
arm:

```bash
HIREWISE_MODEL=all-mpnet-base-v2 python benchmark/run_eval.py ...
```

Note that the thresholds do not currently follow the model, so a base-model run
uses fine-tuned thresholds. Recalibrate with `benchmark/calibrate_thresholds.py`
before treating such a run as a fair comparison.

## Re-scoring stored analyses

The dashboard serves `ResumeAnalysis.analysis` straight from the database — it
never recomputes. After changing anything in `jobs/skills_extractor.py`,
`jobs/categorizer.py` or the weights in `_compute_rank_score`, stored rows keep
showing the old numbers until they are rewritten:

```bash
python manage.py rescore --dry-run       # show what would change
python manage.py rescore                 # rewrite every eligible row
python manage.py rescore --session 3     # one session
python manage.py rescore --id 90         # specific rows (repeatable)
```

Both the upload endpoint and this command go through
`jobs.views.analyse_resume_for_session`, so there is one definition of what a
score means and the two cannot drift.

Rows created before the `resume_text` field existed have no text to score and
are reported as skipped — upload those files once more and they become
re-scorable from then on.

## Evaluation

`benchmark/` ranks resumes per job description and compares HireWise against
TF-IDF and BM25. See `benchmark/colab/HireWise_Eval.ipynb` to run it on a GPU —
roughly 1–2 hours there versus around 21 on CPU.

Generated artefacts (`*.npz` threshold dumps, per-pair `*.jsonl` score caches,
the Colab bundle zip) are git-ignored; `report.json` and
`threshold_recalibration.md` are kept, as they are the record of a result.
