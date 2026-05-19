import sys
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))

_env_file = _ROOT / ".env"
if not _env_file.exists():
    _env_file = _ROOT / ".env.example"
load_dotenv(_env_file)

from agent.graph import app as review_graph  # noqa: E402
from ui.database import delete_review, get_history, init_db, save_review  # noqa: E402

st.set_page_config(
    page_title="Code Review Agent",
    page_icon="🔍",
    layout="wide",
)

init_db()

# ── Custom CSS ────────────────────────────────────────────────────────────────
st.markdown("""
<style>
/* Global font & background */
html, body, [class*="css"] { font-family: 'Inter', 'Segoe UI', sans-serif; }

/* Header branding */
.cra-header {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 8px 0 4px;
}
.cra-logo {
    font-size: 2.4rem;
    line-height: 1;
}
.cra-title {
    font-size: 1.75rem;
    font-weight: 700;
    letter-spacing: -0.5px;
    margin: 0;
    color: inherit;
}
.cra-subtitle {
    font-size: 0.82rem;
    opacity: 0.55;
    margin: 0;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}

/* Score ring */
.score-ring {
    display: inline-flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    width: 72px;
    height: 72px;
    border-radius: 50%;
    font-weight: 800;
    font-size: 1.5rem;
    border: 4px solid;
    line-height: 1;
}
.score-ring .score-label {
    font-size: 0.6rem;
    font-weight: 600;
    letter-spacing: 0.5px;
    opacity: 0.7;
    text-transform: uppercase;
    margin-top: 1px;
}

/* Finding cards */
.finding-card {
    border-radius: 10px;
    border: 1px solid rgba(128,128,128,0.2);
    padding: 14px 16px 12px;
    margin-bottom: 10px;
    background: rgba(128,128,128,0.03);
    transition: border-color 0.15s;
}
.finding-card:hover { border-color: rgba(128,128,128,0.4); }
.finding-card.high   { border-left: 4px solid #ff4b4b; }
.finding-card.medium { border-left: 4px solid #e67e00; }
.finding-card.low    { border-left: 4px solid #21c354; }

/* Severity badge */
.badge {
    display: inline-block;
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 0.72em;
    font-weight: 700;
    border: 1px solid;
    white-space: nowrap;
    vertical-align: middle;
}

/* Suggestion box */
.suggestion-box {
    border-radius: 7px;
    padding: 8px 12px;
    font-size: 0.88em;
    margin-top: 8px;
    border: 1px solid;
    border-left-width: 3px;
}

/* Partial banner */
.partial-banner {
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 0.88em;
    border: 1px solid #e67e0055;
    background: #e67e0011;
    color: #e67e00;
    margin-bottom: 12px;
}

/* History item */
.hist-meta { font-size: 0.78em; opacity: 0.6; }

/* Empty state */
.empty-state {
    text-align: center;
    padding: 32px 16px;
    opacity: 0.5;
    font-size: 0.95em;
}
</style>
""", unsafe_allow_html=True)

# ── Constants ────────────────────────────────────────────────────────────────
_SEVERITY = {
    "high":   ("#ff4b4b", "🔴"),
    "medium": ("#e67e00", "🟡"),
    "low":    ("#21c354", "🟢"),
}
_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
_NODE_ICONS = {
    "ingestor":   "📥",
    "analyser":   "🔬",
    "critic":     "⚖️",
    "summariser": "📝",
    "poster":     "📤",
}


# ── UI helpers ────────────────────────────────────────────────────────────────

def _badge_html(severity: str) -> str:
    color, emoji = _SEVERITY.get(severity.lower(), ("#888", "⚪"))
    return (
        f'<span class="badge" style="background:{color}18;color:{color};'
        f'border-color:{color}55;">{emoji} {severity.upper()}</span>'
    )


def _score_color(score: int | None) -> str:
    if score is None:
        return "#888"
    if score >= 7:
        return "#21c354"
    if score >= 5:
        return "#e67e00"
    return "#ff4b4b"


def _render_finding(finding: dict) -> None:
    severity = (finding.get("severity") or "low").lower()
    color, _ = _SEVERITY.get(severity, ("#888", "⚪"))
    file_path = finding.get("file", "unknown")
    line = finding.get("line")
    loc = f"{file_path}:{line}" if line else file_path
    desc = finding.get("description", "")
    suggestion = finding.get("suggestion", "")

    st.markdown(
        f'<div class="finding-card {severity}">'
        f'  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:6px;">'
        f'    <code style="font-size:0.82em;opacity:0.75;">{loc}</code>'
        f'    {_badge_html(severity)}'
        f'  </div>'
        f'  <div style="font-size:0.94em;line-height:1.5;">{desc}</div>'
        + (
            f'  <div class="suggestion-box" style="border-color:{color}44;background:{color}0d;">'
            f'    💡 <strong>Suggestion:</strong> {suggestion}'
            f'  </div>'
            if suggestion else ""
        )
        + '</div>',
        unsafe_allow_html=True,
    )


def _render_tab(findings: list[dict], label: str) -> None:
    if not findings:
        st.markdown(
            f'<div class="empty-state">✅ No {label} findings — looks good!</div>',
            unsafe_allow_html=True,
        )
        return
    sorted_findings = sorted(
        findings,
        key=lambda x: _SEVERITY_ORDER.get((x.get("severity") or "low").lower(), 3),
    )
    for f in sorted_findings:
        _render_finding(f)


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### 📋 Review History")
    st.divider()
    rows = get_history()
    if not rows:
        st.markdown(
            '<div class="empty-state" style="padding:16px;">No reviews yet.</div>',
            unsafe_allow_html=True,
        )
    for (h_id, h_url, h_title, h_at, h_score, h_total,
         h_high, h_med, h_low, h_rurl) in rows:
        score_icon = (
            "🟢" if (h_score or 0) >= 7
            else "🟡" if (h_score or 0) >= 5
            else "🔴"
        )
        label = (h_title or h_url)[:36]
        with st.expander(f"{score_icon} {label}"):
            st.markdown(f'<div class="hist-meta">{h_at}</div>', unsafe_allow_html=True)
            c1, c2 = st.columns(2)
            c1.metric("Score", f"{h_score}/10" if h_score else "—")
            c2.metric("Findings", h_total or 0)
            st.caption(f"🔴 {h_high or 0}  🟡 {h_med or 0}  🟢 {h_low or 0}")
            if h_rurl:
                st.link_button("View on GitHub →", h_rurl, use_container_width=True)
            if st.button("🗑️ Delete", key=f"del_{h_id}", use_container_width=True):
                delete_review(h_id)
                st.rerun()


# ── Header ────────────────────────────────────────────────────────────────────
st.markdown("""
<div class="cra-header">
  <div class="cra-logo">🔍</div>
  <div>
    <p class="cra-title">Code Review Agent</p>
    <p class="cra-subtitle">Bugs · Security · Style · LangGraph + Groq</p>
  </div>
</div>
""", unsafe_allow_html=True)
st.divider()

# ── Input form ────────────────────────────────────────────────────────────────
with st.form("review_form", border=False):
    url_col, btn_col = st.columns([5, 1])
    with url_col:
        pr_url = st.text_input(
            "pr_url",
            placeholder="https://github.com/owner/repo/pull/42",
            label_visibility="collapsed",
        )
    with btn_col:
        run = st.form_submit_button(
            "Review PR →",
            type="primary",
            use_container_width=True,
        )
    dry_run = st.checkbox(
        "Dry run — analyse only, do not post comments to GitHub",
        value=True,
        help="Keep checked while testing. Uncheck only when you want to post findings to the actual PR.",
    )

# ── Run agent ─────────────────────────────────────────────────────────────────
if run and pr_url.strip():
    accumulated: dict = {
        "findings":    [],
        "messages":    [],
        "score":       None,
        "review_url":  "",
        "pr_data":     {},
        "post_status": {},
        "dry_run":     dry_run,
        "summary_comment": "",
        "recommendation":  "",
    }

    with st.status("Running Code Review Agent…", expanded=True) as status:
        try:
            for update in review_graph.stream(
                {"pr_url": pr_url.strip(), "retry_count": 0, "dry_run": dry_run},
                stream_mode="updates",
            ):
                for node_name, node_output in update.items():
                    for k, v in node_output.items():
                        if k == "messages":
                            accumulated["messages"].extend(v)
                        else:
                            accumulated[k] = v

                    new_msgs = node_output.get("messages", [])
                    log_line = new_msgs[-1].content if new_msgs else "(no output)"
                    icon = _NODE_ICONS.get(node_name, "▶️")
                    st.write(f"{icon} **{node_name}** — {log_line}")

            status.update(label="✅ Review complete!", state="complete", expanded=False)

        except Exception as exc:
            status.update(label="❌ Agent error", state="error")
            st.error(str(exc))
            st.stop()

    pr_data = accumulated.get("pr_data", {})
    save_review(
        pr_url=pr_url.strip(),
        pr_title=pr_data.get("title", ""),
        score=accumulated.get("score"),
        findings=accumulated.get("findings", []),
        review_url=accumulated.get("review_url", ""),
    )
    st.session_state.result = accumulated
    st.rerun()


# ── Results panel ─────────────────────────────────────────────────────────────
result: dict | None = st.session_state.get("result")
if result:
    pr_data  = result.get("pr_data", {})
    findings = result.get("findings", [])
    score    = result.get("score")
    rev_url  = result.get("review_url", "")

    # ── Post status banner ───────────────────────────────────────────────────
    post_status = result.get("post_status", {})
    _dry = result.get("dry_run") or not post_status  # accumulated dict may not carry dry_run
    # check the last poster message for "Dry run" to detect dry_run reliably
    poster_msg = next(
        (m.content for m in reversed(result.get("messages", []))
         if "dry run" in (getattr(m, "content", "") or "").lower()),
        None,
    )
    if poster_msg:
        st.info(f"🧪 **Dry run** — review was NOT posted to GitHub.")
    elif post_status and "error" not in post_status:
        rev = post_status.get("review_url", "")
        inline = post_status.get("posted_inline", 0)
        skipped = post_status.get("skipped", 0)
        st.success(
            f"✅ **Review posted to GitHub** — "
            f"{inline} inline comment{'s' if inline != 1 else ''}, "
            f"{skipped} in review body."
            + (f"  [View review →]({rev})" if rev else "")
        )
        attempts = post_status.get("_attempts", [])
        if len(attempts) > 1:
            with st.expander("🔁 Fallbacks used during posting"):
                for a in attempts:
                    icon = "✅" if a["ok"] else "❌"
                    st.write(
                        f"{icon} `{a['event']}` with {a['inline_comments']} inline "
                        f"→ HTTP {a['status']}"
                        + (f": `{a['response']}`" if a.get("response") else "")
                    )
    elif post_status and "error" in post_status:
        st.error(f"❌ **Posting failed:** {post_status['error']}")
        attempts = post_status.get("_attempts", [])
        if attempts:
            with st.expander("🔍 API attempts (debug)"):
                for a in attempts:
                    icon = "✅" if a["ok"] else "❌"
                    st.write(
                        f"{icon} `{a['event']}` with {a['inline_comments']} inline "
                        f"→ HTTP {a['status']}"
                        + (f": `{a['response']}`" if a.get("response") else "")
                    )

    # Partial-analysis warning
    if any(f.get("_partial") for f in findings) or result.get("_partial"):
        st.markdown(
            '<div class="partial-banner">'
            '⚠️ <strong>Partial analysis</strong> — the LLM response was truncated; '
            'findings were salvaged from the incomplete output. Results may be incomplete.'
            '</div>',
            unsafe_allow_html=True,
        )

    # PR title + meta
    st.markdown(f"### {pr_data.get('title', 'Review Results')}")
    if pr_data.get("author"):
        st.caption(
            f"by @{pr_data['author']} · "
            f"`{pr_data.get('base_branch', '?')}` ← `{pr_data.get('head_branch', '?')}`"
        )

    # Metrics row
    high_n   = sum(1 for f in findings if (f.get("severity") or "").lower() == "high")
    medium_n = sum(1 for f in findings if (f.get("severity") or "").lower() == "medium")
    low_n    = sum(1 for f in findings if (f.get("severity") or "").lower() == "low")

    score_color = _score_color(score)
    score_html = (
        f'<div class="score-ring" style="color:{score_color};border-color:{score_color};">'
        f'  {score}<div class="score-label">/10</div>'
        f'</div>'
        if score is not None
        else '<div class="score-ring" style="color:#888;border-color:#888;">—</div>'
    )

    ring_col, m2, m3, m4, m5 = st.columns([1, 1, 1, 1, 1])
    with ring_col:
        st.markdown(score_html, unsafe_allow_html=True)
    m2.metric("Findings", len(findings))
    m3.metric("🔴 High",   high_n)
    m4.metric("🟡 Medium", medium_n)
    m5.metric("🟢 Low",    low_n)

    # Recommendation badge
    rec = result.get("recommendation", "")
    if rec:
        _REC_STYLE = {
            "approve":         ("✅ APPROVE",          "#21c354", "#21c35418"),
            "request_changes": ("🚫 REQUEST CHANGES",  "#ff4b4b", "#ff4b4b18"),
            "comment":         ("💬 NEEDS DISCUSSION", "#e67e00", "#e67e0018"),
        }
        rec_label, rec_color, rec_bg = _REC_STYLE.get(rec, ("💬 COMMENT", "#888", "#88888818"))
        st.markdown(
            f'<span style="background:{rec_bg};color:{rec_color};padding:4px 14px;'
            f'border-radius:14px;font-size:0.82em;font-weight:700;'
            f'border:1px solid {rec_color}55;">{rec_label}</span>',
            unsafe_allow_html=True,
        )
        st.write("")

    if rev_url:
        st.link_button("🔗 View GitHub Review", rev_url)

    # Summary comment preview (dry run or live)
    summary_comment = result.get("summary_comment", "")
    if summary_comment:
        with st.expander("📝 Review summary comment", expanded=not rev_url):
            st.markdown(summary_comment)

    st.divider()

    # Findings tabs
    bugs_f     = [f for f in findings if f.get("category") == "bugs"]
    security_f = [f for f in findings if f.get("category") == "security"]
    style_f    = [f for f in findings if f.get("category") == "style"]

    tab_bugs, tab_sec, tab_style = st.tabs([
        f"🐛 Bugs ({len(bugs_f)})",
        f"🔒 Security ({len(security_f)})",
        f"✨ Style ({len(style_f)})",
    ])
    with tab_bugs:
        _render_tab(bugs_f, "bug")
    with tab_sec:
        _render_tab(security_f, "security")
    with tab_style:
        _render_tab(style_f, "style")
