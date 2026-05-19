# 🔍 PR Review Agent

An AI-powered GitHub pull request reviewer built with **LangGraph** and **Groq** (free tier).
Paste a PR URL and get a structured review covering bugs, security, and style — posted directly
as a GitHub review comment, with an approve / request-changes / needs-discussion recommendation.

---

## How it works

```
GitHub PR URL
      │
      ▼
 ┌─────────────┐     PyGithub + GitHub API
 │  ingestor   │ ──► fetch diff, title, author, stats
 └──────┬──────┘
        │
        ▼
 ┌─────────────┐     Groq LLM (single call)
 │  analyser   │ ──► bugs · security · style findings + per-category scores
 └──────┬──────┘
        │
        ▼
 ┌─────────────┐     Groq LLM (structured output)
 │   critic    │ ──► scores findings 1-10; loops back if < 6 (max 2 retries)
 └──────┬──────┘
        │
        ▼
 ┌─────────────┐     pure Python — no extra LLM call
 │ summariser  │ ──► markdown summary + ✅ APPROVE / 🚫 REQUEST CHANGES / 💬 NEEDS DISCUSSION
 └──────┬──────┘
        │
        ▼
 ┌─────────────┐     GitHub Reviews API
 │   poster    │ ──► posts summary as review body + inline comments per finding
 └─────────────┘     (dry-run mode skips this step)
```

---

## Features

- **Single combined LLM call** — bugs, security, and style analysed together to stay within Groq's free TPM limit
- **Self-critiquing loop** — a critic node scores findings 1–10 and retries analysis if quality is low
- **Smart diff compression** — strips redundant context lines before sending; hard-caps at `MAX_DIFF_CHARS` to avoid token overflows
- **Truncation recovery** — if Groq cuts off the JSON mid-stream, partial findings are salvaged from the raw error body
- **Posting fallbacks** — retries with body-only if inline line numbers are invalid; retries with `COMMENT` event if you're the PR author (GitHub blocks `APPROVE`/`REQUEST_CHANGES` on your own PRs)
- **Dry-run mode** — analyse any PR without posting anything to GitHub
- **Streamlit UI** — live node log, severity-badged finding cards, score ring, recommendation badge, review history with delete

---

## Setup

### 1. Clone & install

```bash
cd pr-review
pip install -r requirements.txt
```

### 2. Configure

Copy `.env.example` to `.env` and fill in your keys:

| Variable | Where to get it |
|---|---|
| `GROQ_API_KEY` | [console.groq.com](https://console.groq.com/) — free, no billing |
| `GITHUB_TOKEN` | [github.com/settings/tokens](https://github.com/settings/tokens) — needs `repo` scope |
| `GOOGLE_API_KEY` | [aistudio.google.com](https://aistudio.google.com/app/apikey) — only if using Gemini |

### 3. Run

**Streamlit UI (recommended)**
```bash
streamlit run ui/streamlit_app.py
```

**CLI**
```bash
# dry run — analyse only, nothing posted
python main.py https://github.com/owner/repo/pull/42

# post the review to GitHub
python main.py https://github.com/owner/repo/pull/42 --post
```

---

## Configuration

All settings live in `.env`:

| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `groq` | `groq` or `gemini` |
| `GROQ_MODEL` | `llama-3.1-8b-instant` | 30 k TPM free; switch to `llama-3.3-70b-versatile` for deeper analysis |
| `MAX_DIFF_CHARS` | `12000` | Max diff size sent per LLM call — lower if you hit 429s |
| `LANGCHAIN_TRACING_V2` | `false` | Set `true` + add `LANGSMITH_API_KEY` to enable LangSmith tracing |

---

## Project structure

```
pr-review/
├── agent/
│   ├── graph.py          # LangGraph StateGraph — nodes + conditional retry edge
│   ├── nodes.py          # ingestor · analyser · critic · summariser · poster
│   ├── state.py          # ReviewState (extends MessagesState)
│   ├── llm.py            # LLM provider factory (Groq / Gemini)
│   └── tools.py          # fetch_pr_diff · analyze_code · post_summary_review
├── ui/
│   ├── streamlit_app.py  # Streamlit web UI
│   └── database.py       # SQLite review history
├── main.py               # CLI entry point
├── requirements.txt
├── .env.example          # Environment variable template
└── DOCS.md               # Full technical documentation
```

---

## Tech stack

| Layer | Technology |
|---|---|
| Agent orchestration | [LangGraph](https://github.com/langchain-ai/langgraph) |
| LLM (primary) | [Groq](https://groq.com/) — `llama-3.1-8b-instant`, free tier |
| LLM (alternative) | [Google Gemini](https://deepmind.google/technologies/gemini/) — `gemini-2.0-flash` |
| LLM framework | [LangChain](https://github.com/langchain-ai/langchain) |
| GitHub API | [PyGithub](https://github.com/PyGithub/PyGithub) + GitHub REST API |
| UI | [Streamlit](https://streamlit.io/) |
| History | SQLite (via `sqlite3` stdlib) |

---

## Notes on GitHub token permissions

| Action | Minimum permission |
|---|---|
| Fetch public PR diffs | No token needed |
| Fetch private PR diffs | Classic PAT: `repo` scope · Fine-grained: `Pull requests: read` |
| Post review comments | Classic PAT: `repo` scope · Fine-grained: `Pull requests: write` |

You cannot approve or request changes on your own PR — this is a GitHub restriction, not a bug.
The agent detects this and automatically falls back to posting a `COMMENT` review instead.

---

## License

MIT
