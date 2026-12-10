"""LIVE trading on Binance USDⓈ-M Futures (long AND short), with Demo mode.

Safety design:
  - OFF by default. Needs BINANCE_API_KEY + BINANCE_API_SECRET in Railway Variables, then /live on in Telegram.
  - BINANCE_DEMO=1 (default) trades on Binance Demo (fake money, demo-fapi.binance.com).
    Real money needs BINANCE_DEMO=0 on purpose.
  - Your API key must have Futures trading ON and Withdrawals OFF: Midas can never move money out.
  - Isolated margin, low leverage (max 2x by default), one-way mode.
  - Every position gets a stop loss on Binance itself (it protects you even if Midas or Railway goes down),
    plus TP1 (half) and TP2 (rest). After TP1, the stop moves to entry (breakeven).
  - /panic closes everything and turns auto-trading off.
"""
import asyncio
import hashlib
import hmac
import logging
import math
import os
import time
from urllib.parse import urlencode

import httpx

import storage

log = logging.getLogger(__name__)

API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")
DEMO = os.getenv("BINANCE_DEMO", "1") != "0"
BASE = os.getenv("BINANCE_FAPI_URL") or ("https://demo-fapi.binance.com" if DEMO else "https://fapi.binance.com")
PREFIXES = ["", "1000", "1000000"]          # e.g. PEPE trades as 1000PEPEUSDT on futures

SCHEMA = """
CREATE TABLE IF NOT EXISTS live_trades (
    signal_id INTEGER PRIMARY KEY, chat_id INTEGER, symbol TEXT, fsymbol TEXT, mult REAL,
    direction TEXT, mode TEXT, qty REAL, entry REAL, stop REAL, tp1 REAL, tp2 REAL,
    entry_order_id INTEGER, sl_algo INTEGER, tp1_algo INTEGER, tp2_algo INTEGER,
    state TEXT,                 -- pending | open | closed
    be_moved INTEGER DEFAULT 0, opened_at INTEGER, filled_at INTEGER, closed_at INTEGER,
    expires_at INTEGER, fill_price REAL, risk_usd REAL, pnl REAL, note TEXT
);
"""


class LiveError(Exception):
    pass


def enabled() -> bool:
    return bool(API_KEY and API_SECRET)


def env_label() -> str:
    return "DEMO (fake money)" if DEMO else "REAL MONEY"


def init():
    with storage.db() as c:
        c.executescript(SCHEMA)


# ---------------- signed HTTP client ----------------
_offset = 0


async def _sync_time():
    global _offset
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(BASE + "/fapi/v1/time")
            _offset = r.json()["serverTime"] - int(time.time() * 1000)
    except Exception:
        _offset = 0


async def req(method: str, path: str, params: dict | None = None, signed: bool = True):
    params = {k: v for k, v in (params or {}).items() if v is not None}
    headers = {"X-MBX-APIKEY": API_KEY}
    if signed:
        if not enabled():
            raise LiveError("Binance keys are missing. Add BINANCE_API_KEY and BINANCE_API_SECRET in Railway Variables.")
        params["timestamp"] = int(time.time() * 1000) + _offset
        params["recvWindow"] = 10000
    qs = urlencode(params)
    if signed:
        qs += "&signature=" + hmac.new(API_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
    url = BASE + path + ("?" + qs if qs else "")
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.request(method, url, headers=headers)
    try:
        data = r.json()
    except Exception:
        data = {"msg": r.text[:200]}
    if r.status_code == 451 or r.status_code == 403:
        raise LiveError("Binance blocked this server's location. Move the Railway service to a Europe/Asia "
                        "region (Settings, then Region).")
    if r.status_code >= 400:
        code = data.get("code") if isinstance(data, dict) else r.status_code
        msg = data.get("msg") if isinstance(data, dict) else data
        if code in (-2014, -2015, -1022):
            msg += " (check the API key/secret, Futures permission, and IP restriction)"
        raise LiveError(f"Binance error {code}: {msg}")
    return data


# ---------------- market rules (step size, tick size, min notional) ----------------
_info: dict = {"t": 0, "symbols": {}}


async def exchange_info() -> dict:
    if time.time() - _info["t"] < 3600 and _info["symbols"]:
        return _info["symbols"]
    d = await req("GET", "/fapi/v1/exchangeInfo", signed=False)
    out = {}
    for s in d.get("symbols", []):
        if s.get("status") != "TRADING" or s.get("quoteAsset") != "USDT" or s.get("contractType") != "PERPETUAL":
            continue
        f = {x["filterType"]: x for x in s.get("filters", [])}
        out[s["symbol"]] = {
            "step": float(f.get("MARKET_LOT_SIZE", f.get("LOT_SIZE", {})).get("stepSize", 0.001)),
            "lot_step": float(f.get("LOT_SIZE", {}).get("stepSize", 0.001)),
            "min_qty": float(f.get("LOT_SIZE", {}).get("minQty", 0)),
            "tick": float(f.get("PRICE_FILTER", {}).get("tickSize", 0.01)),
            "min_notional": float(f.get("MIN_NOTIONAL", {}).get("notional", 5)),
        }
    _info.update(t=time.time(), symbols=out)
    return out


async def futures_symbol(base: str) -> tuple[str, float] | None:
    """'PEPE' -> ('1000PEPEUSDT', 1000). Returns None if not on Binance Futures."""
    info = await exchange_info()
    for p in PREFIXES:
        sym = f"{p}{base.upper()}USDT"
        if sym in info:
            return sym, float(p or 1)
    return None


def _dec(step: float) -> int:
    return max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0


def fmt_qty(q: float, step: float) -> str:
    q = math.floor(q / step + 1e-9) * step
    return f"{q:.{_dec(step)}f}"


def fmt_price(p: float, tick: float) -> str:
    p = round(p / tick) * tick
    return f"{p:.{_dec(tick)}f}"


# ---------------- account ----------------
async def balance() -> float:
    d = await req("GET", "/fapi/v2/balance")
    for a in d:
        if a.get("asset") == "USDT":
            return float(a.get("balance", 0))
    return 0.0


async def positions() -> dict:
    d = await req("GET", "/fapi/v3/positionRisk")
    return {p["symbol"]: float(p["positionAmt"]) for p in d if float(p.get("positionAmt", 0)) != 0}


async def prepare_account():
    """One-way mode. Called when you turn live on."""
    await _sync_time()
    try:
        await req("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"})
    except LiveError as e:
        if "-4059" not in str(e):      # -4059 = already one-way
            log.info("position mode: %s", e)


async def _setup_symbol(fsym: str, leverage: int):
    try:
        await req("POST", "/fapi/v1/marginType", {"symbol": fsym, "marginType": "ISOLATED"})
    except LiveError as e:
        if "-4046" not in str(e):      # -4046 = already isolated
            raise
    await req("POST", "/fapi/v1/leverage", {"symbol": fsym, "leverage": leverage})


async def mark_price(fsym: str) -> float:
    d = await req("GET", "/fapi/v1/premiumIndex", {"symbol": fsym}, signed=False)
    return float(d["markPrice"])


# ---------------- orders ----------------
async def _algo(fsym, side, typ, trigger, tick, qty=None, step=None, close=False):
    p = {"algoType": "CONDITIONAL", "symbol": fsym, "side": side, "type": typ,
         "triggerPrice": fmt_price(trigger, tick), "workingType": "MARK_PRICE", "priceProtect": "true"}
    if close:
        p["closePosition"] = "true"
    else:
        p["quantity"] = fmt_qty(qty, step)
        p["reduceOnly"] = "true"
    d = await req("POST", "/fapi/v1/algoOrder", p)
    return d.get("algoId")


async def _cancel_algo(algo_id):
    if not algo_id:
        return
    try:
        await req("DELETE", "/fapi/v1/algoOrder", {"algoId": algo_id})
    except LiveError as e:
        log.info("cancel algo %s: %s", algo_id, e)


async def _cancel_all(fsym: str):
    try:
        for o in await req("GET", "/fapi/v1/openAlgoOrders", {"symbol": fsym}) or []:
            await _cancel_algo(o.get("algoId"))
    except LiveError as e:
        log.info("list algo %s: %s", fsym, e)
    try:
        await req("DELETE", "/fapi/v1/allOpenOrders", {"symbol": fsym})
    except LiveError as e:
        log.info("cancel orders %s: %s", fsym, e)


async def _protect(t: dict):
    """Stop loss (whole position), TP1 (half), TP2 (rest) as Binance conditional orders."""
    info = (await exchange_info())[t["fsymbol"]]
    close_side = "SELL" if t["direction"] == "LONG" else "BUY"
    m = t["mult"]
    sl = await _algo(t["fsymbol"], close_side, "STOP_MARKET", t["stop"] * m, info["tick"], close=True)
    half = math.floor((t["qty"] / 2) / info["lot_step"]) * info["lot_step"]
    tp1 = None
    if half >= info["min_qty"] and half * t["tp1"] * m >= info["min_notional"]:
        tp1 = await _algo(t["fsymbol"], close_side, "TAKE_PROFIT_MARKET", t["tp1"] * m, info["tick"],
                          qty=half, step=info["lot_step"])
    tp2 = await _algo(t["fsymbol"], close_side, "TAKE_PROFIT_MARKET", t["tp2"] * m, info["tick"], close=True)
    _update(t["signal_id"], sl_algo=sl, tp1_algo=tp1, tp2_algo=tp2)
    t.update(sl_algo=sl, tp1_algo=tp1, tp2_algo=tp2)


def _p(x: float) -> str:
    """Readable price: 95300, 2.415, 0.0000109 (no scientific notation)."""
    if x >= 100: return f"{x:,.2f}"
    if x >= 1: return f"{x:.4f}".rstrip("0").rstrip(".")
    return f"{x:.10f}".rstrip("0")


def _update(sid: int, **f):
    with storage.db() as c:
        c.execute(f"UPDATE live_trades SET {', '.join(k + '=?' for k in f)} WHERE signal_id=?", (*f.values(), sid))


def open_live(chat_id: int | None = None) -> list[dict]:
    q, a = "SELECT * FROM live_trades WHERE state IN ('pending','open')", ()
    if chat_id is not None:
        q += " AND chat_id=?"; a = (chat_id,)
    with storage.db() as c:
        return [dict(r) for r in c.execute(q, a)]


def live_today(chat_id: int, day_start: int) -> dict:
    with storage.db() as c:
        opened = c.execute("SELECT COUNT(*) n FROM live_trades WHERE chat_id=? AND opened_at>=?",
                           (chat_id, day_start)).fetchone()["n"]
        pnl = c.execute("SELECT COALESCE(SUM(pnl),0) p FROM live_trades WHERE chat_id=? AND state='closed' "
                        "AND closed_at>=?", (chat_id, day_start)).fetchone()["p"]
    return {"opened": opened, "pnl": pnl}


async def open_trade(chat_id: int, sid: int, sig: dict, size: dict, max_leverage: float) -> str:
    """Place the entry. Market if price is already in the entry zone (then protect at once), else a limit order."""
    base = sig["symbol"].split("/")[0]
    fs = await futures_symbol(base)
    if not fs:
        raise LiveError(f"{base} isn't listed on Binance Futures, so it can't be traded live.")
    fsym, m = fs
    info = (await exchange_info())[fsym]
    entry = (sig["entry_low"] + sig["entry_high"]) / 2
    want = size["qty"] / m                        # contract quantity (1000PEPE = 1000 PEPE)
    step = info["lot_step"]
    qty_f = float(fmt_qty(want, step))            # round DOWN to Binance's step (never more risk)
    if qty_f < info["min_qty"] or qty_f * entry * m < info["min_notional"]:
        # one step UP is allowed only if risk stays <= 1.25x the planned risk and leverage stays within limits
        up = max(math.ceil(want / step - 1e-9) * step, info["min_qty"])
        while up * entry * m < info["min_notional"]:
            up += step
        per_unit = abs(entry - sig["stop_loss"]) * m
        bal_cap = size["notional"] / max(size["leverage"], 1e-9) * max_leverage if size["leverage"] else 0
        if up * per_unit <= size["risk_usd"] * 1.25 and (not bal_cap or up * entry * m <= bal_cap):
            qty_f = float(fmt_qty(up, step))
        else:
            raise LiveError(f"Trade too small for Binance: planned ≈{size['notional']:.2f}$ but {fsym} needs at "
                            f"least {info['min_notional']:g}$ per order, and rounding up would risk too much. "
                            f"Add funds or trade smaller coins.")
    q_str = fmt_qty(qty_f, step)
    # Leverage: enough for the position size, never so high that liquidation comes before the stop loss.
    bal_est = size["notional"] / size["leverage"] if size.get("leverage") else size["notional"]
    need = max(1, math.ceil(qty_f * entry * m / max(bal_est, 1e-9) - 1e-9))
    stop_pct = abs(entry - sig["stop_loss"]) / entry
    safe = max(1, int(0.8 / stop_pct)) if stop_pct > 0 else 1   # liquidation ~ 1/lev away; keep 20% buffer
    lev = max(need, min(int(math.ceil(max_leverage)), safe)) if need <= safe else None
    if lev is None:
        raise LiveError(f"Skipped: this trade would need {need}x leverage, but with a {stop_pct * 100:.1f}% stop "
                        f"anything above {safe}x risks liquidation before the stop loss.")
    lev = min(lev, max(1, int(math.ceil(max_leverage))))
    await _setup_symbol(fsym, lev)
    side = "BUY" if sig["direction"] == "LONG" else "SELL"
    now = int(time.time())
    hold = 4 * 3600 if sig.get("mode") == "day" else 48 * 3600
    mark = await mark_price(fsym) / m
    in_zone = sig["entry_low"] <= mark <= sig["entry_high"]
    row = {"signal_id": sid, "chat_id": chat_id, "symbol": sig["symbol"], "fsymbol": fsym, "mult": m,
           "direction": sig["direction"], "mode": sig.get("mode", "swing"), "qty": qty_f, "entry": entry,
           "stop": sig["stop_loss"], "tp1": sig["tp1"], "tp2": sig["tp2"], "opened_at": now,
           "expires_at": now + hold, "risk_usd": size["risk_usd"], "state": "pending"}
    if in_zone:
        o = await req("POST", "/fapi/v1/order", {"symbol": fsym, "side": side, "type": "MARKET",
                                                  "quantity": q_str, "newOrderRespType": "RESULT"})
        row.update(entry_order_id=o.get("orderId"), state="open", filled_at=now,
                   fill_price=float(o.get("avgPrice") or mark * m) / m)
    else:
        o = await req("POST", "/fapi/v1/order", {
            "symbol": fsym, "side": side, "type": "LIMIT", "timeInForce": "GTD",
            "goodTillDate": (now + hold) * 1000, "quantity": q_str,
            "price": fmt_price(entry * m, info["tick"])})
        row["entry_order_id"] = o.get("orderId")
    with storage.db() as c:
        cols = ", ".join(row)
        c.execute(f"INSERT OR REPLACE INTO live_trades ({cols}) VALUES ({', '.join('?' * len(row))})",
                  tuple(row.values()))
    if row["state"] == "open":
        try:
            await _protect(row)
        except LiveError as e:          # never leave a position without a stop
            await _flatten(row)
            _update(sid, state="closed", closed_at=int(time.time()), pnl=0, note=f"protection failed: {e}")
            raise LiveError(f"Couldn't place the stop loss, so I closed the position right away: {e}")
        tps = "TP1 (half) and TP2" if row.get("tp1_algo") else "TP2 (too small to split in half, so TP2 closes it all)"
        return (f"✅ LIVE {env_label()}: {sig['direction']} {q_str} {fsym} filled at market ≈ "
                f"{_p(row['fill_price'])}. Stop loss and {tps} are placed on Binance.")
    return (f"⏳ LIVE {env_label()}: limit {side} {q_str} {fsym} at {_p(entry)} placed. When it fills, "
            f"I'll place the stop loss and targets on Binance. It auto-cancels after {hold // 3600}h.")


async def _flatten(t: dict):
    await _cancel_all(t["fsymbol"])
    pos = (await positions()).get(t["fsymbol"], 0)
    if pos:
        info = (await exchange_info())[t["fsymbol"]]
        await req("POST", "/fapi/v1/order", {"symbol": t["fsymbol"], "side": "SELL" if pos > 0 else "BUY",
                                              "type": "MARKET", "quantity": fmt_qty(abs(pos), info["lot_step"]),
                                              "reduceOnly": "true"})


async def _realized(t: dict) -> float:
    start = (t["filled_at"] or t["opened_at"]) * 1000 - 60_000
    total = 0.0
    for kind in ("REALIZED_PNL", "COMMISSION", "FUNDING_FEE"):
        try:
            d = await req("GET", "/fapi/v1/income", {"symbol": t["fsymbol"], "incomeType": kind,
                                                       "startTime": start, "limit": 1000})
            total += sum(float(x["income"]) for x in d)
        except LiveError:
            pass
    return round(total, 4)


async def watch() -> list[tuple[int, str, dict | None]]:
    """Run every ~20s. Places protection after fills, moves stop to breakeven after TP1, settles closed trades.
    Returns (chat_id, message, closed_trade_or_None) for the bot to send."""
    trades = open_live()
    if not trades:
        return []
    out = []
    pos = await positions()
    now = int(time.time())
    for t in trades:
        try:
            if t["state"] == "pending":
                o = await req("GET", "/fapi/v1/order", {"symbol": t["fsymbol"], "orderId": t["entry_order_id"]})
                st, filled = o.get("status"), float(o.get("executedQty", 0))
                if st == "FILLED" or (st in ("EXPIRED", "CANCELED") and filled > 0):
                    t.update(state="open", qty=filled, filled_at=now, fill_price=float(o.get("avgPrice") or t["entry"] * t["mult"]) / t["mult"])
                    _update(t["signal_id"], state="open", qty=filled, filled_at=now, fill_price=t["fill_price"])
                    try:
                        await _protect(t)
                    except LiveError as e:          # never leave a position without a stop
                        await _flatten(t)
                        pnl = await _realized(t)
                        _update(t["signal_id"], state="closed", closed_at=int(time.time()), pnl=pnl,
                                note=f"protection failed: {e}")
                        out.append((t["chat_id"], f"⚠️ LIVE #{t['signal_id']} {t['fsymbol']} filled, but I couldn't "
                                                  f"place the stop loss, so I closed it right away: {e}",
                                    {**t, "pnl": pnl, "filled": True}))
                        continue
                    out.append((t["chat_id"], f"▶️ LIVE #{t['signal_id']} {t['fsymbol']} {t['direction']} filled at "
                                              f"{_p(t['fill_price'])}. Stop loss + targets placed on Binance.", None))
                elif st in ("EXPIRED", "CANCELED", "REJECTED"):
                    _update(t["signal_id"], state="closed", closed_at=now, pnl=0, note="entry not filled")
                    out.append((t["chat_id"], f"⌛ LIVE #{t['signal_id']} {t['fsymbol']}: entry not filled, cancelled. "
                                              f"No money used.", {**t, "pnl": 0, "filled": False}))
                continue
            amt = pos.get(t["fsymbol"], 0)
            if amt == 0:                                   # closed by SL / TP2 / manual
                await asyncio.sleep(1)
                await _cancel_all(t["fsymbol"])
                pnl = await _realized(t)
                _update(t["signal_id"], state="closed", closed_at=now, pnl=pnl)
                out.append((t["chat_id"], None, {**t, "pnl": pnl, "filled": True}))
                continue
            if not t["be_moved"] and t["tp1_algo"] and abs(amt) <= t["qty"] * 0.6:   # TP1 done -> breakeven
                info = (await exchange_info())[t["fsymbol"]]
                await _cancel_algo(t["sl_algo"])
                close_side = "SELL" if t["direction"] == "LONG" else "BUY"
                new_sl = await _algo(t["fsymbol"], close_side, "STOP_MARKET",
                                     (t["fill_price"] or t["entry"]) * t["mult"], info["tick"], close=True)
                _update(t["signal_id"], sl_algo=new_sl, be_moved=1)
                out.append((t["chat_id"], f"✅ LIVE #{t['signal_id']} {t['fsymbol']}: TP1 hit, half closed. "
                                          f"Stop moved to entry, so this trade can't lose now.", None))
            if t["mode"] == "day" and now - (t["filled_at"] or now) > 20 * 3600:            # day trade: end of day
                await _flatten(t)
                await asyncio.sleep(1)
                pnl = await _realized(t)
                _update(t["signal_id"], state="closed", closed_at=now, pnl=pnl, note="end of day")
                out.append((t["chat_id"], f"🔔 LIVE #{t['signal_id']} {t['fsymbol']}: end of day, closed at market.",
                            {**t, "pnl": pnl, "filled": True}))
        except LiveError as e:
            log.warning("live watch #%s: %s", t["signal_id"], e)
    return out


async def panic(chat_id: int) -> str:
    """Kill switch: cancel every order and close every Midas position for this chat."""
    done = []
    for t in open_live(chat_id):
        try:
            await _flatten(t)
            pnl = await _realized(t) if t["state"] == "open" else 0.0
            _update(t["signal_id"], state="closed", closed_at=int(time.time()), pnl=pnl,
                    filled_at=t["filled_at"] if t["state"] == "open" else None, note="panic close")
            done.append(f"{t['fsymbol']} ({pnl:+.2f}$)")
        except LiveError as e:
            done.append(f"{t['fsymbol']} (error: {e})")
    return "🛑 PANIC: " + (f"closed {', '.join(done)}." if done else "no open Midas trades.")


async def status_text(chat_id: int) -> str:
    lines = [f"🔌 *Binance {env_label()}*", f"Server: {BASE}"]
    try:
        bal = await balance()
        lines.append(f"Futures USDT balance: *${bal:,.2f}*")
        pos = await positions()
        lines.append("Open positions: " + (", ".join(f"{k} {v:+g}" for k, v in pos.items()) if pos else "none"))
    except LiveError as e:
        lines.append(f"⚠️ {e}")
    mine = open_live(chat_id)
    if mine:
        lines.append("Midas trades: " + ", ".join(f"#{t['signal_id']} {t['fsymbol']} {t['direction']} ({t['state']})"
                                                  for t in mine))
    return "\n".join(lines)
