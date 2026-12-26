"""SQLite WAL persistence layer + FTS5 search for Kārya Executive (Track 05)."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, List, Optional

DB_PATH = Path(__file__).resolve().parent / "karya_exec.db"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def cache_key(text: str, lang: str, speaker: str) -> str:
    return hashlib.sha256(f"{lang}|{speaker}|{text.strip()}".encode("utf-8")).hexdigest()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                notes TEXT DEFAULT '',
                quadrant TEXT DEFAULT 'do_now',
                priority_prob REAL DEFAULT 0.75,
                status TEXT DEFAULT 'open',
                starter_step TEXT DEFAULT '',
                estimate_min INTEGER DEFAULT 25,
                energy TEXT DEFAULT 'medium',
                due_date TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS subtasks (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                label TEXT NOT NULL,
                done INTEGER DEFAULT 0,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY,
                task_id TEXT,
                goal TEXT NOT NULL,
                tool_used TEXT NOT NULL,
                trace_json TEXT NOT NULL,
                artifact_title TEXT NOT NULL,
                artifact_content TEXT NOT NULL,
                latency_ms INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS focus_sessions (
                id TEXT PRIMARY KEY,
                task_id TEXT,
                minutes INTEGER NOT NULL,
                completed INTEGER DEFAULT 1,
                session_date TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS audio_cache (
                id TEXT PRIMARY KEY,
                hash_key TEXT UNIQUE NOT NULL,
                language_code TEXT NOT NULL,
                speaker TEXT NOT NULL,
                audio_base64 TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_tasks_quad ON tasks(quadrant);
            CREATE INDEX IF NOT EXISTS idx_sessions_date ON focus_sessions(session_date);
            """
        )

        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS exec_fts USING fts5(
                kind,
                entity_id UNINDEXED,
                title,
                body
            );
            """
        )

        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('daily_focus_goal_min', '120')")

        if conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0:
            _seed_data(conn)


def _index(conn: sqlite3.Connection, kind: str, entity_id: str, title: str, body: str) -> None:
    conn.execute("DELETE FROM exec_fts WHERE entity_id = ?", (entity_id,))
    conn.execute(
        "INSERT INTO exec_fts (kind, entity_id, title, body) VALUES (?, ?, ?, ?)",
        (kind, entity_id, title, body),
    )


def _seed_data(conn: sqlite3.Connection) -> None:
    now = utc_now()
    today = datetime.now().date()
    d = lambda offset: (today + timedelta(days=offset)).strftime("%Y-%m-%d")

    seed_tasks = [
        ("Send Q4 budget approval email to Finance", "Attach revised cloud spend table and highlight 14% savings.", "do_now", 0.94, "open", "Open the email thread and draft the 2-sentence subject + summary.", 15, "low", d(0), ["Attach final CSV", "Double-check cost center code", "CC engineering lead"]),
        ("Finalize API architecture review memo", "Document caching, retry policies, and SLA targets for v2 launch.", "do_now", 0.89, "open", "Write the 3 bullet decisions at the top of the doc.", 45, "high", d(0), ["Add latency budget table", "Review fallback flow", "Share draft link"]),
        ("Prepare client demo deck for Friday", "10 crisp slides covering ROI, roadmap, and live walkthrough.", "schedule", 0.82, "open", "Duplicate last quarter's template and update slide 1 title.", 60, "high", d(2), ["Update metrics slide", "Record backup demo GIF", "Rehearse 5-min pitch"]),
        ("Reconcile annual tax investment proofs", "Download ELSS statements and medical insurance receipts.", "schedule", 0.74, "open", "Create a single folder named Tax-2026 on Desktop.", 30, "low", d(4), ["Export ELSS PDF", "Save insurance receipt", "Upload to HR portal"]),
        ("Review open frontend PRs on design system", "Focus on accessibility contrast and focus-ring states.", "delegate", 0.68, "open", "Leave quick comment on the first PR's layout diff.", 20, "medium", d(1), ["Check keyboard nav", "Approve passing PR"]),
        ("Draft weekly team 1:1 agenda notes", "Align on sprint blockers, hiring pipeline, and Q1 priorities.", "schedule", 0.71, "open", "List top 2 wins and 1 blocker per direct report.", 20, "low", d(1), ["Add launch risks", "Collect feedback items"]),
        ("Clean up inactive SaaS staging workspaces", "Archive unused sandboxes to reduce monthly bill.", "drop", 0.52, "open", "Sort workspaces by last active date.", 15, "low", d(7), []),
        ("Send post-launch thank-you note to beta users", "Summarize top fixes shipped from their feedback.", "do_now", 0.86, "done", "Paste the 3 shipped changelog bullets.", 15, "low", d(-1), ["Verify mailing list", "Schedule send"]),
    ]

    first_id = None
    for idx, (title, notes, quad, prob, status, starter, est, energy, due, subs) in enumerate(seed_tasks):
        tid = new_id("item")
        if idx == 0:
            first_id = tid
        conn.execute(
            """
            INSERT INTO tasks (id, title, notes, quadrant, priority_prob, status, starter_step, estimate_min, energy, due_date, created_at, completed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, title, notes, quad, prob, status, starter, est, energy, due, now, now if status == "done" else None),
        )
        _index(conn, "task", tid, title, f"{notes} {starter} {quad}")
        for s_idx, label in enumerate(subs):
            conn.execute(
                "INSERT INTO subtasks (id, task_id, label, done) VALUES (?, ?, ?, ?)",
                (new_id("sub"), tid, label, 1 if (status == "done" or s_idx == 0 and idx == 0) else 0),
            )

    # Seed 2 executive agent artifacts
    r1_id = new_id("run")
    r1_content = (
        "Subject: Q4 Budget Approval — Revised Cloud Spend (−14%)\n\n"
        "Hi Finance Team,\n\n"
        "Please find the revised Q4 infrastructure forecast attached. By right-sizing staging clusters and caching repetitive inference calls, "
        "we reduced projected quarterly spend by 14% while preserving full SLA headroom.\n\n"
        "Could you confirm sign-off by Thursday EOD so we can finalize annual commitments?\n\n"
        "Best regards,\nProduct Engineering"
    )
    r1_trace = [
        {"step": "DECOMPOSE", "detail": "Identified stakeholder, objective, and deadline confirmation."},
        {"step": "PRISM_TRIAGE", "detail": "Classified as do_now (94% confidence · high leverage)."},
        {"step": "TOOL_CALL", "detail": "Executed draft_email with concise executive tone."},
    ]
    conn.execute(
        "INSERT INTO agent_runs (id, task_id, goal, tool_used, trace_json, artifact_title, artifact_content, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (r1_id, first_id, "Draft Q4 budget approval email to Finance", "draft_email", json.dumps(r1_trace), "Email: Q4 Budget Approval", r1_content, 1140, now),
    )
    _index(conn, "artifact", r1_id, "Email: Q4 Budget Approval", r1_content)

    r2_id = new_id("run")
    r2_content = (
        "1. Executive Summary (2 min)\n"
        "   • Launch readiness: 94% complete\n"
        "   • Latency target: p95 < 420ms across endpoints\n\n"
        "2. Core Technical Decisions\n"
        "   • SQLite WAL + FTS5 for zero-ops local retrieval\n"
        "   • SHA-256 response caching for repeat synthesis\n"
        "   • Graceful fallback on external API timeout\n\n"
        "3. Next Actions & Owners\n"
        "   • Load test 50 concurrent sessions — Fri 14:00\n"
        "   • Final security & secret audit — Fri 17:00"
    )
    r2_trace = [
        {"step": "DECOMPOSE", "detail": "Structured executive brief into summary, decisions, and actions."},
        {"step": "PRISM_TRIAGE", "detail": "High-impact engineering alignment task."},
        {"step": "TOOL_CALL", "detail": "Executed action_plan generator."},
    ]
    conn.execute(
        "INSERT INTO agent_runs (id, task_id, goal, tool_used, trace_json, artifact_title, artifact_content, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (r2_id, None, "Create API launch readiness checklist", "action_plan", json.dumps(r2_trace), "Brief: API Launch Readiness", r2_content, 980, now),
    )
    _index(conn, "artifact", r2_id, "Brief: API Launch Readiness", r2_content)

    # Seed 28 days of realistic focus history
    mins_pattern = [50, 75, 0, 90, 60, 45, 25, 100, 75, 50, 0, 80, 95, 60, 50, 75, 110, 45, 30, 85, 70, 90, 55, 100, 65, 50, 75, 50]
    for i, mins in enumerate(mins_pattern):
        if mins <= 0:
            continue
        day = (today - timedelta(days=len(mins_pattern) - 1 - i)).strftime("%Y-%m-%d")
        conn.execute(
            "INSERT INTO focus_sessions (id, task_id, minutes, completed, session_date, note, created_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
            (new_id("foc"), first_id, mins, day, "Deep work block", now),
        )


def _row_to_task(conn: sqlite3.Connection, r: sqlite3.Row) -> dict[str, Any]:
    subs = [
        dict(s)
        for s in conn.execute("SELECT id, task_id, label, done FROM subtasks WHERE task_id = ?", (r["id"],)).fetchall()
    ]
    return {**dict(r), "subtasks": subs}


def list_tasks(status: Optional[str] = None, quadrant: Optional[str] = None) -> List[dict[str, Any]]:
    sql = "SELECT * FROM tasks WHERE 1=1"
    params: List[Any] = []
    if status and status != "all":
        sql += " AND status = ?"
        params.append(status)
    if quadrant and quadrant != "all":
        sql += " AND quadrant = ?"
        params.append(quadrant)
    sql += " ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, priority_prob DESC, created_at DESC"
    with get_conn() as conn:
        return [_row_to_task(conn, r) for r in conn.execute(sql, params).fetchall()]


def create_task(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    tid = new_id("item")
    quad = data.get("quadrant") or "do_now"
    if quad not in ("do_now", "schedule", "delegate", "drop"):
        quad = "do_now"
    energy = data.get("energy") or "medium"
    if energy not in ("low", "medium", "high"):
        energy = "medium"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tasks (id, title, notes, quadrant, priority_prob, status, starter_step, estimate_min, energy, due_date, created_at)
            VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)
            """,
            (
                tid,
                data["title"].strip(),
                (data.get("notes") or "").strip(),
                quad,
                float(data.get("priority_prob") or 0.72),
                (data.get("starter_step") or "").strip(),
                max(5, int(data.get("estimate_min") or 25)),
                energy,
                (data.get("due_date") or today_str()).strip(),
                now,
            ),
        )
        for label in (data.get("subtasks") or [])[:8]:
            lbl = str(label).strip()
            if lbl:
                conn.execute("INSERT INTO subtasks (id, task_id, label, done) VALUES (?, ?, ?, 0)", (new_id("sub"), tid, lbl))
        _index(conn, "task", tid, data["title"].strip(), f"{data.get('notes','')} {data.get('starter_step','')} {quad}")
        r = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        return _row_to_task(conn, r)


def update_task(task_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
    allowed = {"title", "notes", "quadrant", "priority_prob", "status", "starter_step", "estimate_min", "energy", "due_date"}
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    if not fields:
        with get_conn() as conn:
            r = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return _row_to_task(conn, r) if r else None
    if fields.get("status") == "done":
        fields["completed_at"] = utc_now()
    elif fields.get("status") == "open":
        fields["completed_at"] = None
    cols = ", ".join(f"{k} = ?" for k in fields)
    with get_conn() as conn:
        conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", list(fields.values()) + [task_id])
        r = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not r:
            return None
        _index(conn, "task", task_id, r["title"], f"{r['notes']} {r['starter_step']} {r['quadrant']}")
        return _row_to_task(conn, r)


def delete_task(task_id: str) -> bool:
    with get_conn() as conn:
        conn.execute("DELETE FROM exec_fts WHERE entity_id = ?", (task_id,))
        return conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,)).rowcount > 0


def toggle_subtask(sub_id: str, done: bool) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        conn.execute("UPDATE subtasks SET done = ? WHERE id = ?", (1 if done else 0, sub_id))
        r = conn.execute("SELECT * FROM subtasks WHERE id = ?", (sub_id,)).fetchone()
        return dict(r) if r else None


def save_agent_run(goal: str, tool_used: str, trace: list[dict[str, Any]], artifact_title: str, artifact_content: str, latency_ms: int, task_id: Optional[str] = None) -> dict[str, Any]:
    rid = new_id("run")
    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO agent_runs (id, task_id, goal, tool_used, trace_json, artifact_title, artifact_content, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, task_id, goal, tool_used, json.dumps(trace), artifact_title, artifact_content, latency_ms, now),
        )
        _index(conn, "artifact", rid, artifact_title, f"{goal} {artifact_content}")
    return {
        "id": rid, "task_id": task_id, "goal": goal, "tool_used": tool_used,
        "trace": trace, "artifact_title": artifact_title, "artifact_content": artifact_content,
        "latency_ms": latency_ms, "created_at": now,
    }


def list_runs(limit: int = 25) -> List[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "trace": json.loads(r["trace_json"] or "[]")} for r in rows]


def delete_run(run_id: str) -> bool:
    with get_conn() as conn:
        conn.execute("DELETE FROM exec_fts WHERE entity_id = ?", (run_id,))
        return conn.execute("DELETE FROM agent_runs WHERE id = ?", (run_id,)).rowcount > 0


def log_focus_session(minutes: int, task_id: Optional[str] = None, note: str = "") -> dict[str, Any]:
    sid = new_id("foc")
    now = utc_now()
    dstr = today_str()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO focus_sessions (id, task_id, minutes, completed, session_date, note, created_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
            (sid, task_id, max(1, int(minutes)), dstr, note.strip(), now),
        )
    return {"id": sid, "minutes": int(minutes), "session_date": dstr, "note": note.strip()}


def get_cached_audio(text: str, lang: str, speaker: str) -> Optional[str]:
    key = cache_key(text, lang, speaker)
    with get_conn() as conn:
        r = conn.execute("SELECT audio_base64 FROM audio_cache WHERE hash_key = ?", (key,)).fetchone()
        return r["audio_base64"] if r else None


def put_cached_audio(text: str, lang: str, speaker: str, b64: str) -> None:
    key = cache_key(text, lang, speaker)
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO audio_cache (id, hash_key, language_code, speaker, audio_base64, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (new_id("aud"), key, lang, speaker, b64, utc_now()),
        )


def compute_streak(conn: sqlite3.Connection) -> int:
    rows = conn.execute("SELECT DISTINCT session_date FROM focus_sessions WHERE minutes > 0 ORDER BY session_date DESC").fetchall()
    if not rows:
        return 0
    dates = {r["session_date"] for r in rows}
    cur = datetime.now().date()
    if cur.strftime("%Y-%m-%d") not in dates:
        cur -= timedelta(days=1)
    streak = 0
    while cur.strftime("%Y-%m-%d") in dates:
        streak += 1
        cur -= timedelta(days=1)
    return streak


def get_overview() -> dict[str, Any]:
    with get_conn() as conn:
        open_count = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'open'").fetchone()[0]
        done_count = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'done'").fetchone()[0]
        do_now_count = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'open' AND quadrant = 'do_now'").fetchone()[0]
        today_min = conn.execute("SELECT COALESCE(SUM(minutes), 0) FROM focus_sessions WHERE session_date = ?", (today_str(),)).fetchone()[0]
        goal_row = conn.execute("SELECT value FROM settings WHERE key = 'daily_focus_goal_min'").fetchone()
        goal_min = int(goal_row["value"]) if goal_row else 120
        runs_count = conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]
        streak = compute_streak(conn)
    return {
        "tasks": list_tasks(),
        "runs": list_runs(15),
        "metrics": {
            "open_tasks": int(open_count),
            "completed_tasks": int(done_count),
            "do_now": int(do_now_count),
            "today_focus_min": int(today_min),
            "daily_goal_min": goal_min,
            "artifacts_count": int(runs_count),
            "streak_days": streak,
        },
    }


def search_exec(query: str, limit: int = 12) -> List[dict[str, Any]]:
    tokens = [t for t in re.sub(r"[^\w\s]", " ", query).split() if len(t) >= 2]
    if not tokens:
        return []
    fts_q = " OR ".join(f'"{t}"*' for t in tokens[:8])
    with get_conn() as conn:
        try:
            rows = conn.execute(
                """
                SELECT kind, entity_id, title,
                       snippet(exec_fts, 3, '<b>', '</b>', '…', 20) AS snippet,
                       bm25(exec_fts) AS score
                FROM exec_fts WHERE exec_fts MATCH ? ORDER BY score LIMIT ?
                """,
                (fts_q, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError:
            return []


def get_analytics() -> dict[str, Any]:
    with get_conn() as conn:
        today = datetime.now().date()
        start_84 = (today - timedelta(days=83)).strftime("%Y-%m-%d")
        mins_by_day = {
            r["session_date"]: int(r["m"])
            for r in conn.execute(
                "SELECT session_date, COALESCE(SUM(minutes), 0) AS m FROM focus_sessions WHERE session_date >= ? GROUP BY session_date",
                (start_84,),
            ).fetchall()
        }
        heatmap = []
        for i in range(84):
            d = (today - timedelta(days=83 - i)).strftime("%Y-%m-%d")
            m = mins_by_day.get(d, 0)
            lvl = 0 if m == 0 else 1 if m < 35 else 2 if m < 65 else 3 if m < 95 else 4
            heatmap.append({"date": d, "minutes": m, "level": lvl})

        velocity = [
            {"label": (today - timedelta(days=13 - i)).strftime("%d"), "date": (today - timedelta(days=13 - i)).strftime("%Y-%m-%d"), "minutes": mins_by_day.get((today - timedelta(days=13 - i)).strftime("%Y-%m-%d"), 0)}
            for i in range(14)
        ]

        quads = {}
        for q in ("do_now", "schedule", "delegate", "drop"):
            op = conn.execute("SELECT COUNT(*) FROM tasks WHERE quadrant = ? AND status = 'open'", (q,)).fetchone()[0]
            dn = conn.execute("SELECT COUNT(*) FROM tasks WHERE quadrant = ? AND status = 'done'", (q,)).fetchone()[0]
            quads[q] = {"open": int(op), "done": int(dn)}

        total_min = conn.execute("SELECT COALESCE(SUM(minutes), 0) FROM focus_sessions").fetchone()[0]
        total_sessions = conn.execute("SELECT COUNT(*) FROM focus_sessions").fetchone()[0]
        recent_sessions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.id, s.minutes, s.session_date, s.note, COALESCE(t.title, 'General Focus') AS task_title
                FROM focus_sessions s LEFT JOIN tasks t ON t.id = s.task_id
                ORDER BY s.created_at DESC LIMIT 10
                """
            ).fetchall()
        ]
        return {
            "kpis": {
                "total_focus_hours": round(total_min / 60.0, 1),
                "total_sessions": int(total_sessions),
                "streak_days": compute_streak(conn),
                "artifacts": int(conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]),
                "completed_tasks": int(conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'done'").fetchone()[0]),
                "open_tasks": int(conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'open'").fetchone()[0]),
            },
            "heatmap": heatmap,
            "velocity": velocity,
            "quadrants": quads,
            "recent_sessions": recent_sessions,
        }


def export_markdown() -> str:
    ov = get_overview()
    lines = ["# Kārya Executive — Workspace Export", "", f"Generated: {today_str()}", "", "## Open & Completed Tasks", ""]
    for t in ov["tasks"]:
        mark = "x" if t["status"] == "done" else " "
        lines.append(f"- [{mark}] **{t['title']}** (`{t['quadrant']}`, {t['estimate_min']}m, due {t['due_date'] or '—'})")
        if t.get("starter_step"):
            lines.append(f"  - First step: {t['starter_step']}")
    lines += ["", "## Agent Artifacts", ""]
    for r in ov["runs"]:
        lines += [f"### {r['artifact_title']} (`{r['tool_used']}`)", "", r["artifact_content"], ""]
    return "\n".join(lines)
