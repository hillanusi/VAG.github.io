"""Whale tracking: big trades on exchanges (any CEX coin) and on DEX pools (meme coins).
Shows whether whales are buying or selling, the biggest trades, and (for DEX) how many big wallets."""
import os
import statistics
import time
from datetime import datetime

import httpx

import charts

CEX_MIN_USD = float(os.getenv("WHALE_MIN_USD", "50000"))       # big trade on an exchange
DEX_MIN_USD = float(os.getenv("WHALE_MIN_USD_DEX", "3000"))    # big buy/sell on a meme-coin pool


async def _j(c, url, params=None, headers=None):
    try:
        r = await c.get(url, params=params, headers=headers)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _iso(ts: str) -> int:
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


async def recent_trades(sym: dict) -> list[dict]:
    """Normalized recent trades: {t, usd, side, wallet}."""
    src, b = sym["source"], sym["base"]
    async with httpx.AsyncClient(timeout=15) as c:
        name = src["name"]
        if name == "DEX":
            d = await _j(c, f"{charts.GT}/networks/{src['network']}/pools/{src['pool']}/trades",
                         {"trade_volume_in_usd_greater_than": 0}, charts.GT_HEADERS)
            out = []
            for x in (d or {}).get("data", []):
                a = x.get("attributes", {})
                try:
                    out.append({"t": _iso(a["block_timestamp"]), "usd": float(a["volume_in_usd"]),
                                "side": a["kind"], "wallet": a.get("tx_from_address")})
                except (KeyError, ValueError, TypeError):
                    pass
            return out
        if name == "Binance":
            d = await _j(c, "https://data-api.binance.vision/api/v3/aggTrades", {"symbol": f"{b}USDT", "limit": 1000})
            return [{"t": x["T"] // 1000, "usd": float(x["p"]) * float(x["q"]),
                     "side": "sell" if x["m"] else "buy"} for x in d or []]
        if name == "MEXC":
            d = await _j(c, "https://api.mexc.com/api/v3/trades", {"symbol": f"{b}USDT", "limit": 1000})
            return [{"t": x["time"] // 1000, "usd": float(x["price"]) * float(x["qty"]),
                     "side": "sell" if x["isBuyerMaker"] else "buy"} for x in d or []]
        if name == "Gate":
            d = await _j(c, "https://api.gateio.ws/api/v4/spot/trades", {"currency_pair": f"{b}_USDT", "limit": 1000})
            return [{"t": int(float(x["create_time"])), "usd": float(x["price"]) * float(x["amount"]),
                     "side": x["side"]} for x in d or []]
        if name == "KuCoin":
            d = await _j(c, "https://api.kucoin.com/api/v1/market/histories", {"symbol": f"{b}-USDT"})
            return [{"t": int(x["time"]) // 1_000_000_000, "usd": float(x["price"]) * float(x["size"]),
                     "side": x["side"]} for x in (d or {}).get("data") or []]
        if name == "Bybit":
            d = await _j(c, "https://api.bybit.com/v5/market/recent-trade",
                         {"category": "spot", "symbol": f"{b}USDT", "limit": 60})
            return [{"t": int(x["time"]) // 1000, "usd": float(x["price"]) * float(x["size"]),
                     "side": x["side"].lower()} for x in ((d or {}).get("result") or {}).get("list") or []]
        if name == "OKX":
            d = await _j(c, "https://www.okx.com/api/v5/market/trades", {"instId": f"{b}-USDT", "limit": 500})
            return [{"t": int(x["ts"]) // 1000, "usd": float(x["px"]) * float(x["sz"]),
                     "side": x["side"]} for x in (d or {}).get("data") or []]
    return []


def summarize(trades: list[dict], is_dex: bool, min_usd: float | None = None) -> dict:
    if not trades:
        return {"error": "No recent trades available."}
    sizes = sorted(t["usd"] for t in trades)
    p98 = sizes[int(len(sizes) * 0.98) - 1] if len(sizes) > 50 else sizes[-1]
    floor = min_usd or (DEX_MIN_USD if is_dex else CEX_MIN_USD)
    # 'Whale' = top 2% of trades, and at least the floor (so tiny coins don't call $50 trades whales)
    thr = max(floor, p98) if not min_usd else min_usd
    whales = [t for t in trades if t["usd"] >= thr]
    buys = sum(t["usd"] for t in whales if t["side"] == "buy")
    sells = sum(t["usd"] for t in whales if t["side"] == "sell")
    all_buy = sum(t["usd"] for t in trades if t["side"] == "buy")
    all_sell = sum(t["usd"] for t in trades if t["side"] == "sell")
    span_min = max(1, (max(t["t"] for t in trades) - min(t["t"] for t in trades)) // 60)
    net = buys - sells
    if not whales: verdict = "no whale activity in this window"
    elif buys > 2 * max(sells, 1): verdict = "whales are BUYING (accumulation)"
    elif sells > 2 * max(buys, 1): verdict = "whales are SELLING (distribution / dumping)"
    else: verdict = "whales are mixed (no clear side)"
    out = {
        "window_minutes": span_min, "trades_seen": len(trades), "whale_threshold_usd": round(thr),
        "whale_trades": len(whales), "whale_buy_usd": round(buys), "whale_sell_usd": round(sells),
        "whale_net_usd": round(net), "verdict": verdict,
        "all_trades_buy_vs_sell_usd": [round(all_buy), round(all_sell)],
        "median_trade_usd": round(statistics.median(sizes), 2),
        "biggest": [{"side": t["side"], "usd": round(t["usd"]),
                     "minutes_ago": int((time.time() - t["t"]) // 60)}
                    for t in sorted(whales, key=lambda x: -x["usd"])[:5]],
    }
    if is_dex:
        wb = {t["wallet"] for t in whales if t["side"] == "buy" and t.get("wallet")}
        ws = {t["wallet"] for t in whales if t["side"] == "sell" and t.get("wallet")}
        out["whale_wallets_buying"] = len(wb)
        out["whale_wallets_selling"] = len(ws)
        top = {}
        for t in whales:
            if t.get("wallet"):
                top[t["wallet"]] = top.get(t["wallet"], 0) + (t["usd"] if t["side"] == "buy" else -t["usd"])
        if top:
            w, v = max(top.items(), key=lambda kv: abs(kv[1]))
            out["most_active_whale"] = {"wallet": f"{w[:6]}…{w[-4:]}", "net_usd": round(v)}
            if len(whales) >= 4 and abs(v) > 0.5 * (buys + sells):
                out["warning"] = "one wallet is most of the whale flow, so a single holder can move this coin"
    return out


async def get(coin: str) -> dict:
    try:
        sym = await charts.resolve(charts.parse_symbol(coin))
    except charts.ChartError as e:
        return {"error": str(e)}
    if sym["market"] != "crypto":
        return {"error": "Whale tracking is for crypto coins."}
    trades = await recent_trades(sym)
    out = summarize(trades, sym["source"]["name"] == "DEX")
    out["coin"], out["source"] = sym["display"], charts.source_label(sym)
    return out


def render(w: dict) -> str:
    if "error" in w:
        return f"🐋 {w['error']}"
    lines = [f"🐋 *Whales on {w['coin']}*  (last {w['window_minutes']} min, {w['trades_seen']} trades)",
             f"Whale = trade over ${w['whale_threshold_usd']:,}",
             f"*{w['verdict']}*",
             f"Whale buys: ${w['whale_buy_usd']:,}  ·  sells: ${w['whale_sell_usd']:,}  ·  net: ${w['whale_net_usd']:+,}"]
    if "whale_wallets_buying" in w:
        lines.append(f"Big wallets buying: {w['whale_wallets_buying']} · selling: {w['whale_wallets_selling']}")
    if w.get("most_active_whale"):
        m = w["most_active_whale"]
        lines.append(f"Most active whale: `{m['wallet']}` net ${m['net_usd']:+,}")
    if w.get("warning"):
        lines.append(f"⚠️ {w['warning']}")
    if w["biggest"]:
        lines.append("\n*Biggest trades*")
        for t in w["biggest"]:
            lines.append(f"{'🟢 BUY' if t['side'] == 'buy' else '🔴 SELL'} ${t['usd']:,} · {t['minutes_ago']} min ago")
    lines.append(f"\n📡 _{w['source']}_")
    return "\n".join(lines)


async def new_big_trades(coin: str, min_usd: float, since: int) -> tuple[list[dict], int, str]:
    """For alerts: trades >= min_usd newer than `since`. Returns (trades, newest_ts, display)."""
    sym = await charts.resolve(charts.parse_symbol(coin))
    trades = await recent_trades(sym)
    newest = max([t["t"] for t in trades], default=since)
    big = [t for t in trades if t["t"] > since and t["usd"] >= min_usd]
    return sorted(big, key=lambda t: t["t"]), newest, sym["display"]
