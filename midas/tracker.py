"""Scores every signal against real price action so you can see if Midas is actually good.

Rules (simple, standard):
- pending: waits for price to enter the entry zone (fill at middle of zone). Not filled in 48h → expired.
  If TP1 is reached before entry, the trade is missed → expired.
- active: SL hit → loss (-1R). TP1 hit → close half, move SL to breakeven.
- after TP1: TP2 hit → win (half at TP1 + half at TP2). Back to entry → small win (half at TP1).
- If a candle touches both SL and TP, we assume SL first (conservative).
- Active longer than 14 days → expired (not counted).
"""
import logging
import time

import charts, storage

log = logging.getLogger(__name__)
PENDING_MAX = 48 * 3600
ACTIVE_MAX = 14 * 24 * 3600
DAY_PENDING_MAX = 4 * 3600      # day trade entry must fill within 4h
DAY_ACTIVE_MAX = 20 * 3600      # day trades are closed at market after 20h (end of day)


def step(s: dict, bars: list[dict], now: int | None = None) -> list[str]:
    """Advance one signal through new candles. Mutates s, returns event messages."""
    now = now or int(time.time())
    long = s["direction"] == "LONG"
    entry = (s["entry_low"] + s["entry_high"]) / 2
    events = []

    def hit_up(bar, lvl): return bar["h"] >= lvl
    def hit_dn(bar, lvl): return bar["l"] <= lvl
    def reached(bar, lvl, favorable=True):
        return hit_up(bar, lvl) if long == favorable else hit_dn(bar, lvl)

    closed_bars = bars[:-1]          # the last candle is still forming: score it once it has closed
    for b in closed_bars:
        if b["t"] <= s["last_checked"]:
            continue
        if s["status"] == "pending":
            if reached(b, s["tp1"]):
                s.update(status="closed", result="expired")
                events.append(f"⏭ #{s['id']} {s['symbol']}: price ran to TP1 without filling the entry. Missed, not counted.")
                break
            if b["l"] <= s["entry_high"] and b["h"] >= s["entry_low"]:
                s["status"] = "active"
                events.append(f"▶️ #{s['id']} {s['symbol']} {s['direction']}: entry filled around {entry:.6g}")
            else:
                continue
        if s["status"] == "active":
            if reached(b, s["stop_loss"], favorable=False):
                s.update(status="closed", result="sl", r_multiple=-1.0)
                events.append(f"❌ #{s['id']} {s['symbol']}: stop loss hit (-1R)")
                break
            if reached(b, s["tp2"]):
                r = round(0.5 * s["rr1"] + 0.5 * s["rr2"], 2)
                s.update(status="closed", result="tp2", r_multiple=r)
                events.append(f"🏆 #{s['id']} {s['symbol']}: TP2 hit! (+{r}R)")
                break
            if reached(b, s["tp1"]):
                s["status"] = "tp1"
                events.append(f"✅ #{s['id']} {s['symbol']}: TP1 hit. Take half profit, move SL to entry {entry:.6g}")
                continue
        if s["status"] == "tp1":
            if reached(b, s["tp2"]):
                r = round(0.5 * s["rr1"] + 0.5 * s["rr2"], 2)
                s.update(status="closed", result="tp2", r_multiple=r)
                events.append(f"🏆 #{s['id']} {s['symbol']}: TP2 hit! (+{r}R)")
                break
            if reached(b, entry, favorable=False):
                r = round(0.5 * s["rr1"], 2)
                s.update(status="closed", result="tp1_be", r_multiple=r)
                events.append(f"🟰 #{s['id']} {s['symbol']}: back to entry after TP1, closed (+{r}R)")
                break

    if closed_bars:
        s["last_checked"] = max(s["last_checked"], closed_bars[-1]["t"])
    age = now - s["created_at"]
    day = s.get("mode") == "day"
    if s["status"] == "closed":
        return events
    if day and s["status"] == "pending" and age > DAY_PENDING_MAX:
        s.update(status="closed", result="expired")
        events.append(f"⌛ #{s['id']} {s['symbol']} day trade: entry not filled in 4h, cancelled.")
    elif day and s["status"] in ("active", "tp1") and age > DAY_ACTIVE_MAX and bars:
        price = bars[-1]["c"]
        risk = abs(entry - s["stop_loss"]) or 1
        move = (price - entry) if long else (entry - price)
        r_open = move / risk
        r = round(0.5 * s["rr1"] + 0.5 * r_open, 2) if s["status"] == "tp1" else round(r_open, 2)
        s.update(status="closed", result="eod", r_multiple=r)
        events.append(f"🔔 #{s['id']} {s['symbol']} day trade: end of day, close it now at about {price:.6g} ({r:+}R)")
    elif s["status"] == "pending" and age > PENDING_MAX:
        s.update(status="closed", result="expired")
        events.append(f"⌛ #{s['id']} {s['symbol']}: entry never filled in 48h, expired.")
    elif s["status"] in ("active", "tp1") and age > ACTIVE_MAX:
        s.update(status="closed", result="expired")
        events.append(f"⌛ #{s['id']} {s['symbol']}: open 14 days, expired (not counted).")
    return events


async def check(bot) -> None:
    for s in storage.open_signals():
        try:
            tf = "5m" if s.get("mode") == "day" else "15m"
            bars = await charts.candles(charts.parse_symbol(s["symbol"]), tf, limit=300)
        except charts.ChartError as e:
            log.warning("tracker skip #%s: %s", s["id"], e)
            continue
        events = step(s, bars)
        storage.update_signal(s["id"], status=s["status"], result=s.get("result"),
                              r_multiple=s.get("r_multiple"), last_checked=s["last_checked"])
        if s["status"] == "closed":
            import autotrade
            try:
                msg = autotrade.settle(s)
                if msg:
                    events.append(msg)
            except Exception as e:
                log.warning("paper settle failed #%s: %s", s["id"], e)
        for msg in events:
            try:
                await bot.send_message(s["chat_id"], msg)
            except Exception as e:
                log.warning("notify failed: %s", e)


def stats(chat_id: int | None = None) -> str:
    rows = storage.closed_signals(chat_id)
    if not rows:
        return "📈 No finished signals yet. Stats appear once trades hit TP or SL."
    wins = [r for r in rows if (r["r_multiple"] or 0) > 0]
    total_r = sum(r["r_multiple"] or 0 for r in rows)
    by_mkt = {}
    for r in rows:
        m = by_mkt.setdefault(r["market"] or "other", [0, 0])
        m[0] += 1; m[1] += (r["r_multiple"] or 0) > 0
    lines = [
        "📈 *Midas track record*",
        f"Trades scored: {len(rows)}",
        f"Win rate: *{len(wins) / len(rows) * 100:.0f}%*  ({len(wins)}W / {len(rows) - len(wins)}L)",
        f"Total: *{total_r:+.2f}R*  ·  Avg per trade: {total_r / len(rows):+.2f}R",
    ]
    for mkt, (n, w) in by_mkt.items():
        lines.append(f"{mkt}: {w}/{n} wins")
    for mode, label in (("swing", "Swing"), ("day", "Day trades")):
        sub = [r for r in rows if (r.get("mode") or "swing") == mode]
        if sub:
            w = sum(1 for r in sub if (r["r_multiple"] or 0) > 0)
            tr = sum(r["r_multiple"] or 0 for r in sub)
            lines.append(f"{label}: {w}/{len(sub)} wins, {tr:+.2f}R")
    lines.append("\n_R = what you risked. +2R means you made 2x your risk. "
                 "Positive total R over 30+ trades = a real edge._")
    if len(rows) < 30:
        lines.append(f"_Only {len(rows)} trades so far, too early to trust. Paper trade until 30+._")
    return "\n".join(lines)


def weekly_stats(chat_id: int) -> str:
    since = int(time.time()) - 7 * 86400
    rows = storage.signals_since(chat_id, since)
    if not rows:
        return "No signals this week."
    scored = [r for r in rows if r["result"] in ("tp2", "tp1_be", "sl", "eod")]
    no_trade = sum(1 for r in rows if r["result"] == "no_trade")
    open_ = sum(1 for r in rows if r["status"] in ("pending", "active", "tp1"))
    lines = [f"Signals: {len(rows)} ({len(scored)} finished, {open_} still open, {no_trade} no-trade calls)"]
    if scored:
        wins = [r for r in scored if (r["r_multiple"] or 0) > 0]
        tot = sum(r["r_multiple"] or 0 for r in scored)
        lines.append(f"Win rate: *{len(wins) / len(scored) * 100:.0f}%* ({len(wins)}W / {len(scored) - len(wins)}L) · Total *{tot:+.2f}R*")
        best = max(scored, key=lambda r: r["r_multiple"] or 0)
        worst = min(scored, key=lambda r: r["r_multiple"] or 0)
        lines.append(f"Best: #{best['id']} {best['symbol']} {best['direction']} ({best['r_multiple']:+.2f}R)")
        lines.append(f"Worst: #{worst['id']} {worst['symbol']} {worst['direction']} ({worst['r_multiple']:+.2f}R)")
        for mode, label in (("swing", "Swing"), ("day", "Day")):
            sub = [r for r in scored if (r.get("mode") or "swing") == mode]
            if sub:
                w = sum(1 for r in sub if (r["r_multiple"] or 0) > 0)
                lines.append(f"{label}: {w}/{len(sub)} wins, {sum(r['r_multiple'] or 0 for r in sub):+.2f}R")
    return "\n".join(lines)
