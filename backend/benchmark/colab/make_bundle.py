"""Zip the minimum code needed to run the evaluation in Colab.

Only the three Django-free pipeline modules go in; views.py, serializers.py and
models.py are left out because the scoring functions they hold were lifted into
colab/scoring.py. Run from the backend directory:  python benchmark/colab/make_bundle.py
"""
import os
import zipfile

BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(BACKEND, "benchmark", "colab", "hirewise_eval_bundle.zip")

FILES = [
    "jobs/__init__.py",
    "jobs/model_loader.py",
    "jobs/categorizer.py",
    "jobs/skills_extractor.py",
    "benchmark/__init__.py",
    "benchmark/dataset.py",
    "benchmark/metrics.py",
    "benchmark/baselines.py",
    "benchmark/hirewise_ranker.py",
    "benchmark/run_eval.py",
    "benchmark/colab/scoring.py",
    "benchmark/colab/fast_model_loader.py",
    "benchmark/colab/combine.py",
]

def main():
    missing = [f for f in FILES if not os.path.exists(os.path.join(BACKEND, f))]
    if missing:
        raise SystemExit("missing: " + ", ".join(missing))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(os.path.join(BACKEND, f), f)
    size = os.path.getsize(OUT) / 1024
    print(f"wrote {OUT}  ({size:.0f} KB, {len(FILES)} files)")

if __name__ == "__main__":
    main()
