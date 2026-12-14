"""
Loader for cnamuangtoun/resume-job-description-fit.

The dataset ships as flat (resume, JD, label) rows. MAP needs ranked lists, so
rows are grouped by exact JD text: each distinct JD becomes one query and the
resumes paired with it become its candidate pool. Measured on the test split:
1759 rows -> 71 queries / 477 distinct resumes, 69 queries with >=5 candidates.

Domain tagging exists because HireWise's ontology and category anchors are
IT-specific while this dataset spans many industries. The rule below is a fixed
keyword list applied to the JD text ONLY. It deliberately does not consult
HireWise's own extractor: filtering on what the system under test manages to
parse would select for queries it already handles and bias the result.
"""
from __future__ import annotations

import csv
import hashlib
import sys
from dataclasses import dataclass, field
from typing import Dict, List

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

LABELS = ("Good Fit", "Potential Fit", "No Fit")

# Pre-registered domain rule. Publish this list alongside the results.
IT_TERMS = (
    "python", "java", "javascript", "typescript", "react", "angular", "vue",
    "node.js", "nodejs", "django", "flask", "spring boot", ".net", "sql",
    "nosql", "postgres", "mysql", "mongodb", "aws", "azure", "gcp", "docker",
    "kubernetes", "terraform", "jenkins", "ci/cd", "devops", "microservice",
    "rest api", "graphql", "git", "linux", "software engineer", "software developer",
    "full stack", "fullstack", "backend", "front end", "frontend", "web developer",
    "machine learning", "data scientist", "data engineer", "tensorflow", "pytorch",
    "agile", "scrum", "sdlc", "object-oriented", "api development",
)
NON_IT_TERMS = (
    "nurse", "nursing", "patient care", "clinical", "phlebotom", "teacher",
    "classroom", "curriculum", "accountant", "accounts payable", "accounts receivable",
    "general ledger", "bookkeep", "audit", "tax return", "payroll", "attorney",
    "paralegal", "litigation", "retail", "cashier", "chef", "culinary", "server",
    "mechanic", "welder", "hvac", "plumb", "truck driver", "cdl", "warehouse",
    "forklift", "construction", "carpenter", "pharmacist", "pharmacy technician",
    "physical therap", "occupational therap", "dental", "veterinar", "social worker",
)

IT_MIN_HITS = 3  # distinct IT terms required before a JD counts as in-domain


@dataclass
class Query:
    qid: str
    jd_text: str
    domain: str                      # "it" | "non_it" | "mixed" | "unclear"
    candidates: Dict[str, str] = field(default_factory=dict)   # rid -> resume text
    labels: Dict[str, str] = field(default_factory=dict)       # rid -> label


def _hid(text: str, prefix: str) -> str:
    return prefix + hashlib.md5(text.strip().encode("utf-8")).hexdigest()[:12]


def tag_domain(jd_text: str) -> str:
    t = jd_text.lower()
    it_hits = sum(1 for k in IT_TERMS if k in t)
    non_hits = sum(1 for k in NON_IT_TERMS if k in t)
    if it_hits >= IT_MIN_HITS and non_hits == 0:
        return "it"
    if non_hits > 0 and it_hits < IT_MIN_HITS:
        return "non_it"
    if it_hits >= IT_MIN_HITS and non_hits > 0:
        return "mixed"
    return "unclear"


def load_queries(csv_paths: List[str], min_candidates: int = 5) -> List[Query]:
    """Group rows into queries, dropping pools too small to rank meaningfully.

    Passing several paths pools the splits. That is sound here only because
    nothing in this evaluation is trained on the data - both HireWise and the
    lexical baselines are unsupervised - and it buys a larger query set, which
    is what the significance test needs. Say so explicitly in the write-up.
    """
    queries: Dict[str, Query] = {}
    for path in csv_paths:
        with open(path, encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                jd, rs, lab = (row["job_description_text"], row["resume_text"], row["label"])
                if lab not in LABELS:
                    continue
                qid = _hid(jd, "q")
                rid = _hid(rs, "r")
                q = queries.get(qid)
                if q is None:
                    q = queries[qid] = Query(qid=qid, jd_text=jd, domain=tag_domain(jd))
                q.candidates[rid] = rs
                q.labels[rid] = lab
    return [q for q in queries.values() if len(q.candidates) >= min_candidates]


def describe(queries: List[Query]) -> str:
    from collections import Counter
    dom = Counter(q.domain for q in queries)
    pool = [len(q.candidates) for q in queries]
    labs = Counter(l for q in queries for l in q.labels.values())
    lines = [
        f"queries: {len(queries)}   candidate rows: {sum(pool)}   "
        f"distinct resumes: {len({r for q in queries for r in q.candidates})}",
        f"pool size: min {min(pool)}  median {sorted(pool)[len(pool)//2]}  max {max(pool)}",
        f"domains: {dict(dom)}",
        f"labels: {dict(labs)}",
    ]
    for name, table in (("strict", {"Good Fit"}), ("lenient", {"Good Fit", "Potential Fit"})):
        usable = sum(1 for q in queries if any(l in table for l in q.labels.values()))
        lines.append(f"queries with >=1 relevant ({name}): {usable}")
    return "\n".join(lines)
