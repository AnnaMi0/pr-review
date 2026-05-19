import os
import re
from typing import Literal

import requests
from github import Github
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from agent.llm import get_llm


@tool
def detect_language(code: str) -> str:
    """Detect the programming language of a code snippet based on syntax patterns."""
    code_lower = code.lower()
    signatures = {
        "python": ["def ", "import ", "print(", "elif ", ":#"],
        "javascript": ["const ", "let ", "var ", "=>", "console.log"],
        "typescript": ["interface ", ": string", ": number", ": boolean", "as "],
        "java": ["public class", "public static void", "System.out", "import java"],
        "go": ["func ", "package main", ":=", "fmt.Print"],
        "rust": ["fn main", "let mut", "println!", "use std"],
        "cpp": ["#include", "std::", "cout <<", "int main("],
    }
    scores = {lang: 0 for lang in signatures}
    for lang, patterns in signatures.items():
        for pattern in patterns:
            if pattern in code or pattern in code_lower:
                scores[lang] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "unknown"


@tool
def count_lines(code: str) -> dict:
    """Count total, blank, and comment lines in a code snippet."""
    lines = code.splitlines()
    total = len(lines)
    blank = sum(1 for l in lines if not l.strip())
    comment = sum(
        1 for l in lines
        if l.strip().startswith(("#", "//", "/*", "*", "'''", '"""'))
    )
    return {"total": total, "blank": blank, "comment": comment, "code": total - blank - comment}


@tool
def extract_functions(code: str) -> list[str]:
    """Extract function/method names defined in a Python or JavaScript code snippet."""
    import re
    patterns = [
        r"def\s+(\w+)\s*\(",           # Python
        r"function\s+(\w+)\s*\(",      # JS named function
        r"const\s+(\w+)\s*=\s*(?:async\s*)?\(",  # JS arrow
        r"(\w+)\s*\(.*\)\s*\{",        # generic
    ]
    names = []
    for pattern in patterns:
        names.extend(re.findall(pattern, code))
    return list(dict.fromkeys(names))  # deduplicate, preserve order


@tool
def fetch_pr_diff(pr_url: str) -> dict:
    """Fetch a GitHub PR's description, changed files, and raw diff from its URL.

    Returns a dict with keys: title, description, base_branch, head_branch,
    author, state, created_at, stats, changed_files (list), diff (raw string).
    On error returns {"error": "<message>"}.
    """
    match = re.match(r"https://github\.com/([^/]+)/([^/]+)/pull/(\d+)", pr_url.strip())
    if not match:
        return {"error": f"Invalid GitHub PR URL: {pr_url!r}"}

    owner, repo_name, pr_number = match.group(1), match.group(2), int(match.group(3))
    token = os.getenv("GITHUB_TOKEN")

    try:
        gh = Github(token)
        try:
            repo = gh.get_repo(f"{owner}/{repo_name}")
        except Exception as repo_exc:
            status = getattr(repo_exc, "status", None)
            if status == 404:
                tip = (
                    "Repository not found. Common causes:\n"
                    "  • Fine-grained PAT: the token must explicitly grant access to this repo "
                    "(GitHub → Settings → Developer settings → Personal access tokens → "
                    "Fine-grained tokens → select the repo under 'Repository access').\n"
                    "  • Classic PAT: needs the 'repo' scope.\n"
                    "  • Private repo: token must belong to a member with read access.\n"
                    f"  Parsed: owner='{owner}' repo='{repo_name}' pr={pr_number}"
                )
                return {"error": tip}
            raise
        pr = repo.get_pull(pr_number)

        changed_files = [
            {
                "filename": f.filename,
                "status": f.status,          # added | modified | removed | renamed
                "additions": f.additions,
                "deletions": f.deletions,
                "patch": f.patch or "",      # unified diff for this file
            }
            for f in pr.get_files()
        ]

        # Raw diff via GitHub media type (PyGithub has no direct accessor)
        headers = {"Accept": "application/vnd.github.diff"}
        if token:
            headers["Authorization"] = f"token {token}"
        diff_resp = requests.get(
            f"https://api.github.com/repos/{owner}/{repo_name}/pulls/{pr_number}",
            headers=headers,
            timeout=30,
        )
        raw_diff = diff_resp.text if diff_resp.ok else ""

        return {
            "title": pr.title,
            "description": pr.body or "",
            "base_branch": pr.base.ref,
            "head_branch": pr.head.ref,
            "author": pr.user.login,
            "state": pr.state,
            "created_at": pr.created_at.isoformat(),
            "stats": {
                "total_files": pr.changed_files,
                "total_additions": pr.additions,
                "total_deletions": pr.deletions,
            },
            "changed_files": changed_files,
            "diff": raw_diff,
        }
    except Exception as exc:
        return {"error": str(exc)}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_json_objects(text: str) -> list[dict]:
    """Return every valid JSON object found anywhere in text, including nested ones.

    Tries parsing from every '{' position so nested objects (e.g. individual
    findings inside a partially-truncated outer array) are found.
    """
    import json as _json
    objects: list[dict] = []
    i = 0
    while i < len(text):
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = _json.loads(text[i : j + 1])
                        if isinstance(obj, dict):
                            objects.append(obj)
                    except _json.JSONDecodeError:
                        pass
                    break
        i += 1
    return objects


def _recover_from_failed_generation(exc: Exception) -> dict | None:
    """Salvage complete findings from a truncated tool-call response.

    Groq echoes the raw (incomplete) JSON back in the error body; we scan it
    for every syntactically complete {…} block and filter for finding-shaped ones.
    """
    # Preferred: structured body dict (groq SDK stores this on the exception)
    raw: str | None = None
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        fg = body.get("error", {}).get("failed_generation", "")
        if fg:
            raw = fg

    # Fallback: scan the string representation
    if raw is None:
        err = str(exc)
        if "failed_generation" not in err:
            return None
        start = err.find("<function=")
        if start != -1:
            start = err.find("{", start)
        if start == -1:
            start = err.find('{"findings"')
        if start == -1:
            return None
        raw = err[start:]
    candidates = _extract_json_objects(raw)
    findings = [
        c for c in candidates
        if {"category", "description", "file", "severity", "suggestion"}.issubset(c)
    ][:15]

    if not findings:
        return None

    return {
        "findings": findings,
        "bugs_score": 5,
        "security_score": 5,
        "style_score": 5,
        "summary": f"Partial analysis — {len(findings)} findings recovered from truncated output.",
        "_partial": True,
    }


# ---------------------------------------------------------------------------
# Diff compression
# ---------------------------------------------------------------------------

def _compress_diff(diff: str, max_chars: int) -> tuple[str, bool]:
    """Reduce diff size without losing signal.

    Strategy (applied in order until the diff fits):
    1. Cap consecutive context lines to 3 per run — unchanged code between
       hunks is rarely useful but can be very long.
    2. If still over budget, hard-truncate at a line boundary and append a note.

    Changed lines (+/-) and all headers (@@, ---, +++) are always kept.
    """
    lines = diff.splitlines(keepends=True)
    out: list[str] = []
    ctx_run = 0

    for line in lines:
        is_header = line.startswith(("---", "+++", "diff ", "index ", "new file", "deleted file"))
        is_hunk   = line.startswith("@@")
        is_change = bool(line) and line[0] in ("+", "-") and not is_header

        if is_header or is_hunk:
            ctx_run = 0
            out.append(line)
        elif is_change:
            ctx_run = 0
            out.append(line)
        else:
            if ctx_run < 3:
                out.append(line)
            ctx_run += 1

    compressed = "".join(out)
    if len(compressed) <= max_chars:
        return compressed, False

    # Still over budget — truncate at the last complete line before the limit
    cut = compressed.rfind("\n", 0, max_chars)
    if cut == -1:
        cut = max_chars
    return compressed[:cut] + "\n[diff truncated — remaining changes omitted]\n", True


# ---------------------------------------------------------------------------
# Structured output schemas
# ---------------------------------------------------------------------------

class Finding(BaseModel):
    severity: Literal["high", "medium", "low"] = Field(
        description="Impact level of the finding"
    )
    category: Literal["bugs", "security", "style"] = Field(
        description="Which review category this belongs to"
    )
    file: str = Field(description="Filename where the issue appears, or 'unknown'")
    line: int | None = Field(None, description="Approximate line number if identifiable")
    description: str = Field(description="Clear explanation of the issue")
    suggestion: str = Field(description="Concrete fix or improvement")


class CombinedResult(BaseModel):
    """All three focus areas in one LLM call — fits within tight TPM budgets."""
    findings: list[Finding] = Field(description="All findings across bugs, security, and style")
    bugs_score: int     = Field(description="Bug quality score 1-10")
    security_score: int = Field(description="Security quality score 1-10")
    style_score: int    = Field(description="Style quality score 1-10")
    summary: str        = Field(description="One-paragraph overall assessment")


_COMBINED_SYSTEM_PROMPT = (
    "Expert code reviewer. Analyse the diff for three categories:\n"
    "bugs: logic errors, null dereferences, off-by-ones, race conditions.\n"
    "security: injection, hardcoded secrets, missing validation, insecure deps.\n"
    "style: naming, complexity, duplication, poor separation of concerns.\n"
    "Rules: only flag '+' lines. Max 15 findings total, high-severity first. "
    "If the same pattern repeats, report it once and note it is widespread. "
    "Score each category 1-10."
)


@tool
def analyze_code(diff: str, focus: str = "all") -> dict:
    """Analyse a code diff for bugs, security, and style in a single LLM call.

    Args:
        diff:  Unified diff string (e.g. from fetch_pr_diff).
        focus: Ignored — kept for API compatibility. Always runs all three areas.

    Returns a dict with keys: findings (list), bugs_score, security_score,
    style_score, summary. On error returns {"error": "<message>"}.
    """
    if not diff.strip():
        return {"error": "diff is empty."}

    max_chars = int(os.getenv("MAX_DIFF_CHARS", 12_000))
    diff_payload, truncated = _compress_diff(diff, max_chars)

    try:
        llm = get_llm(temperature=0, max_tokens=900).with_structured_output(CombinedResult)
        result: CombinedResult = llm.invoke([
            ("system", _COMBINED_SYSTEM_PROMPT),
            ("human", f"Analyse this diff:\n\n```diff\n{diff_payload}\n```"),
        ])
        data = result.model_dump()
        if truncated:
            data["_truncated"] = True
        return data
    except Exception as exc:
        recovered = _recover_from_failed_generation(exc)
        if recovered:
            if truncated:
                recovered["_truncated"] = True
            return recovered
        return {"error": str(exc)}


_SEVERITY_EMOJI = {"high": "🔴", "medium": "🟡", "low": "🟢"}
_RECOMMENDATION_EVENT = {
    "approve": "APPROVE",
    "request_changes": "REQUEST_CHANGES",
    "comment": "COMMENT",
}


@tool
def post_summary_review(
    pr_url: str,
    summary: str,
    recommendation: str,
    findings: list[dict],
) -> dict:
    """Post a markdown summary as the main GitHub PR review body, with inline comments where possible.

    Args:
        pr_url:         Full GitHub PR URL.
        summary:        Markdown text for the review body.
        recommendation: One of 'approve', 'request_changes', 'comment'.
        findings:       Finding dicts (file, line, description, suggestion, severity).
                        Findings with a valid line number become inline comments.

    Returns {"posted_inline": int, "skipped": int, "review_url": str} on success
    or {"error": str} on failure.
    """
    match = re.match(r"https://github\.com/([^/]+)/([^/]+)/pull/(\d+)", pr_url.strip())
    if not match:
        return {"error": f"Invalid GitHub PR URL: {pr_url!r}"}

    owner, repo_name, pr_number = match.group(1), match.group(2), int(match.group(3))
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        return {"error": "GITHUB_TOKEN is not set."}

    try:
        gh = Github(token)
        pr = gh.get_repo(f"{owner}/{repo_name}").get_pull(pr_number)
        commit_sha = pr.head.sha
        event = _RECOMMENDATION_EVENT.get(recommendation, "COMMENT")

        headers = {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        inline_comments: list[dict] = []
        skipped = 0
        for f in findings:
            file_path = f.get("file", "")
            line = f.get("line")
            severity = (f.get("severity") or "low").lower()
            emoji = _SEVERITY_EMOJI.get(severity, "⚪")
            body = (
                f"{emoji} **[{severity.upper()}]** {f.get('description', '')}\n\n"
                f"**Suggestion:** {f.get('suggestion', '')}"
            )
            if file_path and line is not None:
                inline_comments.append({
                    "path": file_path,
                    "line": int(line),
                    "side": "RIGHT",
                    "body": body,
                })
            else:
                skipped += 1

        attempts: list[dict] = []

        def _post(comments: list[dict], ev: str) -> requests.Response:
            r = requests.post(
                f"https://api.github.com/repos/{owner}/{repo_name}/pulls/{pr_number}/reviews",
                headers=headers,
                json={
                    "commit_id": commit_sha,
                    "body": summary,
                    "event": ev,
                    "comments": comments,
                },
                timeout=30,
            )
            attempts.append({
                "event": ev,
                "inline_comments": len(comments),
                "status": r.status_code,
                "ok": r.ok,
                "response": r.text[:400] if not r.ok else "",
            })
            return r

        resp = _post(inline_comments, event)

        # Inline comment line numbers must exist in the diff — fall back to body-only
        if not resp.ok and inline_comments:
            skipped += len(inline_comments)
            inline_comments = []
            resp = _post([], event)

        # GitHub blocks APPROVE/REQUEST_CHANGES on your own PR — fall back to COMMENT
        if not resp.ok and event != "COMMENT":
            event = "COMMENT"
            resp = _post([], event)

        if not resp.ok:
            return {
                "error": f"GitHub API {resp.status_code}: {resp.text[:300]}",
                "_attempts": attempts,
            }

        return {
            "posted_inline": len(inline_comments),
            "skipped": skipped,
            "review_url": resp.json().get("html_url", ""),
            "_attempts": attempts,
        }
    except Exception as exc:
        return {"error": str(exc)}


