#!/usr/bin/env python3
"""Midas chart engine for the Claude skill. Standard library only.

  python analyze.py read BTC              swing read: 1D / 4H / 1H (+ BTC context, funding)
  python analyze.py read PEPE --day       day-trade read: 4H / 1H / 15M / 5M
  python analyze.py hunt                  screen the liquid crypto market, best candidates first
  python analyze.py hunt --day --top 10
  python analyze.py check --dir LONG --entry 100 101 --sl 95 --tp1 110 --tp2 120 \
                          [--price 100.5] [--atr 1.2] [--day] [--balance 500 --risk 1 --conf 7]

Crypto candles: Binance, then KuCoin, Gate, MEXC, Bybit, OKX, then DEX pools (GeckoTerminal).
Forex / gold need TWELVE_DATA_API_KEY in the environment; otherwise use web search for those.
Prints JSON. Never guesses: if no data source answers, it says so.
"""
import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "midas-skill/1.0", "accept": "application/json"}
FIAT = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "XAU", "XAG"}
ALIASES = {"GOLD": "XAUUSD", "SILVER": "XAGUSD"}
MIN_RR = 1.5


# ---------------------------------------------------------------- data
def get(url, params=None, headers=None, timeout=12):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={**UA, **(headers or {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _rows(rows, t, o, h, l, c, v, ms=False, newest_first=False):
    out = [{"t": int(float(r[t])) // (1000 if ms else 1), "o": float(r[o]), "h": float(r[h]),
            "l": float(r[l]), "c": float(r[c]), "v": float(r[v])} for r in rows]
    return out[::-1] if newest_first else out


EX = {
    "Binance": ("https://data-api.binance.vision/api/v3/klines",
                lambda b, tf, n: {"symbol": f"{b}USDT", "interval": tf, "limit": n},
                {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
                lambda d: _rows(d, 0, 1, 2, 3, 4, 5, ms=True) if isinstance(d, list) and d else None),
    "KuCoin": ("https://api.kucoin.com/api/v1/market/candles",
               lambda b, tf, n: {"symbol": f"{b}-USDT", "type": tf},
               {"5m": "5min", "15m": "15min", "1h": "1hour", "4h": "4hour", "1d": "1day"},
               lambda d: _rows(d["data"], 0, 1, 3, 4, 2, 5, newest_first=True)
               if isinstance(d, dict) and d.get("data") else None),
    "Gate": ("https://api.gateio.ws/api/v4/spot/candlesticks",
             lambda b, tf, n: {"currency_pair": f"{b}_USDT", "interval": tf, "limit": n},
             {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
             lambda d: _rows(d, 0, 5, 3, 4, 2, 6) if isinstance(d, list) and d else None),
    "MEXC": ("https://api.mexc.com/api/v3/klines",
             lambda b, tf, n: {"symbol": f"{b}USDT", "interval": tf, "limit": n},
             {"5m": "5m", "15m": "15m", "1h": "60m", "4h": "4h", "1d": "1d"},
             lambda d: _rows(d, 0, 1, 2, 3, 4, 5, ms=True) if isinstance(d, list) and d else None),
    "Bybit": ("https://api.bybit.com/v5/market/kline",
              lambda b, tf, n: {"category": "spot", "symbol": f"{b}USDT", "interval": tf, "limit": n},
              {"5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"},
              lambda d: _rows(d["result"]["list"], 0, 1, 2, 3, 4, 5, ms=True, newest_first=True)
              if isinstance(d, dict) and d.get("retCode") == 0 and d["result"].get("list") else None),
    "OKX": ("https://www.okx.com/api/v5/market/candles",
            lambda b, tf, n: {"instId": f"{b}-USDT", "bar": tf, "limit": min(n, 300)},
            {"5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1Dutc"},
            lambda d: _rows(d["data"], 0, 1, 2, 3, 4, 5, ms=True, newest_first=True)
            if isinstance(d, dict) and d.get("code") == "0" and d.get("data") else None),
}
GT = "https://api.geckoterminal.com/api/v2"
GT_TF = {"5m": ("minute", 5), "15m": ("minute", 15), "1h": ("hour", 1), "4h": ("hour", 4), "1d": ("day", 1)}
TWELVE_TF = {"5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1day"}


def parse(raw):
    s = raw.strip().upper().replace("/", "").replace("-", "").replace("$", "")
    s = ALIASES.get(s, s)
    if len(s) == 6 and s[:3] in FIAT and s[3:] in FIAT:
        return {"market": "forex", "base": s, "display": f"{s[:3]}/{s[3:]}"}
    for q in ("USDT", "USDC", "USD"):
        if s.endswith(q) and len(s) > len(q):
            s = s[:-len(q)]
            break
    return {"market": "crypto", "base": s, "display": f"{s}/USDT"}


def _cex(ex, base, tf, n):
    url, params, tfs, parse_fn = EX[ex]
    try:
        rows = parse_fn(get(url, params(base, tfs[tf], n)))
    except (KeyError, IndexError, TypeError, ValueError):
        rows = None
    return rows[-n:] if rows else None


def _dex_find(base):
    d = get(f"{GT}/search/pools", {"query": base})
    best = None
    for p in (d or {}).get("data", []):
        a = p.get("attributes", {})
        if not a.get("name", "").upper().startswith(base + " /"):
            continue
        liq = float(a.get("reserve_in_usd") or 0)
        if liq >= 20000 and (not best or liq > best["liquidity"]):
            best = {"name": "DEX", "network": p["relationships"]["network"]["data"]["id"],
                    "pool": a["address"], "pair": a["name"], "liquidity": round(liq)}
    return best


def _dex(src, tf, n):
    unit, agg = GT_TF[tf]
    d = get(f"{GT}/networks/{src['network']}/pools/{src['pool']}/ohlcv/{unit}",
            {"aggregate": agg, "limit": n, "currency": "usd"})
    try:
        rows = d["data"]["attributes"]["ohlcv_list"]
    except (TypeError, KeyError):
        return None
    return _rows(rows, 0, 1, 2, 3, 4, 5, newest_first=True)[-n:] if rows else None


def _twelve(sym, tf, n):
    key = os.getenv("TWELVE_DATA_API_KEY")
    if not key:
        return None
    d = get("https://api.twelvedata.com/time_series", {"symbol": sym["display"], "interval": TWELVE_TF[tf],
                                                         "outputsize": n, "apikey": key, "timezone": "UTC"})
    if not d or "values" not in d:
        return None
    out = []
    for v in reversed(d["values"]):
        ts = v["datetime"] if " " in v["datetime"] else v["datetime"] + " 00:00:00"
        out.append({"t": int(time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))) - time.timezone,
                    "o": float(v["open"]), "h": float(v["high"]), "l": float(v["low"]), "c": float(v["close"]), "v": 0.0})
    return out


def find_source(sym):
    if sym["market"] == "forex":
        return {"name": "Twelve Data"} if os.getenv("TWELVE_DATA_API_KEY") else None
    for ex in EX:
        if _cex(ex, sym["base"], "1h", 50):
            return {"name": ex}
    dex = _dex_find(sym["base"])
    return dex if dex and _dex(dex, "1h", 50) else None


def candles(sym, src, tf, n=300):
    if src["name"] == "Twelve Data":
        return _twelve(sym, tf, n)
    if src["name"] == "DEX":
        return _dex(src, tf, n)
    return _cex(src["name"], sym["base"], tf, n)


# ---------------------------------------------------------------- indicators
def ema(v, n):
    k, out = 2 / (n + 1), []
    for i, x in enumerate(v):
        out.append(x if i == 0 else x * k + out[-1] * (1 - k))
    return out


def rsi_series(c, n=14):
    out = [50.0] * len(c)
    if len(c) <= n:
        return out
    g = sum(max(c[i] - c[i - 1], 0) for i in range(1, n + 1)) / n
    l = sum(max(c[i - 1] - c[i], 0) for i in range(1, n + 1)) / n
    out[n] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]
        g, l = (g * (n - 1) + max(d, 0)) / n, (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def atr(cs, n=14):
    trs = [max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"])) for p, c in zip(cs, cs[1:])]
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def macd(c):
    line = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]
    sig = ema(line, 9)
    return line[-1] - sig[-1], line[-2] - sig[-2]


def pivots(cs, w=3):
    hi, lo = [], []
    for i in range(w, len(cs) - w):
        win = cs[i - w:i + w + 1]
        if cs[i]["h"] == max(x["h"] for x in win): hi.append(i)
        if cs[i]["l"] == min(x["l"] for x in win): lo.append(i)
    return hi, lo


def r(x):
    return float(f"{x:.6g}") if abs(x) < 1 else round(x, 5 if abs(x) < 10 else 2)


def structure(cs):
    hi, lo = pivots(cs)
    res = {"structure": "unclear"}
    if len(hi) >= 2 and len(lo) >= 2:
        h1, h2, l1, l2 = cs[hi[-2]]["h"], cs[hi[-1]]["h"], cs[lo[-2]]["l"], cs[lo[-1]]["l"]
        res["structure"] = ("bullish (HH + HL)" if h2 > h1 and l2 > l1 else
                            "bearish (LH + LL)" if h2 < h1 and l2 < l1 else "ranging / mixed")
        if cs[-1]["c"] > h2: res["break_of_structure"] = f"bullish break above {r(h2)}"
        elif cs[-1]["c"] < l2: res["break_of_structure"] = f"bearish break below {r(l2)}"
        res["last_swing_high"], res["last_swing_low"] = r(h2), r(l2)
    return res


def divergence(cs):
    rs = rsi_series([c["c"] for c in cs])
    hi, lo = pivots(cs)
    if len(hi) >= 2 and cs[hi[-1]]["h"] > cs[hi[-2]]["h"] and rs[hi[-1]] < rs[hi[-2]] - 2 and len(cs) - hi[-1] < 25:
        return "bearish divergence (price HH, RSI LH)"
    if len(lo) >= 2 and cs[lo[-1]]["l"] < cs[lo[-2]]["l"] and rs[lo[-1]] > rs[lo[-2]] + 2 and len(cs) - lo[-1] < 25:
        return "bullish divergence (price LL, RSI HL)"
    return None


def pattern(cs):
    p, c = cs[-2], cs[-1]
    body, rng = abs(c["c"] - c["o"]), (c["h"] - c["l"]) or 1e-12
    up, dn = c["h"] - max(c["c"], c["o"]), min(c["c"], c["o"]) - c["l"]
    if c["c"] > c["o"] and p["c"] < p["o"] and c["c"] >= p["o"] and c["o"] <= p["c"]: return "bullish engulfing"
    if c["c"] < c["o"] and p["c"] > p["o"] and c["c"] <= p["o"] and c["o"] >= p["c"]: return "bearish engulfing"
    if dn > 2 * body and up < body: return "hammer / bullish pin bar"
    if up > 2 * body and dn < body: return "shooting star / bearish pin bar"
    if body < 0.1 * rng: return "doji"
    return None


def levels(cs, price):
    hi, lo = pivots(cs, 5)
    return (sorted({r(cs[i]["h"]) for i in hi if cs[i]["h"] > price})[:3],
            sorted({r(cs[i]["l"]) for i in lo if cs[i]["l"] < price}, reverse=True)[:3])


def analyze(cs, intraday=False):
    c = [x["c"] for x in cs]
    price = c[-1]
    e20, e50, e200 = ema(c, 20)[-1], ema(c, 50)[-1], ema(c, 200)[-1]
    trend = ("strong uptrend" if price > e50 > e200 and e20 > e50 else "uptrend (above EMA200)" if price > e200
             else "strong downtrend" if price < e50 < e200 and e20 < e50 else "downtrend (below EMA200)")
    h, h_prev = macd(c)
    w = c[-20:]; mid = sum(w) / 20; sd = (sum((x - mid) ** 2 for x in w) / 20) ** 0.5
    vol = [x["v"] for x in cs]; avg_v = sum(vol[-21:-1]) / 20
    res_lv, sup_lv = levels(cs, price)
    out = {"price": r(price), "trend": trend, "ema20": r(e20), "ema50": r(e50), "ema200": r(e200),
           "rsi14": round(rsi_series(c)[-1], 1), "macd_momentum": "rising" if h > h_prev else "falling",
           "atr14": r(atr(cs)), "resistance": res_lv, "support": sup_lv,
           "range_50": [r(min(x["l"] for x in cs[-50:])), r(max(x["h"] for x in cs[-50:]))],
           "bollinger_position": round((price - (mid - 2 * sd)) / (4 * sd), 2) if sd else 0.5,
           "volume_vs_avg": round(vol[-1] / avg_v, 2) if avg_v else None,
           **structure(cs), "rsi_divergence": divergence(cs), "last_candle": pattern(cs),
           "last_5_ohlc": [[r(x["o"]), r(x["h"]), r(x["l"]), r(x["c"])] for x in cs[-5:]]}
    if intraday:
        day = cs[-1]["t"] // 86400
        today = [x for x in cs if x["t"] // 86400 == day]
        vs = sum(x["v"] for x in today)
        if vs:
            out["vwap_today"] = r(sum((x["h"] + x["l"] + x["c"]) / 3 * x["v"] for x in today) / vs)
    return out


def funding(base):
    d = get("https://api.bybit.com/v5/market/tickers", {"category": "linear", "symbol": f"{base}USDT"})
    try:
        x = d["result"]["list"][0]
        f = float(x["fundingRate"]) * 100
        return {"funding_rate_pct": round(f, 4), "open_interest_usd": round(float(x.get("openInterestValue") or 0)),
                "meaning": ("longs crowded (squeeze-down risk)" if f > 0.05 else
                            "shorts crowded (squeeze-up risk)" if f < -0.03 else "neutral")}
    except (TypeError, KeyError, IndexError, ValueError):
        return None


# ---------------------------------------------------------------- scoring (same as the Midas bot screener)
def bias(cs):
    c = [x["c"] for x in cs]
    e50, e200, st = ema(c, 50)[-1], ema(c, 200)[-1], structure(cs)["structure"]
    if c[-1] > e50 > e200 and not st.startswith("bearish"): return "LONG"
    if c[-1] < e50 < e200 and not st.startswith("bullish"): return "SHORT"
    return None


def score(h, l, btc=None):
    ch, cl = [x["c"] for x in h], [x["c"] for x in l]
    e50h, e200h, e20l = ema(ch, 50)[-1], ema(ch, 200)[-1], ema(cl, 20)[-1]
    a, rs = atr(l) or 1e-12, rsi_series(cl)[-1]
    sth, stl = structure(h)["structure"], structure(l)["structure"]
    m, mp = macd(cl)
    div = divergence(l)
    vol = [x["v"] for x in l]; avg_v = sum(vol[-21:-1]) / 20
    best = None
    for d in ("LONG", "SHORT"):
        up, s, why = d == "LONG", 0.0, []
        htf = 2 if ((ch[-1] > e50h > e200h) if up else (ch[-1] < e50h < e200h)) else \
              1 if ((ch[-1] > e200h) if up else (ch[-1] < e200h)) else 0
        s += htf
        if htf == 2: why.append("higher-timeframe trend aligned")
        if sth.startswith("bullish" if up else "bearish"): s += 1; why.append("HTF structure agrees")
        if stl.startswith("bullish" if up else "bearish"): s += 1.5; why.append("LTF structure agrees")
        elif stl.startswith("bearish" if up else "bullish"): s -= 1.5
        dist = (cl[-1] - e20l) / a * (1 if up else -1)
        if -1.0 <= dist <= 0.8: s += 2; why.append("pullback to EMA20 (good location)")
        elif dist > 2.5: s -= 2; why.append("stretched (chasing)")
        if (40 <= rs <= 65) if up else (35 <= rs <= 60): s += 1
        elif (rs > 75) if up else (rs < 25): s -= 1.5; why.append(f"RSI {rs:.0f} exhausted")
        if (m > mp) == up: s += 1; why.append("momentum turning " + ("up" if up else "down"))
        if div and (("bearish" in div) if up else ("bullish" in div)): s -= 2; why.append(div)
        if avg_v and vol[-1] >= 0.8 * avg_v: s += 0.5
        if btc == d: s += 0.5
        elif btc: s -= 1.5; why.append(f"BTC trend against a {d.lower()}")
        if htf == 0: s = min(s, 3.0)
        sc = round(max(0.0, s) / 9.5 * 10, 1)
        if not best or sc > best["score"]:
            best = {"direction": d, "score": sc, "reasons": why}
    return best


# ---------------------------------------------------------------- commands
def cmd_read(symbol, day):
    sym = parse(symbol)
    src = find_source(sym)
    if not src:
        return {"error": f"No chart data for {sym['display']} from this environment "
                         f"({'forex needs TWELVE_DATA_API_KEY' if sym['market'] == 'forex' else 'exchanges and DEX pools did not answer'}). "
                         "Use web search for the price and levels, or ask the user for a chart screenshot."}
    tfs = ("4h", "1h", "15m", "5m") if day else ("1d", "4h", "1h")
    out = {"symbol": sym["display"], "market": sym["market"], "mode": "day" if day else "swing",
           "source": src["name"] if src["name"] != "DEX" else f"DEX {src['pair']} on {src['network']} (liquidity ${src['liquidity']:,})",
           "fetched_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "timeframes": {}}
    with cf.ThreadPoolExecutor(4) as ex:
        data = dict(zip(tfs, ex.map(lambda tf: candles(sym, src, tf), tfs)))
    for tf in tfs:
        if data[tf] and len(data[tf]) >= 60:
            out["timeframes"][tf] = analyze(data[tf], intraday=tf in ("5m", "15m", "1h"))
    if not out["timeframes"]:
        return {"error": "Data source answered but returned too little history (coin may be too new)."}
    out["price"] = out["timeframes"][next(reversed(out["timeframes"]))]["price"]
    if sym["market"] == "crypto":
        if sym["base"] != "BTC":
            bs = {"name": "Binance"}
            b = {tf: candles(parse("BTC"), bs, tf) for tf in tfs[:2]}
            out["btc_context"] = {tf: {k: analyze(v)[k] for k in ("trend", "structure", "rsi14")}
                                  for tf, v in b.items() if v}
        f = funding(sym["base"])
        if f:
            out["derivatives"] = f
    return out


SKIP = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "EUR", "EURI", "USDE", "USD1", "PYUSD", "XUSD",
        "BFUSD", "RLUSD", "USDS", "WBTC", "WBETH", "WETH", "STETH", "BETH", "PAXG", "XAUT"}


def cmd_hunt(day, top, min_vol):
    d = get("https://data-api.binance.vision/api/v3/ticker/24hr", timeout=20)
    if not isinstance(d, list):
        return {"error": "Couldn't load the Binance market list from this environment. "
                         "Use web search for today's strongest/weakest coins and run `read` on a few."}
    uni = []
    for t in d:
        s = t.get("symbol", "")
        try:
            vol, chg = float(t["quoteVolume"]), float(t["priceChangePercent"])
        except (KeyError, ValueError):
            continue
        if s.endswith("USDT") and s[:-4] not in SKIP and vol >= min_vol and abs(chg) <= 25:
            uni.append((s[:-4], vol, chg))
    uni = sorted(uni, key=lambda x: -x[1])[:150]
    tfs = ("1h", "15m") if day else ("4h", "1h")
    bs = {"name": "Binance"}
    btc_h = candles(parse("BTC"), bs, tfs[0])
    btc = bias(btc_h) if btc_h else None

    def one(item):
        base, vol, chg = item
        h, l = candles(parse(base), bs, tfs[0]), candles(parse(base), bs, tfs[1])
        if not h or not l or len(h) < 210 or len(l) < 60:
            return None
        return {"coin": base, "volume_24h_usd": round(vol), "change_24h_pct": chg,
                **score(h, l, None if base == "BTC" else btc)}

    with cf.ThreadPoolExecutor(8) as ex:
        res = [x for x in ex.map(one, uni) if x]
    res.sort(key=lambda x: -x["score"])
    return {"screened": len(res), "mode": "day" if day else "swing", "btc_bias": btc,
            "fetched_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "candidates": res[:top]}


def grade(conf):
    return "A" if conf >= 8 else "B" if conf >= 6 else "C"


def risk_factor(conf):
    return 1.0 if conf >= 8 else 0.85 if conf == 7 else 0.7 if conf == 6 else 0.5 if conf == 5 else 0.35


def cmd_check(a):
    lo, hi = sorted(a.entry)
    entry, sl, t1, t2 = (lo + hi) / 2, a.sl, a.tp1, a.tp2
    errs = []
    if a.dir == "LONG" and not (sl < lo and hi < t1 <= t2):
        errs.append("LONG needs: SL < entry < TP1 <= TP2")
    if a.dir == "SHORT" and not (sl > hi and lo > t1 >= t2):
        errs.append("SHORT needs: SL > entry > TP1 >= TP2")
    risk = abs(entry - sl)
    if not risk:
        return {"ok": False, "errors": ["stop loss equals entry"]}
    rr1, rr2 = abs(t1 - entry) / risk, abs(t2 - entry) / risk
    if rr1 < MIN_RR:
        errs.append(f"R:R to TP1 is {rr1:.2f}, needs >= {MIN_RR}")
    if a.atr and risk < (1.2 if a.day else 1.0) * a.atr:
        errs.append(f"stop too tight: {risk:.6g} from entry, needs >= {(1.2 if a.day else 1.0) * a.atr:.6g} (ATR buffer)")
    if a.price and abs(entry - a.price) / a.price > (0.015 if a.day else 0.08):
        errs.append(f"entry {entry:.6g} too far from price {a.price:.6g}")
    out = {"ok": not errs, "errors": errs, "entry_mid": r(entry), "rr1": round(rr1, 2), "rr2": round(rr2, 2),
           "stop_distance_pct": round(risk / entry * 100, 2)}
    if a.conf:
        out.update(grade=grade(a.conf), risk_factor=risk_factor(a.conf))
    if a.balance:
        f = risk_factor(a.conf) if a.conf else 1.0
        risk_usd = a.balance * a.risk / 100 * f
        units = risk_usd / risk
        out["position"] = {"risk_usd": round(risk_usd, 2), "units": float(f"{units:.6g}"),
                           "value_usd": round(units * entry, 2),
                           "leverage_needed": round(units * entry / a.balance, 2),
                           "loss_at_sl_usd": round(risk_usd, 2),
                           "profit_tp1_half_usd": round(risk_usd * rr1 / 2, 2),
                           "profit_full_tp2_usd": round(risk_usd * (rr1 + rr2) / 2, 2)}
    return out


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    pr = sp.add_parser("read"); pr.add_argument("symbol"); pr.add_argument("--day", action="store_true")
    ph = sp.add_parser("hunt"); ph.add_argument("--day", action="store_true")
    ph.add_argument("--top", type=int, default=8); ph.add_argument("--min-vol", type=float, default=5e6)
    pc = sp.add_parser("check")
    pc.add_argument("--dir", required=True, type=str.upper, choices=["LONG", "SHORT"])
    pc.add_argument("--entry", required=True, type=float, nargs="+")
    for k in ("sl", "tp1", "tp2"):
        pc.add_argument(f"--{k}", required=True, type=float)
    for k in ("price", "atr", "balance"):
        pc.add_argument(f"--{k}", type=float)
    pc.add_argument("--risk", type=float, default=1.0); pc.add_argument("--conf", type=int)
    pc.add_argument("--day", action="store_true")
    a = p.parse_args()
    if a.cmd == "check" and len(a.entry) == 1:
        a.entry = a.entry * 2
    res = cmd_read(a.symbol, a.day) if a.cmd == "read" else cmd_hunt(a.day, a.top, a.min_vol) if a.cmd == "hunt" else cmd_check(a)
    json.dump(res, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
