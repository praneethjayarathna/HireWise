"""
Composite rank scoring, lifted verbatim from jobs/views.py.

The three functions below are pure dict arithmetic with no Django or DRF
dependency; they live in views.py only because that is where the HTTP handler
needed them. Copied here unchanged so the evaluation can run in Colab without
installing Django. If views.py changes, re-run tools/extract_scoring.py.
"""
from __future__ import annotations


def _education_graduated_score(edu: dict) -> float:
    """
    Smooth 5-step education score — no cliff edge.

    Gap between job requirement level and resume level:
      0  (meets/exceeds)   → 1.00
      1  (one level below) → 0.70
      2                    → 0.45
      3+                   → 0.15
    No stated requirement  → 0.75 (neutral)
    Matching major adds    +0.08 bonus (capped at 1.0)

    Education level values (from EDUCATION_LEVELS):
      Certificate=1, Associate=2, Bachelor's=3, Master's=4, PhD=5
    """
    job_h = edu.get('job_highest')
    res_h = edu.get('resume_highest')

    if not job_h or not (job_h.get('level_value') or 0):
        return 0.75  # no education requirement stated

    job_lv = job_h.get('level_value') or 0
    res_lv = (res_h.get('level_value') or 0) if res_h else 0

    gap = job_lv - res_lv
    if gap <= 0:
        base = 1.00
    elif gap == 1:
        base = 0.70
    elif gap == 2:
        base = 0.45
    else:
        base = 0.15

    if edu.get('matching_majors'):
        base = min(1.0, base + 0.08)

    return base


def _experience_graduated_score(exp: dict) -> float:
    """
    Smooth experience score — no cliff edge.

    Level gap (ordinal 0–6, where Entry=1 … Expert=6 per EXPERIENCE_PATTERNS):
      0  (meets/exceeds)    → 1.00
      1  (one level below)  → 0.75
      2                     → 0.50
      3                     → 0.30
      4+                    → 0.15
    No stated requirement   → 0.75 (neutral)
    """
    job_exp = exp.get('job_experience', {})
    res_exp = exp.get('resume_experience', {})

    job_lv = job_exp.get('level_value') or 0
    res_lv = res_exp.get('level_value') or 0

    if not job_lv:
        return 0.75  # no experience requirement stated

    gap = job_lv - res_lv
    if gap <= 0:
        return 1.00
    elif gap == 1:
        return 0.75
    elif gap == 2:
        return 0.50
    elif gap == 3:
        return 0.30
    else:
        return 0.15


def _compute_rank_score(analysis: dict, custom_weights: dict = None):
    """
    Composite ranking score (0–100) using similarity-weighted, graduated scoring.

    Section scores (all 0–1 before weighting):
      Skills        – weighted by JD skill importance; partial SBERT credit
      Duties        – mean cosine similarity across all JD responsibilities
      Education     – graduated 5-step scale (no cliff edge)
      Experience    – graduated scale (no cliff edge)
      Certifications – quality-weighted relevance; neutral 0.5 when JD doesn't require
      Projects      – average max-skill-similarity per project

    custom_weights (optional): dict with keys skills/responsibilities/education/
      experience/certifications/projects as raw numbers (any scale); they are
      normalised internally so they sum to 1.0.

    Weights (dynamic, used when custom_weights is None):
      Default            Skills 35%  Duties 25%  Edu 13%  Exp 10%  Cert  8%  Proj  9%
      Entry-level JD     Skills 35%  Duties 18%  Edu 15%  Exp  5%  Cert  5%  Proj 22%
      Cert-required JD   Skills 31%  Duties 25%  Edu 12%  Exp 10%  Cert 12%  Proj 10%
    """
    skill = analysis.get('skill_analysis', {})
    resp  = analysis.get('responsibility_analysis', {})
    edu   = analysis.get('education_analysis', {})
    exp   = analysis.get('experience_analysis', {})
    cert  = analysis.get('certification_analysis', {})
    proj  = analysis.get('project_analysis', {})

    # --- 1. Skills: JD-importance-weighted coverage with partial SBERT credit ---
    skill_score = skill.get(
        'weighted_effective_rate',
        skill.get('effective_match_rate', skill.get('match_rate', 0))
    ) / 100.0
    skill_score = max(0.0, min(1.0, skill_score))

    # --- 2. Responsibilities: mean cosine similarity across all JD duties ---
    mean_sim = resp.get('mean_similarity')
    if mean_sim is not None:
        resp_score = max(0.0, min(1.0, float(mean_sim)))
    else:
        resp_score = max(0.0, min(1.0,
            resp.get('effective_score', resp.get('score', 0)) / 100.0
        ))

    # --- 3. Education: graduated scale ---
    edu_score = _education_graduated_score(edu)

    # --- 4. Experience: graduated scale ---
    exp_score = _experience_graduated_score(exp)

    # --- 5. Certifications: quality-weighted, neutral when JD doesn't need them ---
    # When the JD doesn't require certs and the candidate has none, treat as
    # neutral (0.5) for the composite so they are not unfairly penalised.
    # The display score (quality_score) is always 0.0 in this case.
    cert_total = cert.get('total_certifications', 0)
    cert_jd_req = cert.get('jd_requires_certs', False)
    cert_raw = cert.get('quality_score')
    if cert_total == 0 and not cert_jd_req:
        cert_score = 0.5  # neutral: certs irrelevant for this JD
    elif cert_raw is not None:
        cert_score = max(0.0, min(1.0, float(cert_raw)))
    else:
        cert_score = max(0.0, min(1.0, cert.get('overall_match_score', 0) / 100.0))

    # --- 6. Projects: avg max-skill-similarity per project ---
    proj_raw = proj.get('quality_score')
    if proj_raw is not None:
        proj_score = max(0.0, min(1.0, float(proj_raw)))
    else:
        proj_score = max(0.0, min(1.0, proj.get('overall_match_score', 0) / 100.0))

    # --- Weight selection ---
    if custom_weights:
        raw = {
            'skills': float(custom_weights.get('skills', 35)),
            'resp':   float(custom_weights.get('responsibilities', 25)),
            'edu':    float(custom_weights.get('education', 13)),
            'exp':    float(custom_weights.get('experience', 10)),
            'cert':   float(custom_weights.get('certifications', 8)),
            'proj':   float(custom_weights.get('projects', 9)),
        }
        total = sum(raw.values()) or 1.0
        w = {k: v / total for k, v in raw.items()}
    else:
        job_lv = (exp.get('job_experience', {}) or {}).get('level_value') or 0
        cert_required = bool(cert.get('jd_requires_certs', False))

        if job_lv <= 1:
            w = {'skills': 0.35, 'resp': 0.18, 'edu': 0.15, 'exp': 0.05, 'cert': 0.05, 'proj': 0.22}
        elif cert_required:
            w = {'skills': 0.31, 'resp': 0.25, 'edu': 0.12, 'exp': 0.10, 'cert': 0.12, 'proj': 0.10}
        else:
            w = {'skills': 0.35, 'resp': 0.25, 'edu': 0.13, 'exp': 0.10, 'cert': 0.08, 'proj': 0.09}

    composite = (
        skill_score * w['skills'] +
        resp_score  * w['resp']   +
        edu_score   * w['edu']    +
        exp_score   * w['exp']    +
        cert_score  * w['cert']   +
        proj_score  * w['proj']
    )
    rank_score = round(composite * 100, 1)

    breakdown = {
        'skills':           round(skill_score * 100, 1),
        'responsibilities': round(resp_score * 100, 1),
        'education':        round(edu_score * 100, 1),
        'experience':       round(exp_score * 100, 1),
        'certifications':   round((float(cert_raw) if cert_raw is not None else 0.0) * 100, 1),
        'projects':         round(proj_score * 100, 1),
        'education_met':    bool(edu.get('meets_requirement', False)),
        'experience_met':   bool(exp.get('meets_requirement', False)),
        # Applied weights (as percentages, rounded) for UI transparency
        'weights': {
            'skills':           round(w['skills'] * 100, 1),
            'responsibilities': round(w['resp']   * 100, 1),
            'education':        round(w['edu']    * 100, 1),
            'experience':       round(w['exp']    * 100, 1),
            'certifications':   round(w['cert']   * 100, 1),
            'projects':         round(w['proj']   * 100, 1),
        },
    }
    return rank_score, breakdown
