"""
Calls the HireWise pipeline exactly as ResumeAnalyzeView does, minus HTTP.

Fidelity notes:
  * The JD is categorised first and `job_text` is rebuilt from the surviving
    category sentences, because that is what the live view feeds to every
    compare_* function. Scoring the raw JD text instead would measure a
    pipeline the product does not run.
  * `_compute_rank_score` reads only the six analysis dicts, so categorize() on
    the *resume* and compare_overviews() are skipped: they feed the UI, not the
    rank score. This is a speed-up with no effect on the ranking.
  * Per-JD and per-resume work is memoised. The dataset repeats 643 resumes
    across 7915 pairs, so this removes most redundant encoding.
"""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Tuple

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

# The Colab bundle ships a GPU-aware, caching loader and a Django-free copy of
# the scoring functions. Install them before jobs.* is imported, so that
# categorizer/skills_extractor bind to the fast loader rather than the
# production singleton. Falls back to the Django path when running in the repo.
_COLAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "colab")
if os.environ.get("HIREWISE_FAST_LOADER") == "1" and os.path.isdir(_COLAB):
    if _COLAB not in sys.path:
        sys.path.insert(0, _COLAB)
    import fast_model_loader  # noqa: E402

    sys.modules["jobs.model_loader"] = fast_model_loader
    from scoring import _compute_rank_score  # noqa: E402
else:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
    import django  # noqa: E402

    django.setup()
    from jobs.views import _compute_rank_score  # noqa: E402

from jobs.categorizer import categorize  # noqa: E402
from jobs.skills_extractor import (  # noqa: E402
    compare_certifications_with_job,
    compare_education,
    compare_experience,
    compare_projects_with_job,
    compare_responsibilities,
    compare_skills,
    extract_certifications,
    extract_projects,
)

class HireWiseRanker:
    name = "hirewise"

    def __init__(self) -> None:
        self._jd_cache: Dict[str, str] = {}
        self._resume_cache: Dict[str, Tuple[list, list]] = {}

    def job_text(self, qid: str, jd_raw: str) -> str:
        if qid not in self._jd_cache:
            cjd = categorize(jd_raw)
            self._jd_cache[qid] = "\n".join(s for v in cjd.values() for s in v)
        return self._jd_cache[qid]

    def _resume_parts(self, rid: str, resume_text: str):
        if rid not in self._resume_cache:
            self._resume_cache[rid] = (
                extract_projects(resume_text),
                extract_certifications(resume_text),
            )
        return self._resume_cache[rid]

    def score(self, qid: str, jd_raw: str, rid: str, resume_text: str) -> Tuple[float, dict]:
        jt = self.job_text(qid, jd_raw)
        projects, certs = self._resume_parts(rid, resume_text)

        analysis = {
            "skill_analysis": compare_skills(
                jt, resume_text, projects=projects, certifications=certs
            ),
            "responsibility_analysis": compare_responsibilities(
                jt, resume_text, projects=projects
            ),
            "education_analysis": compare_education(jt, resume_text),
            "experience_analysis": compare_experience(jt, resume_text),
            "certification_analysis": compare_certifications_with_job(
                resume_text, jt, extracted_certs=certs
            ),
            "project_analysis": compare_projects_with_job(
                resume_text, jt, extracted_projects=projects
            ),
        }
        rank_score, breakdown = _compute_rank_score(analysis)
        return float(rank_score), breakdown
