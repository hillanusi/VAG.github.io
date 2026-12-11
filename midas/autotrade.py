"""Auto-trading engine, PAPER MODE.

Midas trades a pretend account by itself, with real prices, real fees and strict risk rules,
so you can see real results before risking real money. Live Binance trading comes later,
only if the paper results are good.

How a paper trade works:
  1. Every few hours Midas scans your watchlist (or the top coins), researches the best setup,
     and takes it only if it passes every risk check below.
  2. The trade is tracked candle by candle (same scoring as /stats: entry fill, TP1, TP2, SL).
  3. When it closes, the account balance changes by (risk in $) x (R result) minus exchange fees.

Risk engine (all changeable in Telegram):
  - Risk per trade: 1% of the balance
  - Daily loss limit: stop for the day after -3%
  - Max 3 new trades per day, max 2 open at once, never two trades on the same coin
  - Minimum confidence 6/10
  - Max leverage 2x (position value <= 2x balance; smaller size if needed)
  - Drawdown breaker: balance 15% below its peak -> pause 48h. Below 50% of the start -> stop.
  - Losing-streak pause (shared with manual signals)
  - Day trading only unlocks once the balance reaches the unlock level ($500 by default)
  - Daily profit target only applies after the unlock
  - Confidence sizing: full risk only at confidence 8+, 85% at 7, 70% at 6, 60% at 5
  - Correlation: alts move together, so a second trade in the same direction as an open one gets half risk
  - Only exchange-listed coins with real liquidity (no thin DEX-only tokens)

Where it looks: your /watchlist if you set one, otherwise the whole liquid market (screener.py).
"""
import asyncio
import datetime as dt
import logging
import os
import time

import charts
import market
import screener
import signals
import storage
import binance_live

log = logging.getLogger(__name__)

FEE_RATE = float(os.getenv("PAPER_FEE_RATE", "0.001"))          # 0.1% per side (Binance spot taker)
SCAN_EVERY_H = float(os.getenv("AUTOTRADE_EVERY_HOURS", "4"))
DEFAULTS = {"start_balance": 150.0, "risk_pct": 1.0, "daily_loss_pct": 3.0, "max_trades_day": 3,
            "max_open": 2, "min_conf": 6, "max_leverage": 2.0, "unlock_balance": 500.0, "target_usd": 0.0}
GOAL_X = float(os.getenv("PAPER_GOAL_X", "2"))          # first goal = 2x the deposit ($150 -> $300)
UNLOCK_X = float(os.getenv("PAPER_UNLOCK_X", "3.33"))    # day trading unlock ($150 -> $500)


def _round10(x: float) -> float:
    return float(round(x / 10) * 10) if x >= 50 else round(x, 2)


def goal_of(acc: dict) -> float:
    return _round10(acc["start_balance"] * GOAL_X)

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_account (
    chat_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0,
    start_balance REAL, balance REAL, peak REAL, created_at INTEGER,
    risk_pct REAL, daily_loss_pct REAL, max_trades_day INTEGER, max_open INTEGER, min_conf INTEGER,
    max_leverage REAL, unlock_balance REAL, target_usd REAL,
    paused_until INTEGER DEFAULT 0, stopped INTEGER DEFAULT 0, unlocked_notified INTEGER DEFAULT 0,
    last_scan INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auto_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, ts INTEGER, opened INTEGER, status TEXT
);
CREATE TABLE IF NOT EXISTS paper_trades (
    signal_id INTEGER PRIMARY KEY, chat_id INTEGER, symbol TEXT, direction TEXT, mode TEXT,
    risk_usd REAL, qty REAL, notional REAL, opened_at INTEGER,
    settled INTEGER DEFAULT 0, settled_at INTEGER, pnl REAL, fees REAL
);
"""


def init():
    with storage.db() as c:
        c.executescript(SCHEMA)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(paper_account)")]
        if "exchange" not in cols:     # 0 = paper, 1 = Binance (demo or real, see BINANCE_DEMO)
            c.execute("ALTER TABLE paper_account ADD COLUMN exchange INTEGER DEFAULT 0")
        if "last_summary" not in cols:  # day (UTC) of the last 'still alive' summary
            c.execute("ALTER TABLE paper_account ADD COLUMN last_summary INTEGER DEFAULT 0")
    binance_live.init()


def is_live(acc: dict) -> bool:
    return bool(acc.get("exchange"))


# ---------------- account ----------------
def get_account(chat_id: int) -> dict | None:
    with storage.db() as c:
        r = c.execute("SELECT * FROM paper_account WHERE chat_id=?", (chat_id,)).fetchone()
        return dict(r) if r else None


def reset_account(chat_id: int, start: float) -> dict:
    now = int(time.time())
    d = DEFAULTS
    with storage.db() as c:
        c.execute("DELETE FROM paper_trades WHERE chat_id=?", (chat_id,))
        c.execute("""INSERT OR REPLACE INTO paper_account
            (chat_id, enabled, start_balance, balance, peak, created_at, risk_pct, daily_loss_pct,
             max_trades_day, max_open, min_conf, max_leverage, unlock_balance, target_usd)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (chat_id, 0, start, start, start, now, d["risk_pct"], d["daily_loss_pct"],
                   d["max_trades_day"], d["max_open"], d["min_conf"], d["max_leverage"],
                   _round10(start * UNLOCK_X), d["target_usd"]))
    return get_account(chat_id)


def update_account(chat_id: int, **fields):
    with storage.db() as c:
        sets = ", ".join(f"{k}=?" for k in fields)
        c.execute(f"UPDATE paper_account SET {sets} WHERE chat_id=?", (*fields.values(), chat_id))


def enabled_accounts() -> list[dict]:
    with storage.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM paper_account WHERE enabled=1 AND stopped=0")]


def _trades(chat_id: int, where: str = "1=1", args: tuple = ()) -> list[dict]:
    with storage.db() as c:
        return [dict(r) for r in c.execute(
            f"SELECT * FROM paper_trades WHERE chat_id=? AND {where} ORDER BY signal_id", (chat_id, *args))]


def _day_start() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def open_trades(chat_id: int) -> list[dict]:
    acc = get_account(chat_id)
    if acc and is_live(acc):
        return binance_live.open_live(chat_id)
    return _trades(chat_id, "settled=0")


def today_stats(chat_id: int) -> dict:
    ds = _day_start()
    acc = get_account(chat_id)
    if acc and is_live(acc):
        return binance_live.live_today(chat_id, ds)
    opened = _trades(chat_id, "opened_at>=?", (ds,))
    closed = _trades(chat_id, "settled=1 AND settled_at>=?", (ds,))
    return {"opened": len(opened), "pnl": sum(t["pnl"] or 0 for t in closed)}


# ---------------- cycle log: so you can always see what the auto-trader did and why ----------------
def log_cycle(chat_id: int, status: str, opened: bool):
    with storage.db() as c:
        c.execute("INSERT INTO auto_log (chat_id, ts, opened, status) VALUES (?,?,?,?)",
                  (chat_id, int(time.time()), int(opened), status[:1500]))
        c.execute("DELETE FROM auto_log WHERE chat_id=? AND id NOT IN "
                  "(SELECT id FROM auto_log WHERE chat_id=? ORDER BY id DESC LIMIT 200)", (chat_id, chat_id))


def recent_log(chat_id: int, n: int = 10, since: int = 0) -> list[dict]:
    with storage.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM auto_log WHERE chat_id=? AND ts>=? ORDER BY id DESC LIMIT ?",
                                           (chat_id, since, n))]


def log_text(chat_id: int, n: int = 10) -> str:
    rows = recent_log(chat_id, n)
    if not rows:
        return "🤖 No auto-trade cycles yet. Is it on? /autotrade on (or run one now: /autotrade now)"
    lines = [f"🗒 *Last {len(rows)} auto-trade cycles* (newest first)"]
    for r in rows:
        when = dt.datetime.fromtimestamp(r["ts"], dt.timezone.utc).strftime("%d %b %H:%M UTC")
        lines.append(f"\n*{when}*{' ✅ trade opened' if r['opened'] else ''}\n{r['status']}")
    return "\n".join(lines)


def daily_summary(acc: dict) -> str | None:
    """Once a day: proof of life + why no trades, so silence never looks like a dead bot."""
    day = int(time.time()) // 86400
    if acc.get("last_summary") == day:
        return None
    update_account(acc["chat_id"], last_summary=day)
    rows = recent_log(acc["chat_id"], 50, since=_day_start())
    opened = sum(r["opened"] for r in rows)
    lines = [f"🤖 *Auto-trader daily check*: {len(rows)} scan(s) today, {opened} trade(s) opened.",
             f"Balance ${acc['balance']:,.2f} · open trades: {len(open_trades(acc['chat_id']))}"]
    if rows and not opened:
        lines.append("Why no trade (latest scan):\n" + rows[0]["status"][:600])
    lines.append("_Full history: /autotrade log_")
    return "\n".join(lines)


def storage_warning() -> str | None:
    """On Railway without a Volume, every redeploy wipes the database (paper account, settings, history)."""
    if os.getenv("RAILWAY_ENVIRONMENT") and not os.getenv("MIDAS_DB", "").startswith("/data"):
        return ("⚠️ Your data is NOT saved between deploys: every redeploy or restart wipes the paper account and "
                "switches auto-trading off. Fix: in Railway add a Volume mounted at /data, then set the variable "
                "MIDAS_DB=/data/midas.db")
    return None


# ---------------- risk engine ----------------
def risk_check(acc: dict, symbol: str | None = None) -> str | None:
    """Return the reason we must NOT trade now, or None if a new trade is allowed."""
    now = int(time.time())
    bal = acc["balance"]
    if acc["stopped"]:
        return "account stopped by the safety breaker (balance fell below 50% of the start)"
    if acc["paused_until"] > now:
        return "paused by the drawdown breaker"
    streak, last = storage.losing_streak(acc["chat_id"])
    limit = int(os.getenv("STREAK_LIMIT", "3"))
    pause_h = int(os.getenv("STREAK_PAUSE_HOURS", "12"))
    st = storage.get_settings(acc["chat_id"])
    if st["paused_until"] > now or (streak >= limit and now - last < pause_h * 3600 and st["paused_until"] < last):
        return f"cooling off after {streak} losses in a row"
    t = today_stats(acc["chat_id"])
    if t["pnl"] <= -bal * acc["daily_loss_pct"] / 100:
        return f"daily loss limit hit ({t['pnl']:+.2f}$)"
    if bal >= acc["unlock_balance"] and acc["target_usd"] and t["pnl"] >= acc["target_usd"]:
        return f"daily profit target reached ({t['pnl']:+.2f}$)"
    if t["opened"] >= acc["max_trades_day"]:
        return f"max {acc['max_trades_day']} trades today reached"
    opens = open_trades(acc["chat_id"])
    if len(opens) >= acc["max_open"]:
        return f"already {len(opens)} trades open (max {acc['max_open']})"
    if symbol and any(o["symbol"] == symbol for o in opens):
        return f"already in a {symbol} trade"
    return None


HUNTER_MIN_CONF = int(os.getenv("HUNTER_MIN_CONF", "4"))       # hunter takes weaker trades, but sized small
HUNTER_EVERY_H = float(os.getenv("HUNTER_EVERY_HOURS", "2"))     # and hunts more often


def hunter_on(chat_id: int) -> bool:
    return bool(storage.get_settings(chat_id)["hunter"])


def min_conf(acc: dict) -> int:
    return min(acc["min_conf"], HUNTER_MIN_CONF) if hunter_on(acc["chat_id"]) else acc["min_conf"]


def scan_every_h(acc: dict) -> float:
    return min(SCAN_EVERY_H, HUNTER_EVERY_H) if hunter_on(acc["chat_id"]) else SCAN_EVERY_H


def conf_factor(conf: int) -> float:
    """Bet more only when more evidence agrees. Weak (grade C) trades risk a third to a half."""
    return 1.0 if conf >= 8 else 0.85 if conf == 7 else 0.7 if conf == 6 else 0.5 if conf == 5 else 0.35


def size_trade(acc: dict, sig: dict, same_dir_open: int = 0) -> dict:
    """Risk-based size, scaled by confidence and correlation, capped by max leverage."""
    entry = (sig["entry_low"] + sig["entry_high"]) / 2
    per_unit = abs(entry - sig["stop_loss"])
    factor = conf_factor(sig.get("confidence", 0)) * (0.5 if same_dir_open else 1.0)
    risk_usd = acc["balance"] * acc["risk_pct"] / 100 * factor
    qty = risk_usd / per_unit if per_unit else 0
    notional = qty * entry
    cap = acc["balance"] * acc["max_leverage"]
    if notional > cap:                       # too big for our leverage limit -> smaller trade, less risk
        qty = cap / entry
        notional = cap
        risk_usd = qty * per_unit
    return {"risk_usd": round(risk_usd, 4), "qty": qty, "notional": round(notional, 2),
            "leverage": round(notional / acc["balance"], 2) if acc["balance"] else 0,
            "risk_factor": round(factor, 2), "correlated": bool(same_dir_open)}


def record_trade(acc: dict, sig_id: int, sig: dict, size: dict):
    with storage.db() as c:
        c.execute("""INSERT OR REPLACE INTO paper_trades
            (signal_id, chat_id, symbol, direction, mode, risk_usd, qty, notional, opened_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
                  (sig_id, acc["chat_id"], sig["symbol"], sig["direction"], sig.get("mode", "swing"),
                   size["risk_usd"], size["qty"], size["notional"], int(time.time())))


# ---------------- settlement (called by the tracker) ----------------
def settle(sig_row: dict) -> str | None:
    """When a tracked signal closes, update the paper balance. Returns a message or None."""
    with storage.db() as c:
        t = c.execute("SELECT * FROM paper_trades WHERE signal_id=? AND settled=0", (sig_row["id"],)).fetchone()
    if not t:
        return None
    t = dict(t)
    acc = get_account(t["chat_id"])
    if not acc:
        return None
    filled = sig_row.get("result") in ("tp2", "tp1_be", "sl", "eod")
    r = sig_row.get("r_multiple") or 0
    fees = t["notional"] * FEE_RATE * 2 if filled else 0.0
    pnl = round(t["risk_usd"] * r - fees, 4) if filled else 0.0
    bal = round(acc["balance"] + pnl, 4)
    with storage.db() as c:
        c.execute("UPDATE paper_trades SET settled=1, settled_at=?, pnl=?, fees=? WHERE signal_id=?",
                  (int(time.time()), pnl, fees, t["signal_id"]))
    notes = apply_balance(acc, bal)
    if not filled:
        return f"🤖 Paper #{t['signal_id']} {t['symbol']}: entry never filled, no money used."
    emoji = "🟢" if pnl > 0 else "🔴"
    msg = (f"🤖 {emoji} Paper trade #{t['signal_id']} {t['symbol']} {t['direction']} closed: "
           f"{pnl:+.2f}$ ({r:+.2f}R, fees {fees:.2f}$)\nBalance: ${bal:,.2f} "
           f"({(bal / acc['start_balance'] - 1) * 100:+.1f}% since start)")
    return msg + ("\n" + "\n".join(notes) if notes else "")


def apply_balance(acc: dict, bal: float) -> list[str]:
    """New balance -> peak, drawdown breaker, safety stop, milestones. Returns notes for the user."""
    peak = max(acc["peak"], bal)
    fields = {"balance": bal, "peak": peak}
    notes = []
    if bal < acc["start_balance"] * 0.5:
        fields.update(stopped=1, enabled=0)
        notes.append("🛑 Safety breaker: balance is below 50% of the start. Auto-trading STOPPED. "
                     "Review /autotrade stats before restarting.")
    elif bal < peak * 0.85 and acc["balance"] >= acc["peak"] * 0.85:
        # fires once when the balance first drops 15% below the peak; after the 48h pause trading resumes
        # (re-pausing on every balance sync would freeze the account forever, since it can't recover while paused)
        fields["paused_until"] = int(time.time()) + 48 * 3600
        notes.append("⏸ Drawdown breaker: 15% below the peak, so auto-trading is paused for 48h.")
    m = goal_of(acc)
    if acc["balance"] < m <= bal and m < acc["unlock_balance"]:
        notes.append(f"🎯 First goal reached: ${m:,.0f} (double your deposit)! Same rules, next stop "
                     f"${acc['unlock_balance']:,.0f} (day trading unlock).")
    if bal >= acc["unlock_balance"] and not acc["unlocked_notified"]:
        fields["unlocked_notified"] = 1
        notes.append(f"🏁 Milestone: ${bal:,.2f} reached! Day trading is now UNLOCKED: during London/New York "
                     f"hours Midas looks for day trades first and still takes swing trades. The daily profit "
                     f"target (/autotrade rules target 5) can now be used.")
    update_account(acc["chat_id"], **fields)
    return notes


async def settle_live(closed: dict) -> str:
    """A live trade closed: sync the real Binance balance and apply the same breakers."""
    acc = get_account(closed["chat_id"])
    if not acc:
        return ""
    try:
        bal = await binance_live.balance()
    except binance_live.LiveError:
        bal = acc["balance"] + (closed.get("pnl") or 0)
    notes = apply_balance(acc, bal)
    if not closed.get("filled"):
        return ""
    pnl = closed.get("pnl") or 0
    msg = (f"🔌 {'🟢' if pnl > 0 else '🔴'} LIVE trade #{closed['signal_id']} {closed['fsymbol']} {closed['direction']} "
           f"closed: {pnl:+.2f}$ (after fees)\nBinance balance: ${bal:,.2f} "
           f"({(bal / acc['start_balance'] - 1) * 100:+.1f}% since going live)")
    return msg + ("\n" + "\n".join(notes) if notes else "")


# ---------------- the auto-trader ----------------
async def _reads(syms: list[str], tfs: tuple) -> dict:
    sem = asyncio.Semaphore(6)

    async def one(s):
        async with sem:
            try:
                return s, await charts.multi_timeframe(s, tfs)
            except Exception:
                return s, None
    return {k: v for k, v in await asyncio.gather(*(one(s) for s in syms)) if v}


def _reject(acc: dict, sig: dict) -> str | None:
    """Why the auto-trader won't take this researched signal, or None if it's tradable."""
    if "DEX" in (sig.get("source") or ""):
        return f"{sig['symbol']}: only trades on a DEX pool, too thin for the auto-trader"
    if sig["direction"] == "NO_TRADE":
        return f"{sig['symbol']}: research said NO TRADE ({(sig.get('reasons') or [''])[0][:120]})"
    if sig.get("confidence", 0) < min_conf(acc):
        return f"{sig['symbol']}: confidence {sig['confidence']}/10, below the {min_conf(acc)}/10 minimum"
    reason = risk_check(acc, sig["symbol"])
    if reason:
        return f"{sig['symbol']}: {reason}"
    return None


async def _candidates(acc: dict, watch: list[str], mode: str) -> tuple[list[str], dict, int]:
    """Coins to research: the watchlist, or the best of the whole market. Live = Binance Futures only."""
    notes = {}
    if watch:
        syms = list(watch)
    else:
        try:
            cands, n = await screener.scan_market(mode, top=10 if is_live(acc) else 8, hunter=hunter_on(acc["chat_id"]))
            syms = [c["base"] for c in cands]
            notes = {c["base"]: screener.note(c) for c in cands}
        except screener.ScreenError:
            try:
                syms = await market.top_coins(15)
            except market.MarketError:
                syms = ["BTC", "ETH", "SOL", "BNB", "XRP"]
    n = len(syms) if watch or not notes else n
    if is_live(acc):
        listed = []
        for x in syms:
            try:
                if await binance_live.futures_symbol(x):
                    listed.append(x)
            except binance_live.LiveError:
                pass
        syms = listed[:6]
    return syms, notes, n


def pick_mode(acc: dict) -> str:
    unlocked = acc["balance"] >= acc["unlock_balance"]
    hour = dt.datetime.now(dt.timezone.utc).hour
    return "day" if unlocked and 7 <= hour < 17 else "swing"   # day trades only in the active sessions


async def run_once(acc: dict) -> tuple[str, dict | None, int | None, dict | None]:
    """One auto-trading cycle. Returns (status message, signal, signal_id, size)."""
    if is_live(acc):                       # always size from the REAL Binance balance
        try:
            bal = await binance_live.balance()
            apply_balance(acc, bal)
            acc = get_account(acc["chat_id"])
        except binance_live.LiveError as e:
            return f"🔌 Binance problem, no trade: {e}", None, None, None
    reason = risk_check(acc)
    if reason:
        return f"🤖 No new trade: {reason}.", None, None, None
    mode = pick_mode(acc)
    watch = storage.get_watchlist(acc["chat_id"])
    hunter = hunter_on(acc["chat_id"])
    modes = ["day", "swing"] if mode == "day" else ["swing"]     # after unlock: day first, swing as fallback
    picks, reads, notes, screened = [], {}, {}, 0
    for mode in modes:
        syms, notes, n = await _candidates(acc, watch, mode)
        screened = max(screened, n)
        if not syms:
            continue
        tfs = ("1h", "15m", "5m") if mode == "day" else ("1d", "4h", "1h")
        reads = await _reads(syms, tfs)
        if reads:
            picks = await signals.pick_best(reads, max_picks=2)
            if hunter:          # keep hunting through the rest, best-ranked first
                picks += [s for s in (list(notes) or list(reads)) if s in reads and s not in picks]
                picks = picks[:4]
        if picks:
            break
    where = "your watchlist" if watch else f"{screened} liquid coins"
    if not picks:
        return f"🤖 Screened {where} ({'/'.join(modes)}): no clean setup. Waiting is a position too.", None, None, None
    skipped, sig = [], None
    for pick in picks:                     # the best candidate first; if research rejects it, try the next one
        sig = await signals.generate(pick, notes.get(pick, ""), mode=mode, force=hunter)
        why = _reject(acc, sig)
        if not why:
            break
        skipped.append(why)
    else:
        return "🤖 No trade this cycle:\n" + "\n".join(f"• {w}" for w in skipped), sig, None, None
    same_dir = sum(1 for o in open_trades(acc["chat_id"]) if o["direction"] == sig["direction"])
    size = size_trade(acc, sig, same_dir)
    sig["auto"] = True
    if is_live(acc):
        sid = storage.save_signal(acc["chat_id"], sig)
        try:
            msg = await binance_live.open_trade(acc["chat_id"], sid, sig, size, acc["max_leverage"])
        except binance_live.LiveError as e:
            storage.update_signal(sid, status="closed", result="no_trade")
            return f"🔌 {sig['symbol']}: trade not placed. {e}", sig, None, None
        update_account(acc["chat_id"], last_scan=int(time.time()))
        return msg, sig, sid, size
    sid = storage.save_signal(acc["chat_id"], sig)
    record_trade(acc, sid, sig, size)
    update_account(acc["chat_id"], last_scan=int(time.time()))
    return "🤖 Paper trade opened.", sig, sid, size


def stats_text(acc: dict) -> str:
    if is_live(acc):
        with storage.db() as c:
            trades = [dict(r) for r in c.execute("SELECT * FROM live_trades WHERE chat_id=? AND state='closed' "
                                                 "AND filled_at IS NOT NULL", (acc["chat_id"],))]
        for t in trades:
            t["fees"] = 0.0
        filled = trades
    else:
        trades = _trades(acc["chat_id"], "settled=1")
        filled = [t for t in trades if t["fees"]]
    wins = [t for t in filled if (t["pnl"] or 0) > 0]
    days = max(1, (time.time() - acc["created_at"]) / 86400)
    ret = (acc["balance"] / acc["start_balance"] - 1) * 100
    dd = (1 - acc["balance"] / acc["peak"]) * 100 if acc["peak"] else 0
    last = recent_log(acc["chat_id"], 1)
    state = ("🛑 STOPPED" if acc["stopped"] else "⏸ paused" if acc["paused_until"] > time.time()
             else "🟢 ON" if acc["enabled"] else "⚪ OFF")
    unlock = acc["unlock_balance"]
    label = f"LIVE on Binance {binance_live.env_label()}" if is_live(acc) else "PAPER"
    lines = [f"🤖 *Auto-trader ({label})*: {state}" + (" · 🐺 hunter mode" if hunter_on(acc["chat_id"]) else ""),
             f"Balance: *${acc['balance']:,.2f}* (start ${acc['start_balance']:,.0f}, {ret:+.1f}%)",
             f"Peak ${acc['peak']:,.2f} · drawdown {dd:.1f}% · running {days:.0f} day(s)",
             f"Trades: {len(filled)} filled · win rate {len(wins) / len(filled) * 100:.0f}%" if filled else "Trades: none filled yet",
             f"Fees paid: ${sum(t['fees'] or 0 for t in trades):.2f}",
             f"Open now: {len(open_trades(acc['chat_id']))}",
             f"Today: {today_stats(acc['chat_id'])['pnl']:+.2f}$",
             (f"Last scan: {(time.time() - last[0]['ts']) / 3600:.1f}h ago, "
              f"{'trade opened' if last[0]['opened'] else 'no trade'} (why: /autotrade log)") if last
             else "Last scan: none yet" + ("" if acc["enabled"] else " (auto-trader is OFF: /autotrade on)"),
             f"\n*Rules*: risk {acc['risk_pct']:g}%/trade · daily stop -{acc['daily_loss_pct']:g}% · "
             f"max {acc['max_trades_day']} trades/day, {acc['max_open']} open · min conf {min_conf(acc)}/10 · "
             f"max lev {acc['max_leverage']:g}x · risk by grade: A 100%, B 70-85%, C 35-50% · half on a correlated 2nd trade",
             f"First goal ${goal_of(acc):,.0f}: " + ("✅ reached" if acc["balance"] >= goal_of(acc)
                                                       else f"${goal_of(acc) - acc['balance']:,.2f} to go"),
             f"Day trading unlocks at ${unlock:,.0f}: "
             + ("✅ unlocked" if acc["balance"] >= unlock else f"${unlock - acc['balance']:,.2f} to go"),
             ]
    if acc["target_usd"]:
        lines.append(f"Daily target: ${acc['target_usd']:g} (active after unlock)")
    if len(filled) >= 5 and ret > 0:
        per_day = (acc["balance"] / acc["start_balance"]) ** (1 / days) - 1
        if per_day > 0 and acc["balance"] < unlock:
            import math
            need = math.log(unlock / acc["balance"]) / math.log(1 + per_day)
            lines.append(f"At this pace: ~{need:.0f} more days to ${unlock:,.0f} (just an estimate)")
    warn = storage_warning()
    if warn:
        lines.append(warn)
    if len(filled) < 30:
        lines.append(f"_{len(filled)}/30 trades: too early to trust. Go live only after 30+ trades with profit._")
    return "\n".join(lines)
