"""
Lexical baselines for the HireWise evaluation.

The acceptance criterion is stated against TF-IDF, so `TfidfBaseline` is the
benchmark of record. `BM25Baseline` is included because a weak baseline is the
most common objection to a result like this: BM25 is the stronger lexical
competitor, and reporting it pre-empts the "you beat a straw man" critique.

Both are unsupervised. They see no labels, so fitting their corpus statistics
on the evaluation texts is legitimate and is what a deployed lexical ranker
would do. State this in the write-up.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Dict, List, Sequence

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

_TOKEN = re.compile(r"[a-z0-9+#.]+")


def tokenize(text: str) -> List[str]:
    """Lowercase word tokens, keeping +/#/. so c++, c#, node.js survive."""
    return [t.strip(".") for t in _TOKEN.findall(text.lower()) if t.strip(".")]


class TfidfBaseline:
    """Cosine similarity between TF-IDF vectors of the JD and the resume.

    Configured as a competent, not a deliberately weak, baseline: sublinear TF,
    English stop words, unigrams + bigrams, and L2-normalised vectors so the
    dot product is cosine.
    """

    name = "tfidf"

    def __init__(self, corpus: Sequence[str]):
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            stop_words="english",
            ngram_range=(1, 2),
            sublinear_tf=True,
            min_df=2,
            max_df=0.9,
            norm="l2",
            token_pattern=r"(?u)\b[a-zA-Z0-9+#.]{2,}\b",
        )
        self.vectorizer.fit(list(corpus))

    def score(self, jd_text: str, resume_text: str) -> float:
        v = self.vectorizer.transform([jd_text, resume_text])
        return float((v[0] @ v[1].T).toarray()[0, 0])

    def score_many(self, jd_text: str, resume_texts: Sequence[str]) -> List[float]:
        q = self.vectorizer.transform([jd_text])
        d = self.vectorizer.transform(list(resume_texts))
        return (d @ q.T).toarray().ravel().tolist()


class BM25Baseline:
    """Okapi BM25 with the resume as document and the JD as query."""

    name = "bm25"

    def __init__(self, corpus: Sequence[str], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        docs = [tokenize(t) for t in corpus]
        self.avgdl = sum(len(d) for d in docs) / max(1, len(docs))
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {
            term: math.log(1.0 + (n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def score(self, jd_text: str, resume_text: str) -> float:
        doc = tokenize(resume_text)
        if not doc:
            return 0.0
        tf = Counter(doc)
        dl = len(doc)
        total = 0.0
        for term in set(tokenize(jd_text)):
            if term not in tf:
                continue
            idf = self.idf.get(term)
            if idf is None:
                continue
            f = tf[term]
            total += idf * (f * (self.k1 + 1)) / (
                f + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
            )
        return total

    def score_many(self, jd_text: str, resume_texts: Sequence[str]) -> List[float]:
        return [self.score(jd_text, r) for r in resume_texts]


class RandomBaseline:
    """Score floor. A system must clear this comfortably for MAP to mean anything."""

    name = "random"

    def __init__(self, seed: int = 20251214):
        self.rng = np.random.default_rng(seed)

    def score_many(self, jd_text: str, resume_texts: Sequence[str]) -> List[float]:
        return self.rng.random(len(resume_texts)).tolist()
