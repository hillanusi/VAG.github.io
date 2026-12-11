"""SQLite storage for portfolios, alerts and daily-brief subscribers."""
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.getenv("MIDAS_DB", "midas.db")   # on Railway with a Volume at /data: MIDAS_DB=/data/midas.db

SCHEMA = """
CREATE TABLE IF NOT EXISTS holdings (
    user_id INTEGER, coin_id TEXT, amount REAL, avg_price REAL,
    PRIMARY KEY (user_id, coin_id)
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER, chat_id INTEGER, coin_id TEXT,
    kind TEXT,            -- 'above' | 'below' | 'move'
    value REAL,           -- price target, or % for 'move'
    ref_price REAL,       -- price when a 'move' alert was set / last fired
    active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS whale_watch (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, coin TEXT, min_usd REAL, last_ts INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    chat_id INTEGER PRIMARY KEY, balance REAL, risk_pct REAL DEFAULT 1.0, paused_until INTEGER DEFAULT 0,
    hunter INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS wallets (chat_id INTEGER, address TEXT, label TEXT, PRIMARY KEY (chat_id, address));
CREATE TABLE IF NOT EXISTS weekly (chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS watchlists (chat_id INTEGER PRIMARY KEY, symbols TEXT);
CREATE TABLE IF NOT EXISTS briefs (chat_id INTEGER PRIMARY KEY, hour INTEGER);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER, symbol TEXT, market TEXT, direction TEXT,
    entry_low REAL, entry_high REAL, stop_loss REAL, tp1 REAL, tp2 REAL,
    rr1 REAL, rr2 REAL, confidence INTEGER, data TEXT,
    created_at INTEGER, last_checked INTEGER,
    status TEXT DEFAULT 'pending',   -- pending | active | tp1 | closed | expired
    result TEXT,                      -- tp2 | tp1_be | sl | expired
    r_multiple REAL,
    mode TEXT DEFAULT 'swing'
);
"""


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    with db() as c:
        c.executescript(SCHEMA)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(signals)")]
        if "mode" not in cols:   # upgrade databases created before day mode
            c.execute("ALTER TABLE signals ADD COLUMN mode TEXT DEFAULT 'swing'")
        if "hunter" not in [r["name"] for r in c.execute("PRAGMA table_info(settings)")]:
            c.execute("ALTER TABLE settings ADD COLUMN hunter INTEGER DEFAULT 1")


# ---------- portfolio ----------
def add_holding(user_id: int, coin_id: str, amount: float, price: float):
    """Adding more of a coin you already hold updates your average buy price."""
    with db() as c:
        row = c.execute("SELECT amount, avg_price FROM holdings WHERE user_id=? AND coin_id=?",
                        (user_id, coin_id)).fetchone()
        if row:
            total = row["amount"] + amount
            avg = (row["amount"] * row["avg_price"] + amount * price) / total if total else 0
            c.execute("UPDATE holdings SET amount=?, avg_price=? WHERE user_id=? AND coin_id=?",
                      (total, avg, user_id, coin_id))
        else:
            c.execute("INSERT INTO holdings VALUES (?,?,?,?)", (user_id, coin_id, amount, price))


def remove_holding(user_id: int, coin_id: str, amount: float | None = None) -> bool:
    with db() as c:
        row = c.execute("SELECT amount FROM holdings WHERE user_id=? AND coin_id=?",
                        (user_id, coin_id)).fetchone()
        if not row:
            return False
        if amount is None or amount >= row["amount"]:
            c.execute("DELETE FROM holdings WHERE user_id=? AND coin_id=?", (user_id, coin_id))
        else:
            c.execute("UPDATE holdings SET amount=amount-? WHERE user_id=? AND coin_id=?",
                      (amount, user_id, coin_id))
        return True


def holdings(user_id: int) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT coin_id, amount, avg_price FROM holdings WHERE user_id=?", (user_id,))]


# ---------- alerts ----------
def add_alert(user_id, chat_id, coin_id, kind, value, ref_price) -> int:
    with db() as c:
        cur = c.execute(
            "INSERT INTO alerts (user_id, chat_id, coin_id, kind, value, ref_price) VALUES (?,?,?,?,?,?)",
            (user_id, chat_id, coin_id, kind, value, ref_price))
        return cur.lastrowid


def user_alerts(user_id: int) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM alerts WHERE user_id=? AND active=1 ORDER BY id", (user_id,))]


def active_alerts() -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM alerts WHERE active=1")]


def delete_alert(user_id: int, alert_id: int) -> bool:
    with db() as c:
        return c.execute("DELETE FROM alerts WHERE id=? AND user_id=?",
                         (alert_id, user_id)).rowcount > 0


def deactivate_alert(alert_id: int):
    with db() as c:
        c.execute("UPDATE alerts SET active=0 WHERE id=?", (alert_id,))


def reset_move_ref(alert_id: int, price: float):
    with db() as c:
        c.execute("UPDATE alerts SET ref_price=? WHERE id=?", (price, alert_id))


# ---------- daily brief ----------
def set_brief(chat_id: int, hour: int | None):
    with db() as c:
        if hour is None:
            c.execute("DELETE FROM briefs WHERE chat_id=?", (chat_id,))
        else:
            c.execute("INSERT OR REPLACE INTO briefs VALUES (?,?)", (chat_id, hour))


def briefs_at(hour: int) -> list[int]:
    with db() as c:
        return [r["chat_id"] for r in c.execute("SELECT chat_id FROM briefs WHERE hour=?", (hour,))]


# ---------- signals ----------
import json as _json
import time as _time

_SIG_COLS = ["symbol", "market", "direction", "entry_low", "entry_high", "stop_loss",
             "tp1", "tp2", "rr1", "rr2", "confidence", "mode"]


def save_signal(chat_id: int, sig: dict) -> int:
    now = int(_time.time())
    status = "closed" if sig["direction"] == "NO_TRADE" else "pending"
    with db() as c:
        cur = c.execute(
            f"INSERT INTO signals (chat_id, {', '.join(_SIG_COLS)}, data, created_at, last_checked, status, result) "
            f"VALUES (?, {', '.join('?' * len(_SIG_COLS))}, ?, ?, ?, ?, ?)",
            (chat_id, *[sig.get(k) for k in _SIG_COLS], _json.dumps(sig), now, now, status,
             "no_trade" if status == "closed" else None))
        return cur.lastrowid


def open_signals(chat_id: int | None = None) -> list[dict]:
    q = "SELECT * FROM signals WHERE status IN ('pending','active','tp1')"
    args: tuple = ()
    if chat_id is not None:
        q += " AND chat_id=?"; args = (chat_id,)
    with db() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id", args)]


def update_signal(sig_id: int, **fields):
    with db() as c:
        sets = ", ".join(f"{k}=?" for k in fields)
        c.execute(f"UPDATE signals SET {sets} WHERE id=?", (*fields.values(), sig_id))


def closed_signals(chat_id: int | None = None) -> list[dict]:
    q = "SELECT * FROM signals WHERE status='closed' AND result IN ('tp2','tp1_be','sl','eod')"
    args: tuple = ()
    if chat_id is not None:
        q += " AND chat_id=?"; args = (chat_id,)
    with db() as c:
        return [dict(r) for r in c.execute(q, args)]


def get_signal(sig_id: int) -> dict | None:
    with db() as c:
        r = c.execute("SELECT * FROM signals WHERE id=?", (sig_id,)).fetchone()
        return dict(r) if r else None


def recent_closed(n: int = 12) -> list[dict]:
    """Last scored trades (all users) with the first reason, so Midas can learn from them."""
    with db() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM signals WHERE status='closed' AND result IN ('tp2','tp1_be','sl','eod') "
            "ORDER BY id DESC LIMIT ?", (n,))]
    for r in rows:
        try:
            r["first_reason"] = (_json.loads(r.get("data") or "{}").get("reasons") or [""])[0]
        except ValueError:
            r["first_reason"] = ""
    return rows


def set_watchlist(chat_id: int, symbols: list[str] | None):
    with db() as c:
        if not symbols:
            c.execute("DELETE FROM watchlists WHERE chat_id=?", (chat_id,))
        else:
            c.execute("INSERT OR REPLACE INTO watchlists VALUES (?,?)", (chat_id, ",".join(symbols)))


def get_watchlist(chat_id: int) -> list[str]:
    with db() as c:
        r = c.execute("SELECT symbols FROM watchlists WHERE chat_id=?", (chat_id,)).fetchone()
        return r["symbols"].split(",") if r else []


# ---------- whale alerts ----------
def add_whale_watch(chat_id: int, coin: str, min_usd: float) -> int:
    with db() as c:
        return c.execute("INSERT INTO whale_watch (chat_id, coin, min_usd, last_ts) VALUES (?,?,?,?)",
                         (chat_id, coin.upper(), min_usd, int(_time.time()))).lastrowid


def whale_watches(chat_id: int | None = None) -> list[dict]:
    with db() as c:
        if chat_id is None:
            return [dict(r) for r in c.execute("SELECT * FROM whale_watch")]
        return [dict(r) for r in c.execute("SELECT * FROM whale_watch WHERE chat_id=?", (chat_id,))]


def update_whale_watch(wid: int, last_ts: int):
    with db() as c:
        c.execute("UPDATE whale_watch SET last_ts=? WHERE id=?", (last_ts, wid))


def delete_whale_watch(chat_id: int, wid: int) -> bool:
    with db() as c:
        return c.execute("DELETE FROM whale_watch WHERE id=? AND chat_id=?", (wid, chat_id)).rowcount > 0


# ---------- weekly report ----------
def set_weekly(chat_id: int, on: bool):
    with db() as c:
        if on:
            c.execute("INSERT OR IGNORE INTO weekly VALUES (?)", (chat_id,))
        else:
            c.execute("DELETE FROM weekly WHERE chat_id=?", (chat_id,))


def weekly_chats() -> list[int]:
    with db() as c:
        return [r["chat_id"] for r in c.execute("SELECT chat_id FROM weekly")]


def signals_since(chat_id: int, ts: int) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM signals WHERE chat_id=? AND created_at>=? ORDER BY id", (chat_id, ts))]


# ---------- account settings (position sizing, streak pause) ----------
def get_settings(chat_id: int) -> dict:
    with db() as c:
        r = c.execute("SELECT * FROM settings WHERE chat_id=?", (chat_id,)).fetchone()
        d = dict(r) if r else {"chat_id": chat_id, "balance": None, "risk_pct": 1.0, "paused_until": 0}
        d["hunter"] = 1 if d.get("hunter") is None else d["hunter"]
        return d


def update_settings(chat_id: int, **fields):
    cur = get_settings(chat_id)
    cur.update(fields)
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings (chat_id, balance, risk_pct, paused_until, hunter) VALUES (?,?,?,?,?)",
                  (chat_id, cur["balance"], cur["risk_pct"], cur["paused_until"], cur["hunter"]))


def losing_streak(chat_id: int) -> tuple[int, int]:
    """(number of losses in a row, time of the latest close) for this chat's scored trades."""
    with db() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT r_multiple, last_checked FROM signals WHERE chat_id=? AND status='closed' "
            "AND result IN ('tp2','tp1_be','sl','eod') ORDER BY id DESC LIMIT 10", (chat_id,))]
    streak = 0
    for r in rows:
        if (r["r_multiple"] or 0) < 0:
            streak += 1
        else:
            break
    return streak, (rows[0]["last_checked"] if rows else 0)


# ---------- saved wallets ----------
def add_wallet(chat_id: int, address: str, label: str | None = None):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO wallets VALUES (?,?,?)", (chat_id, address, label))


def get_wallets(chat_id: int) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM wallets WHERE chat_id=?", (chat_id,))]


def remove_wallet(chat_id: int, address_or_label: str) -> bool:
    with db() as c:
        return c.execute("DELETE FROM wallets WHERE chat_id=? AND (address=? OR label=?)",
                         (chat_id, address_or_label, address_or_label)).rowcount > 0
