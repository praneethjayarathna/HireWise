"""
Shared SBERT model singleton.

Both categorizer.py and skills_extractor.py import get_model from here so the
sentence-transformers model is loaded exactly once per process.

The app runs on the fine-tuned checkpoint in backend/fine-tuned-sbert/, which
was trained from all-mpnet-base-v2 with MultipleNegativesRankingLoss on short
skill-phrase pairs. Set HIREWISE_MODEL to override - the evaluation harness uses
that to score the stock model as a comparison arm.

Two wrinkles the loader has to absorb:

  * The checkpoint was saved by sentence-transformers 6.3.0, whose modules.json
    names classes under sentence_transformers.base.modules.*. Installing 5.4.1
    and loading it raises ModuleNotFoundError. _load_local() therefore rebuilds
    the module stack explicitly (Transformer -> mean Pooling -> Normalize, which
    is what the checkpoint's own config files specify) instead of trusting
    modules.json, so the same code works on either version.

  * The checkpoint is ~438 MB and is not in git. If it is absent we fall back to
    the stock model with a warning rather than failing at import time, so a fresh
    clone still boots.
"""

import os
import threading
import warnings

_model = None
_lock = threading.Lock()

BASE_MODEL = "all-mpnet-base-v2"

# backend/jobs/model_loader.py -> backend/fine-tuned-sbert
FINETUNED_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "fine-tuned-sbert",
)


def model_id() -> str:
    """The checkpoint this process will use: env override, else the fine-tuned dir."""
    override = os.environ.get("HIREWISE_MODEL")
    if override:
        return override
    if os.path.isdir(FINETUNED_DIR):
        return FINETUNED_DIR
    warnings.warn(
        f"Fine-tuned checkpoint not found at {FINETUNED_DIR}; "
        f"falling back to {BASE_MODEL}. Similarity thresholds in "
        f"skills_extractor.py are calibrated for the fine-tuned model.",
        RuntimeWarning,
        stacklevel=2,
    )
    return BASE_MODEL


def _load_local(path: str):
    """Build the module stack by hand so a 6.x modules.json loads under 5.x."""
    from sentence_transformers import SentenceTransformer

    try:
        from sentence_transformers import models as st_models
    except ImportError:  # 6.x moved them
        from sentence_transformers.sentence_transformer import modules as st_models

    transformer = st_models.Transformer(path)
    try:
        dim = transformer.get_embedding_dimension()
    except AttributeError:  # renamed in 6.x
        dim = transformer.get_word_embedding_dimension()

    return SentenceTransformer(
        modules=[
            transformer,
            st_models.Pooling(dim, pooling_mode="mean"),
            st_models.Normalize(),
        ]
    )


def get_model():
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from dotenv import load_dotenv

                load_dotenv()
                ident = model_id()
                if os.path.isdir(ident):
                    _model = _load_local(ident)
                else:
                    from sentence_transformers import SentenceTransformer

                    _model = SentenceTransformer(ident)
    return _model
