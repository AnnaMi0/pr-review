import json
import os

from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field

from agent.llm import get_llm

from agent.state import ReviewState
from agent.tools import analyze_code, fetch_pr_diff, post_summary_review


# ---------------------------------------------------------------------------
# ingestor
# ---------------------------------------------------------------------------

def ingestor(state: ReviewState) -> dict:
    """Fetch PR metadata and unified diff from GitHub."""
    pr_data = fetch_pr_diff.invoke({"pr_url": state["pr_url"]})
    if "error" in pr_data:
        raise ValueError(f"ingestor: {pr_data['error']}")
    s = pr_data["stats"]
    return {
        "pr_data": pr_data,
        "messages": [AIMessage(content=(
            f"Fetched PR: \"{pr_data['title']}\" by @{pr_data['author']} "
            f"({s['total_files']} files · +{s['total_additions']} / -{s['total_deletions']})"
        ))],
    }


# ---------------------------------------------------------------------------
# analyser
# ---------------------------------------------------------------------------

def analyser(state: ReviewState) -> dict:
    """Run a single combined LLM call covering bugs, security, and style."""
    diff = state["pr_data"]["diff"]
    result = analyze_code.invoke({"diff": diff, "focus": "all"})

    if "error" in result:
        raise RuntimeError(f"Analysis failed: {result['error']}")

    all_findings: list[dict] = result.get("findings", [])
    score_parts = [
        f"bugs {result.get('bugs_score', '?')}/10",
        f"security {result.get('security_score', '?')}/10",
        f"style {result.get('style_score', '?')}/10",
    ]
    truncation_note = " [diff truncated]" if result.get("_truncated") else ""

    retry = state.get("retry_count", 0)
    prefix = f"[retry {retry}] " if retry else ""
    return {
        "findings": all_findings,
        "messages": [AIMessage(content=(
            f"{prefix}Analyser: {len(all_findings)} findings — "
            f"{', '.join(score_parts)}{truncation_note}"
        ))],
    }


# ---------------------------------------------------------------------------
# critic
# ---------------------------------------------------------------------------

class _CriticOutput(BaseModel):
    score: int = Field(description="Overall review quality score 1–10")
    reason: str = Field(description="One sentence justifying the score")
    improvement_areas: list[str] = Field(
        description="Focus areas needing deeper analysis (empty when score >= 6)"
    )


def critic(state: ReviewState) -> dict:
    """Score findings 1–10; increment retry_count so the router can gate loops."""
    findings = state["findings"]
    llm = get_llm(temperature=0).with_structured_output(_CriticOutput)

    result: _CriticOutput = llm.invoke([
        (
            "system",
            "You are a senior engineering lead assessing automated code-review findings. "
            "Score 1–5: findings are shallow or miss obvious issues. "
            "Score 6–10: findings are thorough and actionable. "
            "If the score is below 6, name the specific areas that need deeper analysis.",
        ),
        (
            "human",
            f"Rate these {len(findings)} findings:\n\n{json.dumps(findings, indent=2)}",
        ),
    ])

    retry_count = state.get("retry_count", 0) + 1
    note = (
        f" · needs work on: {result.improvement_areas}" if result.score < 6 else ""
    )
    return {
        "score": result.score,
        "retry_count": retry_count,
        "messages": [AIMessage(content=(
            f"Critic: {result.score}/10 — {result.reason}{note}"
        ))],
    }


# ---------------------------------------------------------------------------
# summariser
# ---------------------------------------------------------------------------

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def summariser(state: ReviewState) -> dict:
    """Build a markdown PR summary and determine the review recommendation."""
    findings = state["findings"]
    score    = state.get("score") or 0

    high_n   = sum(1 for f in findings if (f.get("severity") or "").lower() == "high")
    medium_n = sum(1 for f in findings if (f.get("severity") or "").lower() == "medium")
    low_n    = sum(1 for f in findings if (f.get("severity") or "").lower() == "low")
    bugs_n   = sum(1 for f in findings if f.get("category") == "bugs")
    sec_n    = sum(1 for f in findings if f.get("category") == "security")
    style_n  = sum(1 for f in findings if f.get("category") == "style")

    top3 = sorted(
        findings,
        key=lambda x: _SEVERITY_ORDER.get((x.get("severity") or "low").lower(), 3),
    )[:3]

    if score >= 8 and high_n == 0:
        rec_label, rec_icon, rec_text = "approve",          "✅", "APPROVE"
    elif score < 6 or high_n > 0:
        rec_label, rec_icon, rec_text = "request_changes",  "🚫", "REQUEST CHANGES"
    else:
        rec_label, rec_icon, rec_text = "comment",          "💬", "NEEDS DISCUSSION"

    score_bar = "█" * score + "░" * (10 - score)

    md: list[str] = [
        "## 🔍 Automated Code Review",
        "",
        f"**Overall Score:** `{score}/10`  `{score_bar}`",
        "",
        "### 📊 Issues by Category",
        "",
        "| Category | Count |",
        "|---|---|",
        f"| 🐛 Bugs | {bugs_n} |",
        f"| 🔒 Security | {sec_n} |",
        f"| ✨ Style | {style_n} |",
        f"| **Total** | **{len(findings)}** |",
        "",
        f"**By Severity:** 🔴 High: {high_n}  🟡 Medium: {medium_n}  🟢 Low: {low_n}",
        "",
    ]

    if top3:
        md += ["### 🚨 Top Issues", ""]
        for i, f in enumerate(top3, 1):
            sev = (f.get("severity") or "low").upper()
            loc = f.get("file", "unknown")
            if f.get("line"):
                loc += f":{f['line']}"
            md.append(f"**{i}. [{sev}]** `{loc}`  ")
            md.append(f"> {f.get('description', '')}")
            if f.get("suggestion"):
                md.append(f">")
                md.append(f"> 💡 **Suggestion:** {f.get('suggestion', '')}")
            md.append("")

    md += [
        "---",
        f"### {rec_icon} Recommendation: {rec_text}",
        "",
        "*Generated by [LangGraph Code Review Agent](https://github.com)*",
    ]

    return {
        "summary_comment": "\n".join(md),
        "recommendation":  rec_label,
        "messages": [AIMessage(content=(
            f"Summariser: {rec_icon} {rec_text} — score {score}/10, "
            f"{len(findings)} findings ({high_n} high · {medium_n} medium · {low_n} low)"
        ))],
    }


# ---------------------------------------------------------------------------
# poster
# ---------------------------------------------------------------------------

def poster(state: ReviewState) -> dict:
    """Post the summary review to GitHub, or skip if dry_run=True."""
    summary        = state.get("summary_comment", "")
    recommendation = state.get("recommendation", "comment")
    findings       = state["findings"]

    if state.get("dry_run", False):
        high_n   = sum(1 for f in findings if (f.get("severity") or "").lower() == "high")
        medium_n = sum(1 for f in findings if (f.get("severity") or "").lower() == "medium")
        low_n    = sum(1 for f in findings if (f.get("severity") or "").lower() == "low")
        return {
            "review_url": "",
            "messages": [AIMessage(content=(
                f"Dry run — nothing posted. "
                f"{len(findings)} findings: "
                f"🔴 {high_n} high · 🟡 {medium_n} medium · 🟢 {low_n} low"
            ))],
        }

    result = post_summary_review.invoke({
        "pr_url":         state["pr_url"],
        "summary":        summary,
        "recommendation": recommendation,
        "findings":       findings,
    })

    attempts = result.get("_attempts", [])
    attempt_log = "; ".join(
        f"[{a['event']} {a['inline_comments']} inline → HTTP {a['status']}]"
        for a in attempts
    )

    if "error" in result:
        return {
            "post_status": result,
            "messages": [AIMessage(content=(
                f"Poster error: {result['error']}"
                + (f" | attempts: {attempt_log}" if attempt_log else "")
            ))],
        }

    inline  = result.get("posted_inline", 0)
    skipped = result.get("skipped", 0)
    rev_url = result.get("review_url", "")
    return {
        "review_url":  rev_url,
        "post_status": result,
        "messages": [AIMessage(content=(
            f"Posted review ({inline} inline, {skipped} skipped). "
            f"Attempts: {attempt_log}. "
            f"Review → {rev_url}"
        ))],
    }
