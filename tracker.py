#!/usr/bin/env python3
"""
Uhuru Mailer — Email tracking engine.
Handles open-pixel, click-redirect, real-time SSE push, and per-campaign analytics.
"""

import base64
import hashlib
import sqlite3
import time
import queue
import re
import json
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote

BASE_DIR = Path(__file__).parent
TRACKING_DB = str(BASE_DIR / "tracking.db")

# 1×1 transparent GIF (35 bytes)
PIXEL_GIF = base64.b64decode(
    "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
)

# Global SSE broadcast queue — all connected dashboard clients drain this
_sse_queue: queue.Queue = queue.Queue(maxsize=2000)


# ---------------------------------------------------------------------------
# DB bootstrap
# ---------------------------------------------------------------------------

def init_db():
    conn = sqlite3.connect(TRACKING_DB)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tracking_tokens (
            token       TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL,
            recipient   TEXT NOT NULL,
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS tracking_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            token       TEXT NOT NULL,
            campaign_id TEXT NOT NULL,
            recipient   TEXT NOT NULL,
            event_type  TEXT NOT NULL,
            url         TEXT DEFAULT '',
            ip          TEXT DEFAULT '',
            user_agent  TEXT DEFAULT '',
            ts          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_ev_campaign ON tracking_events(campaign_id);
        CREATE INDEX IF NOT EXISTS idx_ev_token    ON tracking_events(token);
        CREATE INDEX IF NOT EXISTS idx_ev_type     ON tracking_events(event_type);
    """)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Token lifecycle
# ---------------------------------------------------------------------------

def generate_token(campaign_id: str, email: str) -> str:
    raw = f"{campaign_id}:{email}:{time.monotonic()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def register_token(token: str, campaign_id: str, email: str):
    conn = sqlite3.connect(TRACKING_DB)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO tracking_tokens VALUES (?,?,?,CURRENT_TIMESTAMP)",
            (token, campaign_id, email),
        )
        conn.commit()
    finally:
        conn.close()


def resolve_token(token: str) -> Optional[tuple]:
    conn = sqlite3.connect(TRACKING_DB)
    try:
        return conn.execute(
            "SELECT campaign_id, recipient FROM tracking_tokens WHERE token=?",
            (token,),
        ).fetchone()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Event recording
# ---------------------------------------------------------------------------

def record_event(token: str, event_type: str, ip: str, ua: str, url: str = ""):
    info = resolve_token(token)
    if not info:
        return
    campaign_id, email = info
    conn = sqlite3.connect(TRACKING_DB)
    try:
        conn.execute(
            """INSERT INTO tracking_events
               (token,campaign_id,recipient,event_type,url,ip,user_agent)
               VALUES (?,?,?,?,?,?,?)""",
            (token, campaign_id, email, event_type, url, ip, ua),
        )
        conn.commit()
    finally:
        conn.close()

    _push_sse({
        "type":     event_type,
        "email":    email,
        "campaign": campaign_id,
        "time":     datetime.now().strftime("%H:%M:%S"),
        "url":      url,
    })


def _push_sse(payload: dict):
    try:
        _sse_queue.put_nowait(payload)
    except queue.Full:
        pass


def sse_stream():
    """Generator consumed by Flask's SSE route."""
    while True:
        try:
            event = _sse_queue.get(timeout=20)
            yield f"data: {json.dumps(event)}\n\n"
        except queue.Empty:
            yield "data: {\"ping\":1}\n\n"


# ---------------------------------------------------------------------------
# Analytics queries
# ---------------------------------------------------------------------------

def get_campaign_stats(campaign_id: str) -> dict:
    conn = sqlite3.connect(TRACKING_DB)
    try:
        u_opens = conn.execute(
            "SELECT COUNT(DISTINCT recipient) FROM tracking_events "
            "WHERE campaign_id=? AND event_type='open'",
            (campaign_id,),
        ).fetchone()[0]
        u_clicks = conn.execute(
            "SELECT COUNT(DISTINCT recipient) FROM tracking_events "
            "WHERE campaign_id=? AND event_type='click'",
            (campaign_id,),
        ).fetchone()[0]
        t_opens = conn.execute(
            "SELECT COUNT(*) FROM tracking_events "
            "WHERE campaign_id=? AND event_type='open'",
            (campaign_id,),
        ).fetchone()[0]
        recent = conn.execute(
            "SELECT recipient, event_type, url, ts FROM tracking_events "
            "WHERE campaign_id=? ORDER BY ts DESC LIMIT 30",
            (campaign_id,),
        ).fetchall()
        return {
            "unique_opens":  u_opens,
            "unique_clicks": u_clicks,
            "total_opens":   t_opens,
            "recent": [
                {"email": r[0], "type": r[1], "url": r[2], "time": r[3]}
                for r in recent
            ],
        }
    finally:
        conn.close()


def get_all_stats() -> dict:
    conn = sqlite3.connect(TRACKING_DB)
    try:
        u_opens = conn.execute(
            "SELECT COUNT(DISTINCT recipient) FROM tracking_events WHERE event_type='open'"
        ).fetchone()[0]
        u_clicks = conn.execute(
            "SELECT COUNT(DISTINCT recipient) FROM tracking_events WHERE event_type='click'"
        ).fetchone()[0]
        by_campaign = conn.execute(
            """SELECT campaign_id,
                      COUNT(DISTINCT CASE WHEN event_type='open'  THEN recipient END) opens,
                      COUNT(DISTINCT CASE WHEN event_type='click' THEN recipient END) clicks
               FROM tracking_events GROUP BY campaign_id ORDER BY MIN(ts) DESC LIMIT 20"""
        ).fetchall()
        recent = conn.execute(
            "SELECT recipient, event_type, campaign_id, ts "
            "FROM tracking_events ORDER BY ts DESC LIMIT 50"
        ).fetchall()
        return {
            "total_unique_opens":  u_opens,
            "total_unique_clicks": u_clicks,
            "by_campaign": [
                {"campaign": r[0], "opens": r[1], "clicks": r[2]}
                for r in by_campaign
            ],
            "recent": [
                {"email": r[0], "type": r[1], "campaign": r[2], "time": r[3]}
                for r in recent
            ],
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# HTML injection helpers
# ---------------------------------------------------------------------------

def inject_tracking(html: str, token: str, base_url: str) -> str:
    """
    Inject open-tracking pixel and rewrite <a href> links for click tracking.
    Skips mailto:, unsubscribe, and fragment-only hrefs.
    """
    # Open pixel
    pixel = (
        f'<img src="{base_url}/t/o/{token}" '
        f'width="1" height="1" alt="" '
        f'style="display:none;position:absolute;border:0;" />'
    )
    if "</body>" in html.lower():
        html = re.sub(r"</body>", f"{pixel}\n</body>", html, count=1, flags=re.IGNORECASE)
    else:
        html += "\n" + pixel

    # Click rewrite
    def _rewrite(m: re.Match) -> str:
        href = m.group(1)
        if not href or href.startswith(("mailto:", "#", "{")):
            return m.group(0)
        if "unsubscribe" in href.lower():
            return m.group(0)
        encoded = quote(href, safe="")
        return f'href="{base_url}/t/c/{token}?u={encoded}"'

    html = re.sub(r'href="([^"]*)"', _rewrite, html, flags=re.IGNORECASE)
    return html
