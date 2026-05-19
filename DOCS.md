# LangGraph Code Review Agent — Documentation

## Overview

An AI-powered code review agent built with **LangGraph** and **Groq** (free tier,
`llama-3.1-8b-instant`). Given a GitHub PR URL it fetches the diff, runs a single combined LLM
analysis covering bugs / security / style, critiques the findings quality, retries if needed, and
optionally posts structured inline comments back to the PR.

Google Gemini (`gemini-2.0-flash`) is supported as an alternative provider via the `LLM_PROVIDER`
env var.

---

## Project Structure

```
Coding-Agent/
├── main.py                  # CLI entry point
├── agent/
│   ├── state.py             # ReviewState (extends MessagesState)
│   ├── graph.py             # LangGraph StateGraph + conditional retry edge
│   ├── nodes.py             # ingestor · analyser · critic · poster
│   ├── llm.py               # LLM provider factory (Groq / Gemini)
│   └── tools.py             # LangChain @tool definitions + helpers
├── ui/
│   ├── streamlit_app.py     # Streamlit web UI (primary)
│   └── database.py          # SQLite review history
├── .env.example             # Environment variable template
├── requirements.txt         # Python dependencies
└── DOCS.md                  # This file
```

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

Rename `.env.example` to `.env` (or keep it as-is — the app falls back automatically):

```env
# Primary LLM provider
LLM_PROVIDER=groq
GROQ_API_KEY=...             # https://console.groq.com/  (free, no billing needed)
GROQ_MODEL=llama-3.1-8b-instant

# Max diff size per LLM call — keeps requests under free-tier token limits
MAX_DIFF_CHARS=12000

# Optional Gemini fallback (set LLM_PROVIDER=gemini to use)
GOOGLE_API_KEY=...
GEMINI_MODEL=gemini-2.0-flash

# GitHub token — needed to fetch private PRs and to post comments
GITHUB_TOKEN=...             # classic token with 'repo' scope, or fine-grained PAT

# Optional LangSmith tracing
LANGCHAIN_TRACING_V2=false
LANGSMITH_API_KEY=...
LANGCHAIN_PROJECT=code-review-agent
```

### 3. Run

```bash
# Streamlit UI
streamlit run ui/streamlit_app.py

# CLI
python main.py https://github.com/owner/repo/pull/42
```

---

## Architecture

### Agent Graph (`agent/graph.py`)

```
START
  │
  ▼
ingestor ──► analyser ──► critic ──► (score < 6 AND retries left?) ──► analyser  (loop)
                                │
                                └──► (score >= 6 OR max retries) ──► summariser ──► poster ──► END
```

`MAX_RETRIES = 2` — the analyser runs at most **3 times** (1 initial + up to 2 retries).

The router is implemented with `add_conditional_edges` on the `critic` node; the routing function
`_route_critic` returns `"analyser"` or `"summariser"` based on the score and retry count.

### State (`agent/state.py`)

Extends LangGraph's built-in `MessagesState` (which provides an `add_messages` reducer so message
history accumulates across nodes without overwriting).

```python
class ReviewState(MessagesState):
    pr_url: str           # input — GitHub PR URL
    pr_data: dict         # set by ingestor — full PR metadata + diff
    findings: list[dict]  # replaced by analyser on each run
    score: int            # set by critic — overall quality 1-10
    retry_count: int      # incremented by critic; gates the retry loop
    summary_comment: str  # set by summariser — markdown review body
    recommendation: str   # set by summariser — "approve" | "request_changes" | "comment"
    review_url: str       # set by poster — URL of the posted GitHub review
    dry_run: bool         # if True, poster skips the GitHub API call
```

---

## Nodes (`agent/nodes.py`)

### `ingestor`

Calls `fetch_pr_diff` with `state["pr_url"]`. Raises `ValueError` on error.
Writes `pr_data` (title, author, stats, diff, changed files) to state.

### `analyser`

Issues a **single combined LLM call** covering all three review areas (bugs, security, style)
via `analyze_code(diff, focus="all")`. Using one call instead of three parallel calls keeps the
request within Groq's free-tier token-per-minute (TPM) budget.

The diff is passed through `_compress_diff` before the call (see Tools section).

On retry, `findings` is **replaced** (not appended) because the field has no reducer annotation.

### `critic`

Uses `get_llm().with_structured_output(_CriticOutput)` to score the findings 1–10.

```python
class _CriticOutput(BaseModel):
    score: int                    # 1–10
    reason: str                   # one-sentence justification
    improvement_areas: list[str]  # empty when score >= 6
```

Increments `retry_count` every run. The routing function then decides whether to loop back.

### `summariser`

Runs after critic approves the findings (no LLM call — fast, zero extra token cost).

Computes stats from `state["findings"]`:
- Counts per category (bugs / security / style) and per severity (high / medium / low)
- Picks the top 3 findings sorted by severity
- Determines a recommendation using these rules:

| Condition | Recommendation |
|---|---|
| score ≥ 8 **and** no high findings | ✅ APPROVE |
| score < 6 **or** any high finding | 🚫 REQUEST CHANGES |
| otherwise | 💬 NEEDS DISCUSSION |

Builds a structured markdown comment and writes `summary_comment` and `recommendation` to state.

### `poster`

If `state["dry_run"]` is `True`, skips the GitHub API call and logs a findings summary.

Otherwise calls `post_summary_review` with the summary markdown, recommendation, and findings.
Writes `review_url` to state.

---

## LLM Provider (`agent/llm.py`)

```python
get_llm(temperature=0, max_tokens=None) -> BaseChatModel
```

Returns a `ChatGroq` or `ChatGoogleGenerativeAI` instance based on the `LLM_PROVIDER` env var.
Centralising this means swapping providers requires only a one-line env change.

| `LLM_PROVIDER` | Model env var | Default model |
|---|---|---|
| `groq` (default) | `GROQ_MODEL` | `llama-3.1-8b-instant` |
| `gemini` | `GEMINI_MODEL` | `gemini-2.0-flash` |

---

## Tools (`agent/tools.py`)

### `detect_language(code) → str`

Heuristically identifies the programming language using keyword scoring.
Supported: Python, JavaScript, TypeScript, Java, Go, Rust, C++. Returns `"unknown"` on no match.

### `count_lines(code) → dict`

Returns `{"total", "blank", "comment", "code"}` counts.

### `extract_functions(code) → list[str]`

Extracts function/method names from Python and JavaScript/TypeScript via regex. Deduplicates and
preserves order.

---

### `fetch_pr_diff(pr_url) → dict`

Fetches GitHub PR metadata and the full unified diff.

**Input:** `https://github.com/owner/repo/pull/42`

**Returns:**
```json
{
  "title": "Fix login bug",
  "description": "...",
  "base_branch": "main",
  "head_branch": "fix/login",
  "author": "username",
  "state": "open",
  "created_at": "2026-05-18T10:00:00",
  "stats": { "total_files": 3, "total_additions": 40, "total_deletions": 12 },
  "changed_files": [
    { "filename": "src/auth.py", "status": "modified", "additions": 20,
      "deletions": 5, "patch": "@@ -10,5 +10,8 @@..." }
  ],
  "diff": "<full unified diff>"
}
```

**Token:** Uses `GITHUB_TOKEN` env var. Without a token, public repos work at lower rate limits.
For private repos or posting comments, a token with `repo` scope is required.

**Fine-grained PAT note:** Must explicitly grant access to the target repository under
*Repository access* in token settings.

---

### `analyze_code(diff, focus="all") → dict`

Sends the diff to the LLM for a combined bugs / security / style review in a single call.
The `focus` parameter is kept for API compatibility but ignored — all three areas are always
analysed together.

**Diff compression (`_compress_diff`):** Before sending, the diff is compressed:
1. Consecutive unchanged context lines are capped at 3 per run (they carry little signal).
2. If still over `MAX_DIFF_CHARS` (default 12 000), the diff is hard-truncated at a line boundary
   and a note is appended. A `_truncated: true` flag is set in the result.

**Structured output schema:**
```python
class Finding(BaseModel):
    severity: Literal["high", "medium", "low"]
    category: Literal["bugs", "security", "style"]
    file: str
    line: int | None
    description: str
    suggestion: str

class CombinedResult(BaseModel):
    findings: list[Finding]   # max 15, high-severity first
    bugs_score: int           # 1-10
    security_score: int       # 1-10
    style_score: int          # 1-10
    summary: str
```

**Truncated response recovery (`_recover_from_failed_generation`):** Groq sometimes truncates the
generated JSON mid-stream. When this happens, the SDK raises an exception that contains the
partial JSON in `exc.body["error"]["failed_generation"]`. The recovery function scans that text
for every syntactically complete `{…}` block and filters for objects that look like findings
(must have `category`, `description`, `file`, `severity`, `suggestion`). Up to 15 are salvaged
and returned with `_partial: true` set.

**Returns:**
```json
{
  "findings": [
    {
      "severity": "high",
      "category": "security",
      "file": "src/auth.py",
      "line": 42,
      "description": "User input passed directly to SQL query.",
      "suggestion": "Use parameterised queries or an ORM."
    }
  ],
  "bugs_score": 8,
  "security_score": 4,
  "style_score": 7,
  "summary": "The diff introduces one critical SQL injection risk..."
}
```

---

### `post_summary_review(pr_url, summary, recommendation, findings) → dict`

Posts the markdown summary as the main GitHub PR review body, and attempts inline comments for
findings that have a valid line number.

**Input:**
- `pr_url` — full GitHub PR URL
- `summary` — markdown string (the review body)
- `recommendation` — `"approve"`, `"request_changes"`, or `"comment"` — mapped to the GitHub
  review event `APPROVE` / `REQUEST_CHANGES` / `COMMENT`
- `findings` — list of finding dicts

**Behaviour:**
- Findings **with** `file` + `line` → attempted as inline diff comments
- Findings **without** a line number → counted as skipped (body covers them)
- If GitHub rejects the request due to invalid line numbers, **automatically retries** with the
  summary body only (no inline comments) — this prevents silent failures

**Requires:** `GITHUB_TOKEN` with `repo` scope (classic) or equivalent fine-grained permission.

**Returns:**
```json
{ "posted_inline": 4, "skipped": 2, "review_url": "https://github.com/.../pull/42#..." }
```

---

## Groq Free-Tier Notes

Groq counts **input tokens + `max_tokens` reserved** against the TPM limit, not just output.
If you hit 429 errors:

| Knob | Default | Effect |
|---|---|---|
| `GROQ_MODEL` | `llama-3.1-8b-instant` | 30k TPM free (use this) |
| `MAX_DIFF_CHARS` | `12000` | Lower to reduce input size |
| `max_tokens` in `analyze_code` | `900` | Lower to reduce reserved output budget |

`llama-3.3-70b-versatile` is smarter but has 12k TPM — hits limits much faster on large diffs.

---

## End-to-End Example

```python
from dotenv import load_dotenv
load_dotenv()
from agent.graph import app

result = app.invoke({
    "pr_url": "https://github.com/owner/repo/pull/42",
    "retry_count": 0,
    "dry_run": True,   # set False to post findings to GitHub
})

for msg in result["messages"]:
    print(f"[{msg.__class__.__name__}] {msg.content}")
```

**Typical output:**
```
[AIMessage] Fetched PR: "Fix login bug" by @alice (3 files · +40 / -12)
[AIMessage] Analyser: 9 findings — bugs 6/10, security 4/10, style 7/10
[AIMessage] Critic: 4/10 — security findings lack depth · needs work on: ['security']
[AIMessage] [retry 1] Analyser: 12 findings — bugs 7/10, security 7/10, style 7/10
[AIMessage] Critic: 7/10 — findings are thorough and actionable
[AIMessage] Summariser: 🚫 REQUEST CHANGES — score 7/10, 12 findings (3 high · 6 medium · 3 low)
[AIMessage] Dry run — nothing posted. 12 findings: 🔴 3 high · 🟡 6 medium · 🟢 3 low
```

---

## Streamlit UI (`ui/streamlit_app.py`)

```bash
streamlit run ui/streamlit_app.py
```

| Feature | Detail |
|---|---|
| **PR URL input** | Text field + Enter or button submit |
| **Dry run toggle** | Default on — safe to run against any PR without posting |
| **Live node log** | `st.status()` streams each node as it completes: 📥 → 🔬 → ⚖️ → 📝 → 📤 |
| **Score ring** | Colour-coded circle (green ≥ 7, amber ≥ 5, red < 5) |
| **Recommendation badge** | ✅ APPROVE / 🚫 REQUEST CHANGES / 💬 NEEDS DISCUSSION |
| **Summary preview** | Collapsible expander showing the exact markdown posted to GitHub |
| **Findings tabs** | 🐛 Bugs / 🔒 Security / ✨ Style — sorted high → low within each |
| **Finding cards** | Coloured left border by severity, inline suggestion box |
| **Partial warning** | Banner shown when recovery mode salvaged a truncated response |
| **Review history** | Sidebar reads SQLite on every render — score, counts, GitHub link |

### SQLite history (`ui/database.py`)

Database at `review_history.db` in the project root.

```sql
CREATE TABLE reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_url         TEXT,
    pr_title       TEXT,
    reviewed_at    TEXT,
    score          INTEGER,
    total_findings INTEGER,
    high_count     INTEGER,
    medium_count   INTEGER,
    low_count      INTEGER,
    review_url     TEXT,
    findings_json  TEXT
);
```

> Add `review_history.db` to `.gitignore` — it is a local runtime artifact.

---

## Dependencies

| Package | Purpose |
|---|---|
| `langgraph` | Stateful agent graph orchestration |
| `langchain` | Tool + message abstractions |
| `langchain-groq` | Groq LLM integration (primary) |
| `langchain-google-genai` | Gemini LLM integration (alternative) |
| `langchain-core` | Base model interfaces |
| `PyGithub` | GitHub API client (PR metadata, head SHA) |
| `requests` | Raw GitHub Reviews API call (inline comments) |
| `streamlit` | Primary web UI |
| `python-dotenv` | `.env` file loading |
| `pydantic` | Structured output schemas |
