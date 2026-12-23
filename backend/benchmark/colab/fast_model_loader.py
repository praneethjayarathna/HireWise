"""
Drop-in replacement for jobs.model_loader, for the evaluation only.

Three differences from the production loader:

 1. Model selection. HIREWISE_MODEL picks the checkpoint, so the base and
    fine-tuned arms are the same code path with a different environment
    variable. The production loader hardcodes all-mpnet-base-v2.

 2. Device. Uses CUDA when available. 98-99% of per-pair wall time is
    model.encode(), so this is where the speed-up comes from.

 3. Exact-match embedding cache. The pipeline calls encode() 6-11 times per
    pair and re-encodes the same JD sentences on every call - measured at 45%
    redundancy across only 6 pairs sharing one JD, with individual JD
    sentences encoded 13-25 times. The cache is keyed by (checkpoint, text),
    so it is pure memoisation: identical model and identical string give a
    bitwise-identical vector. It changes no result. It also batches the misses
    into one encode() call, which suits the GPU better than many small calls.

Loading a checkpoint saved by sentence-transformers 6.x under 5.x fails with
ModuleNotFoundError on the module paths in modules.json. _load() rebuilds the
architecture explicitly instead of trusting that file, so the same code works
on either version.
"""
from __future__ import annotations

import os
import threading
from typing import Dict, List, Sequence

import numpy as np

_model = None
_lock = threading.Lock()
_cache: Dict[str, np.ndarray] = {}
STATS = {"hits": 0, "misses": 0, "calls": 0}

BASE_MODEL = "all-mpnet-base-v2"


def model_id() -> str:
    return os.environ.get("HIREWISE_MODEL", BASE_MODEL)


def _device() -> str:
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _load():
    from sentence_transformers import SentenceTransformer

    ident, dev = model_id(), _device()
    if os.path.isdir(ident):
        # Local checkpoint: build the module stack by hand so a 6.x-saved
        # modules.json does not break a 5.x install (and vice versa).
        try:
            from sentence_transformers import models as st_models
        except ImportError:
            from sentence_transformers.sentence_transformer import modules as st_models
        transformer = st_models.Transformer(ident)
        try:
            dim = transformer.get_embedding_dimension()
        except AttributeError:
            dim = transformer.get_word_embedding_dimension()
        stack = [transformer, st_models.Pooling(dim, pooling_mode="mean"), st_models.Normalize()]
        model = SentenceTransformer(modules=stack, device=dev)
    else:
        model = SentenceTransformer(ident, device=dev)
    print(f"[model_loader] {ident}  device={dev}  max_seq={model.max_seq_length}", flush=True)
    return model


class _CachedEncoder:
    """Wraps model.encode with an exact-match cache over input strings."""

    def __init__(self, model):
        self._model = model
        self._encode = model.encode
        self._prefix = model_id() + "\x00"

    def __call__(self, sentences, *args, **kwargs):
        single = isinstance(sentences, str)
        seq: List[str] = [sentences] if single else list(sentences)
        if not seq:
            return np.zeros((0, self._model.get_sentence_embedding_dimension()), dtype=np.float32)

        STATS["calls"] += 1
        keys = [self._prefix + s for s in seq]
        missing_idx = [i for i, k in enumerate(keys) if k not in _cache]
        STATS["hits"] += len(seq) - len(missing_idx)
        STATS["misses"] += len(missing_idx)

        if missing_idx:
            kwargs.setdefault("convert_to_numpy", True)
            kwargs.setdefault("show_progress_bar", False)
            fresh = self._encode([seq[i] for i in missing_idx], *args, **kwargs)
            fresh = np.asarray(fresh)
            for slot, i in enumerate(missing_idx):
                _cache[keys[i]] = fresh[slot]

        out = np.stack([_cache[k] for k in keys])
        return out[0] if single else out


def get_model():
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                model = _load()
                model.encode = _CachedEncoder(model)
                _model = model
    return _model


def cache_report() -> str:
    total = STATS["hits"] + STATS["misses"]
    rate = 100.0 * STATS["hits"] / total if total else 0.0
    return (f"encode calls {STATS['calls']}, strings {total}, "
            f"cache hits {STATS['hits']} ({rate:.1f}%), unique encoded {STATS['misses']}")


def reset_cache() -> None:
    _cache.clear()
    STATS.update(hits=0, misses=0, calls=0)
