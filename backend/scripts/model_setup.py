"""
Move the fine-tuned SBERT checkpoint between this machine and the Hugging Face Hub.

The checkpoint is ~419 MB and is excluded from git (see backend/.gitignore), so
the Hub is the canonical copy. One person runs `push` once; everyone else, and
every Colab session, runs `pull`.

    python scripts/model_setup.py pull                   # fetch into backend/fine-tuned-sbert/
    python scripts/model_setup.py push --private         # upload this machine's copy
    python scripts/model_setup.py status                 # what is here, what it resolves to

The repository id comes from HIREWISE_MODEL_REPO, or --repo. Set it once in
backend/.env (already git-ignored) so the loader and this script agree:

    HIREWISE_MODEL_REPO=your-username/hirewise-sbert

Pushing needs a write token: `hf auth login`, or HF_TOKEN in the environment.
Pulling a public repo needs no credentials.
"""

from __future__ import annotations

import argparse
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKPOINT_DIR = os.path.join(BACKEND, "fine-tuned-sbert")

# A sentence-transformers checkpoint is only usable with all of these present.
REQUIRED = [
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "modules.json",
    "config_sentence_transformers.json",
    os.path.join("1_Pooling", "config.json"),
]


def repo_id(cli_value: str | None) -> str:
    repo = cli_value or os.environ.get("HIREWISE_MODEL_REPO", "")
    if not repo:
        sys.exit(
            "No model repository configured.\n"
            "  Set HIREWISE_MODEL_REPO in backend/.env, or pass --repo <user>/<name>."
        )
    return repo


def missing_files(directory: str) -> list[str]:
    return [f for f in REQUIRED if not os.path.exists(os.path.join(directory, f))]


def human_size(directory: str) -> str:
    total = sum(
        os.path.getsize(os.path.join(root, f))
        for root, _, files in os.walk(directory)
        for f in files
    )
    return f"{total / 1e6:.0f} MB"


def cmd_status(args: argparse.Namespace) -> None:
    configured = os.environ.get("HIREWISE_MODEL_REPO") or "(not set)"
    print(f"checkpoint directory : {CHECKPOINT_DIR}")
    if os.path.isdir(CHECKPOINT_DIR):
        gaps = missing_files(CHECKPOINT_DIR)
        state = "complete" if not gaps else f"INCOMPLETE - missing {', '.join(gaps)}"
        print(f"local copy           : present, {human_size(CHECKPOINT_DIR)}, {state}")
    else:
        print("local copy           : absent (the app will fall back to all-mpnet-base-v2)")
    print(f"HIREWISE_MODEL_REPO  : {configured}")
    print(f"HIREWISE_MODEL       : {os.environ.get('HIREWISE_MODEL') or '(not set - loader uses the directory above)'}")


def cmd_pull(args: argparse.Namespace) -> None:
    from huggingface_hub import snapshot_download

    repo = repo_id(args.repo)
    if os.path.isdir(CHECKPOINT_DIR) and not missing_files(CHECKPOINT_DIR) and not args.force:
        print(f"Already present ({human_size(CHECKPOINT_DIR)}). Use --force to re-download.")
        return

    print(f"Downloading {repo} -> {CHECKPOINT_DIR}")
    snapshot_download(
        repo_id=repo,
        local_dir=CHECKPOINT_DIR,
        allow_patterns=["*.json", "*.safetensors", "*.txt", "*.md", "1_Pooling/*", "2_Normalize/*"],
    )
    gaps = missing_files(CHECKPOINT_DIR)
    if gaps:
        sys.exit(f"Download finished but these are still missing: {', '.join(gaps)}")
    print(f"Done: {human_size(CHECKPOINT_DIR)}. The app will now use the fine-tuned model.")


def cmd_push(args: argparse.Namespace) -> None:
    from huggingface_hub import HfApi

    repo = repo_id(args.repo)
    if not os.path.isdir(CHECKPOINT_DIR):
        sys.exit(f"Nothing to push: {CHECKPOINT_DIR} does not exist.")
    gaps = missing_files(CHECKPOINT_DIR)
    if gaps:
        sys.exit(f"Refusing to push an incomplete checkpoint - missing: {', '.join(gaps)}")

    api = HfApi()
    print(f"Uploading {human_size(CHECKPOINT_DIR)} to {repo} (private={args.private})")
    api.create_repo(repo_id=repo, repo_type="model", private=args.private, exist_ok=True)
    api.upload_folder(
        repo_id=repo,
        folder_path=CHECKPOINT_DIR,
        commit_message=args.message,
        ignore_patterns=["__pycache__/*", "*.pyc", ".git/*"],
    )
    print(f"Done. Others can now run: python scripts/model_setup.py pull")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pull", help="download the checkpoint from the Hub")
    p.add_argument("--repo")
    p.add_argument("--force", action="store_true", help="re-download even if complete")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("push", help="upload this machine's checkpoint to the Hub")
    p.add_argument("--repo")
    p.add_argument("--private", action="store_true", help="create the repo as private")
    p.add_argument("--message", default="Add fine-tuned HireWise SBERT checkpoint")
    p.set_defaults(func=cmd_push)

    p = sub.add_parser("status", help="show what is configured and present")
    p.set_defaults(func=cmd_status)

    args = ap.parse_args()
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(BACKEND, ".env"))
    except ImportError:
        pass
    args.func(args)


if __name__ == "__main__":
    main()
