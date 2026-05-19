import sys
from pathlib import Path
from dotenv import load_dotenv

_ROOT = Path(__file__).parent
_env_file = _ROOT / ".env"
if not _env_file.exists():
    _env_file = _ROOT / ".env.example"
load_dotenv(_env_file)

from agent.graph import app  # noqa: E402 — load env before langchain imports


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print("Usage: python main.py <github-pr-url> [--post]")
        print("  --post   Actually post the review to GitHub (default: dry run)")
        sys.exit(0 if args else 1)

    pr_url  = args[0].strip()
    dry_run = "--post" not in args

    mode = "dry run" if dry_run else "POSTING to GitHub"
    print(f"Reviewing {pr_url} [{mode}] ...\n")

    result = app.invoke({"pr_url": pr_url, "retry_count": 0, "dry_run": dry_run})

    print("─" * 60)
    for msg in result.get("messages", []):
        print(f"[{msg.__class__.__name__}] {msg.content}")
    print("─" * 60)

    if result.get("review_url"):
        print(f"\nReview posted → {result['review_url']}")


if __name__ == "__main__":
    main()
