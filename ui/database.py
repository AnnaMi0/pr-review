import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "review_history.db"


def _conn() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def init_db() -> None:
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS reviews (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                pr_url         TEXT    NOT NULL,
                pr_title       TEXT,
                reviewed_at    TEXT    DEFAULT (datetime('now', 'localtime')),
                score          INTEGER,
                total_findings INTEGER DEFAULT 0,
                high_count     INTEGER DEFAULT 0,
                medium_count   INTEGER DEFAULT 0,
                low_count      INTEGER DEFAULT 0,
                review_url     TEXT,
                findings_json  TEXT
            )
        """)
        conn.commit()


def save_review(
    pr_url: str,
    pr_title: str,
    score: int | None,
    findings: list[dict],
    review_url: str,
) -> None:
    sev = lambda s: sum(1 for f in findings if (f.get("severity") or "").lower() == s)
    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO reviews
                (pr_url, pr_title, score, total_findings,
                 high_count, medium_count, low_count, review_url, findings_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pr_url, pr_title, score, len(findings),
                sev("high"), sev("medium"), sev("low"),
                review_url, json.dumps(findings),
            ),
        )
        conn.commit()


def delete_review(review_id: int) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
        conn.commit()


def get_history(limit: int = 20) -> list[tuple]:
    with _conn() as conn:
        return conn.execute(
            """
            SELECT id, pr_url, pr_title, reviewed_at, score, total_findings,
                   high_count, medium_count, low_count, review_url
            FROM   reviews
            ORDER  BY reviewed_at DESC
            LIMIT  ?
            """,
            (limit,),
        ).fetchall()
