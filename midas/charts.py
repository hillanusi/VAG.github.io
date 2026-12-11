"""Chart engine: candles for ANY crypto coin and for forex/metals, plus indicators computed locally.

Crypto data sources, tried in order until one has the coin:
  Binance -> KuCoin -> Gate -> MEXC -> Bybit -> OKX -> DEX pools (GeckoTerminal, on-chain tokens)
Names like 'dogecoin' or 'shiba' are turned into tickers through CoinGecko search.
Forex/metals: Twelve Data."""
import asyncio
import calendar
import os
import time
from datetime import datetime

import httpx

TWELVE = "https://api.twelvedata.com/time_series"
TWELVE_KEY = os.getenv("TWELVE_DATA_API_KEY", "")
MIN_DEX_LIQUIDITY = float(os.getenv("MIN_DEX_LIQUIDITY", "20000"))  # USD, skip junk pools

FIAT = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "XAU", "XAG",
        "ZAR", "NGN", "XOF", "CNY", "HKD", "SGD", "SEK", "NOK", "MXN", "TRY"}
ALIASES = {"GOLD": "XAU/USD", "SILVER": "XAG/USD"}

# Our timeframe names. Each exchange spells them differently (see EX below).
TF = {"5m": ("5m", "5min"), "15m": ("15m", "15min"), "1h": ("1h", "1h"), "4h": ("4h", "4h"), "1d": ("1d", "1day")}


class ChartError(Exception):
    pass


def parse_symbol(raw: str) -> dict:
    """'btc' -> crypto BTC; 'eurusd' / 'EUR/USD' -> forex; 'gold' -> XAU/USD."""
    s = raw.strip().upper().replace("-", "/").replace(" ", "").replace("$", "")
    if s in ALIASES:
        s = ALIASES[s]
    flat = s.replace("/", "")
    if len(flat) == 6 and flat[:3] in FIAT and flat[3:] in FIAT:
        return {"market": "forex", "symbol": f"{flat[:3]}/{flat[3:]}", "display": f"{flat[:3]}/{flat[3:]}"}
    base = flat
    for q in ("USDT", "USDC", "USD"):
        if base.endswith(q) and len(base) > len(q):
            base = base[: -len(q)]
            break
    return {"market": "crypto", "base": base, "symbol": f"{base}USDT", "display": f"{base}/USDT"}


# ---------------- crypto exchanges ----------------
def _f(x): return float(x)


def _rows(rows, t, o, h, l, c, v, ms=False, newest_first=False):
    out = [{"t": int(_f(r[t])) // (1000 if ms else 1), "o": _f(r[o]), "h": _f(r[h]),
            "l": _f(r[l]), "c": _f(r[c]), "v": _f(r[v])} for r in rows]
    return out[::-1] if newest_first else out


EX = {
    "Binance": {
        "url": "https://data-api.binance.vision/api/v3/klines",
        "params": lambda b, tf, n: {"symbol": f"{b}USDT", "interval": tf, "limit": min(n, 1000)},
        "tf": {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        "parse": lambda d: _rows(d, 0, 1, 2, 3, 4, 5, ms=True) if isinstance(d, list) else None,
    },
    "KuCoin": {
        "url": "https://api.kucoin.com/api/v1/market/candles",
        "params": lambda b, tf, n: {"symbol": f"{b}-USDT", "type": tf},
        "tf": {"5m": "5min", "15m": "15min", "1h": "1hour", "4h": "4hour", "1d": "1day"},
        # KuCoin order: time, open, CLOSE, high, low, volume
        "parse": lambda d: _rows(d["data"], 0, 1, 3, 4, 2, 5, newest_first=True)
                 if isinstance(d, dict) and d.get("code") == "200000" and d.get("data") else None,
    },
    "Gate": {
        "url": "https://api.gateio.ws/api/v4/spot/candlesticks",
        "params": lambda b, tf, n: {"currency_pair": f"{b}_USDT", "interval": tf, "limit": min(n, 1000)},
        "tf": {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        # Gate order: time, quote_volume, close, high, low, open, base_volume
        "parse": lambda d: _rows(d, 0, 5, 3, 4, 2, 6) if isinstance(d, list) and d else None,
    },
    "MEXC": {
        "url": "https://api.mexc.com/api/v3/klines",
        "params": lambda b, tf, n: {"symbol": f"{b}USDT", "interval": tf, "limit": min(n, 1000)},
        "tf": {"5m": "5m", "15m": "15m", "1h": "60m", "4h": "4h", "1d": "1d"},
        "parse": lambda d: _rows(d, 0, 1, 2, 3, 4, 5, ms=True) if isinstance(d, list) and d else None,
    },
    "Bybit": {
        "url": "https://api.bybit.com/v5/market/kline",
        "params": lambda b, tf, n: {"category": "spot", "symbol": f"{b}USDT", "interval": tf, "limit": min(n, 1000)},
        "tf": {"5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"},
        "parse": lambda d: _rows(d["result"]["list"], 0, 1, 2, 3, 4, 5, ms=True, newest_first=True)
                 if isinstance(d, dict) and d.get("retCode") == 0 and d.get("result", {}).get("list") else None,
    },
    "OKX": {
        "url": "https://www.okx.com/api/v5/market/candles",
        "params": lambda b, tf, n: {"instId": f"{b}-USDT", "bar": tf, "limit": min(n, 300)},
        "tf": {"5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1Dutc"},
        "parse": lambda d: _rows(d["data"], 0, 1, 2, 3, 4, 5, ms=True, newest_first=True)
                 if isinstance(d, dict) and d.get("code") == "0" and d.get("data") else None,
    },
}

GT = "https://api.geckoterminal.com/api/v2"
GT_HEADERS = {"accept": "application/json;version=20230302"}
GT_TF = {"5m": ("minute", 5), "15m": ("minute", 15), "1h": ("hour", 1), "4h": ("hour", 4), "1d": ("day", 1)}

_source: dict[str, dict] = {}     # base -> {"name": "KuCoin"} or {"name": "DEX", "network", "pool", "pair", "liquidity"}
_ticker: dict[str, str] = {}      # 'DOGECOIN' -> 'DOGE'
_cache: dict[str, tuple[float, list]] = {}


async def _get_json(c: httpx.AsyncClient, url: str, params=None, headers=None):
    try:
        r = await c.get(url, params=params, headers=headers)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def _cex(c, ex: str, base: str, tf: str, n: int):
    e = EX[ex]
    d = await _get_json(c, e["url"], e["params"](base, e["tf"][tf], n))
    try:
        rows = e["parse"](d) if d is not None else None
    except (KeyError, IndexError, TypeError, ValueError):
        rows = None
    return rows[-n:] if rows else None


async def _dex_find(c, base: str):
    d = await _get_json(c, f"{GT}/search/pools", {"query": base}, GT_HEADERS)
    best = None
    for p in (d or {}).get("data", []):
        a = p.get("attributes", {})
        name = a.get("name", "")
        if not name.upper().startswith(base + " /"):
            continue
        liq = float(a.get("reserve_in_usd") or 0)
        if liq >= MIN_DEX_LIQUIDITY and (not best or liq > best["liquidity"]):
            best = {"name": "DEX", "network": p["relationships"]["network"]["data"]["id"],
                    "pool": a["address"], "pair": name, "liquidity": liq}
    return best


async def _dex(c, src: dict, tf: str, n: int):
    unit, agg = GT_TF[tf]
    d = await _get_json(c, f"{GT}/networks/{src['network']}/pools/{src['pool']}/ohlcv/{unit}",
                        {"aggregate": agg, "limit": min(n, 1000), "currency": "usd"}, GT_HEADERS)
    try:
        rows = d["data"]["attributes"]["ohlcv_list"]
    except (TypeError, KeyError):
        return None
    return _rows(rows, 0, 1, 2, 3, 4, 5, newest_first=True)[-n:] if rows else None


async def _name_to_ticker(c, raw: str) -> str | None:
    """'DOGECOIN' -> 'DOGE', 'SHIBA' -> 'SHIB' via CoinGecko search."""
    d = await _get_json(c, "https://api.coingecko.com/api/v3/search", {"query": raw.lower()})
    coins = (d or {}).get("coins", [])
    return coins[0]["symbol"].upper() if coins else None


async def resolve(sym: dict) -> dict:
    """Find where this coin trades. Fills sym['source'] and fixes base/display. Raises ChartError."""
    if sym["market"] != "crypto" or sym.get("source"):
        return sym
    base = _ticker.get(sym["base"], sym["base"])
    async with httpx.AsyncClient(timeout=15) as c:
        for attempt in range(2):
            if base in _source:
                break
            for ex in EX:
                if await _cex(c, ex, base, "1h", 50):
                    _source[base] = {"name": ex}
                    break
            else:
                dex = await _dex_find(c, base)
                if dex and await _dex(c, dex, "1h", 50):
                    _source[base] = dex
            if base in _source or attempt == 1:
                break
            tick = await _name_to_ticker(c, sym["base"])   # maybe they typed a name
            if not tick or tick == base:
                break
            _ticker[sym["base"]] = base = tick
    if base not in _source:
        raise ChartError(f"I couldn't find chart data for {sym['base']} on Binance, KuCoin, Gate, MEXC, "
                         f"Bybit, OKX or DEX pools. Check the ticker (e.g. /signal pepe, /signal wif).")
    src = _source[base]
    sym.update(base=base, symbol=f"{base}USDT", source=src,
               display=f"{base}/USD" if src["name"] == "DEX" else f"{base}/USDT")
    return sym


def source_label(sym: dict) -> str:
    src = sym.get("source") or {}
    if src.get("name") == "DEX":
        return f"DEX pool {src['pair']} on {src['network']} (liquidity ${src['liquidity']:,.0f})"
    return src.get("name", "Twelve Data" if sym["market"] == "forex" else "unknown")


CACHE_TTL = {"5m": 60, "15m": 120, "1h": 300, "4h": 900, "1d": 1800}   # seconds a chart stays fresh enough
TWELVE_RPM = int(os.getenv("TWELVE_DATA_RPM", "8"))                     # free plan: 8 requests a minute
_twelve = {"lock": None, "last": 0.0}


async def _twelve_wait():
    """Space out forex requests so the free Twelve Data plan never rejects them."""
    if _twelve["lock"] is None:
        _twelve["lock"] = asyncio.Lock()
    async with _twelve["lock"]:
        wait = 60 / TWELVE_RPM - (time.time() - _twelve["last"])
        if wait > 0:
            await asyncio.sleep(wait)
        _twelve["last"] = time.time()


async def candles(sym: dict, tf: str, limit: int = 300) -> list[dict]:
    """Oldest -> newest list of {t, o, h, l, c, v}."""
    if sym["market"] == "crypto":
        await resolve(sym)
    key = f"{sym['display']}|{tf}|{limit}"
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL.get(tf, 60):
        return hit[1]
    async with httpx.AsyncClient(timeout=20) as c:
        if sym["market"] == "crypto":
            src = sym["source"]
            out = await (_dex(c, src, tf, limit) if src["name"] == "DEX" else _cex(c, src["name"], sym["base"], tf, limit))
            if not out:
                raise ChartError(f"{source_label(sym)} returned no {tf} data for {sym['display']}.")
        else:
            if not TWELVE_KEY:
                raise ChartError("Forex needs TWELVE_DATA_API_KEY (free at twelvedata.com).")
            await _twelve_wait()
            r = await c.get(TWELVE, params={"symbol": sym["symbol"], "interval": TF[tf][1],
                                            "outputsize": limit, "apikey": TWELVE_KEY, "format": "JSON",
                                            "timezone": "UTC"})
            d = r.json()
            if d.get("status") == "error" or "values" not in d:
                raise ChartError(f"Forex data error for {sym['display']}: {d.get('message', 'unknown')}")
            out = []
            for v in reversed(d["values"]):
                ts = v["datetime"] if " " in v["datetime"] else v["datetime"] + " 00:00:00"
                out.append({"t": calendar.timegm(datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").timetuple()),
                            "o": float(v["open"]), "h": float(v["high"]), "l": float(v["low"]),
                            "c": float(v["close"]), "v": 0.0})
    if len(out) < 30:
        raise ChartError(f"Not enough history for {sym['display']} on {tf} (coin may be too new).")
    _cache[key] = (time.time(), out)
    if len(_cache) > 600:                       # drop stale entries (market scans touch hundreds of charts)
        for k in [k for k, v in _cache.items() if time.time() - v[0] > 60]:
            _cache.pop(k, None)
    return out


# ---------------- indicators ----------------
def ema(vals: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    for i, v in enumerate(vals):
        out.append(v if i == 0 else v * k + out[-1] * (1 - k))
    return out


def rsi(closes: list[float], n: int = 14) -> float:
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0); losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def atr(cs: list[dict], n: int = 14) -> float:
    trs = [max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"])) for p, c in zip(cs, cs[1:])]
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def macd(closes: list[float]) -> dict:
    line = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    sig = ema(line, 9)
    return {"macd": line[-1], "signal": sig[-1], "hist": line[-1] - sig[-1],
            "hist_prev": line[-2] - sig[-2]}


def swings(cs: list[dict], w: int = 5) -> tuple[list[float], list[float]]:
    """Pivot highs/lows: a bar higher/lower than the w bars on each side."""
    highs, lows = [], []
    for i in range(w, len(cs) - w):
        win = cs[i - w: i + w + 1]
        if cs[i]["h"] == max(x["h"] for x in win): highs.append(cs[i]["h"])
        if cs[i]["l"] == min(x["l"] for x in win): lows.append(cs[i]["l"])
    return highs, lows


def _r(x: float) -> float:
    return float(f"{x:.6g}") if abs(x) < 1 else round(x, 5 if abs(x) < 10 else 2)



# ---------------- advanced reads (what a pro looks at) ----------------
def rsi_series(closes: list[float], n: int = 14) -> list[float]:
    out = [50.0] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]; gains += max(d, 0); losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _pivots(cs, w=3):
    """Indexes of swing highs and swing lows."""
    hi, lo = [], []
    for i in range(w, len(cs) - w):
        win = cs[i - w: i + w + 1]
        if cs[i]["h"] == max(x["h"] for x in win): hi.append(i)
        if cs[i]["l"] == min(x["l"] for x in win): lo.append(i)
    return hi, lo


def structure(cs) -> dict:
    """Market structure from the last two swing highs and lows: HH/HL = bullish, LH/LL = bearish,
    plus break of structure (close beyond the last swing)."""
    hi, lo = _pivots(cs)
    res = {"structure": "unclear"}
    if len(hi) >= 2 and len(lo) >= 2:
        h1, h2 = cs[hi[-2]]["h"], cs[hi[-1]]["h"]
        l1, l2 = cs[lo[-2]]["l"], cs[lo[-1]]["l"]
        if h2 > h1 and l2 > l1: res["structure"] = "bullish (higher highs + higher lows)"
        elif h2 < h1 and l2 < l1: res["structure"] = "bearish (lower highs + lower lows)"
        else: res["structure"] = "ranging / mixed"
        last = cs[-1]["c"]
        if last > h2: res["break_of_structure"] = f"bullish break above last swing high {_r(h2)}"
        elif last < l2: res["break_of_structure"] = f"bearish break below last swing low {_r(l2)}"
        res["last_swing_high"], res["last_swing_low"] = _r(h2), _r(l2)
    return res


def divergence(cs) -> str | None:
    """Regular RSI divergence on the last two swings (a classic reversal warning)."""
    closes = [c["c"] for c in cs]
    r = rsi_series(closes)
    hi, lo = _pivots(cs)
    if len(hi) >= 2:
        a, b = hi[-2], hi[-1]
        if cs[b]["h"] > cs[a]["h"] and r[b] < r[a] - 2 and len(cs) - b < 25:
            return "bearish divergence (price higher high, RSI lower high)"
    if len(lo) >= 2:
        a, b = lo[-2], lo[-1]
        if cs[b]["l"] < cs[a]["l"] and r[b] > r[a] + 2 and len(cs) - b < 25:
            return "bullish divergence (price lower low, RSI higher low)"
    return None


def candle_pattern(cs) -> str | None:
    p, c = cs[-2], cs[-1]
    body = abs(c["c"] - c["o"]); rng = (c["h"] - c["l"]) or 1e-12
    upper = c["h"] - max(c["c"], c["o"]); lower = min(c["c"], c["o"]) - c["l"]
    if c["c"] > c["o"] and p["c"] < p["o"] and c["c"] >= p["o"] and c["o"] <= p["c"]:
        return "bullish engulfing"
    if c["c"] < c["o"] and p["c"] > p["o"] and c["c"] <= p["o"] and c["o"] >= p["c"]:
        return "bearish engulfing"
    if lower > 2 * body and upper < body: return "hammer / bullish pin bar (rejection of lows)"
    if upper > 2 * body and lower < body: return "shooting star / bearish pin bar (rejection of highs)"
    if body < 0.1 * rng: return "doji (indecision)"
    return None


def bollinger(closes, n=20, k=2.0) -> dict:
    w = closes[-n:]; mid = sum(w) / n
    sd = (sum((x - mid) ** 2 for x in w) / n) ** 0.5
    up, lo = mid + k * sd, mid - k * sd
    width = (up - lo) / mid * 100 if mid else 0
    widths = []
    for i in range(n, len(closes) + 1):
        ww = closes[i - n:i]; m = sum(ww) / n; s = (sum((x - m) ** 2 for x in ww) / n) ** 0.5
        widths.append(4 * s / m * 100 if m else 0)
    squeeze = bool(widths) and width <= sorted(widths)[max(0, len(widths) // 5)]
    pos = (closes[-1] - lo) / (up - lo) if up != lo else 0.5
    return {"bb_upper": _r(up), "bb_lower": _r(lo), "bb_position": round(pos, 2),
            "bb_squeeze": squeeze}


def vwap_today(cs) -> float | None:
    """Session VWAP from today's UTC candles (key intraday level)."""
    day = cs[-1]["t"] // 86400
    today = [c for c in cs if c["t"] // 86400 == day]
    vol = sum(c["v"] for c in today)
    if not today or not vol:
        return None
    return _r(sum((c["h"] + c["l"] + c["c"]) / 3 * c["v"] for c in today) / vol)


def volatility(cs) -> str:
    trs = [max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"])) for p, c in zip(cs, cs[1:])]
    if len(trs) < 60: return "n/a"
    now, avg = sum(trs[-14:]) / 14, sum(trs[-100:]) / len(trs[-100:])
    ratio = now / avg if avg else 1
    return "high (be careful, wider stops)" if ratio > 1.4 else "low (quiet, breakouts can follow)" if ratio < 0.7 else "normal"


def analyze(cs: list[dict], intraday: bool = False) -> dict:
    closes = [c["c"] for c in cs]
    price = closes[-1]
    e20, e50, e200 = ema(closes, 20)[-1], ema(closes, 50)[-1], ema(closes, 200)[-1]
    highs, lows = swings(cs)
    resist = sorted({_r(h) for h in highs if h > price})[:3]
    support = sorted({_r(l) for l in lows if l < price}, reverse=True)[:3]
    if price > e50 > e200 and e20 > e50: trend = "strong uptrend"
    elif price > e200: trend = "uptrend / above 200 EMA"
    elif price < e50 < e200 and e20 < e50: trend = "strong downtrend"
    else: trend = "downtrend / below 200 EMA"
    m = macd(closes)
    vol = [c["v"] for c in cs]
    vol_ratio = (vol[-1] / (sum(vol[-21:-1]) / 20)) if sum(vol[-21:-1]) else None
    return {
        "price": _r(price), "trend": trend,
        "ema20": _r(e20), "ema50": _r(e50), "ema200": _r(e200),
        "rsi14": round(rsi(closes), 1),
        "macd_hist": _r(m["hist"]),
        "macd_momentum": "rising" if m["hist"] > m["hist_prev"] else "falling",
        "atr14": _r(atr(cs)),
        "nearest_resistance": resist, "nearest_support": support,
        "range_high_50": _r(max(c["h"] for c in cs[-50:])),
        "range_low_50": _r(min(c["l"] for c in cs[-50:])),
        "volume_vs_avg": round(vol_ratio, 2) if vol_ratio else None,
        **structure(cs),
        "rsi_divergence": divergence(cs),
        "last_candle_pattern": candle_pattern(cs),
        **bollinger(closes),
        "volatility": volatility(cs),
        **({"vwap_today": vwap_today(cs), "price_vs_vwap": ("above" if vwap_today(cs) and price > vwap_today(cs) else "below")}
           if intraday else {}),
        "last_10_candles_ohlc": [[_r(c["o"]), _r(c["h"]), _r(c["l"]), _r(c["c"])] for c in cs[-10:]],
    }


async def multi_timeframe(raw: str, tfs=("1d", "4h", "1h")) -> dict:
    sym = await resolve(parse_symbol(raw))
    out = {"symbol": sym["display"], "market": sym["market"], "data_source": source_label(sym), "timeframes": {}}
    for tf in tfs:
        out["timeframes"][tf] = analyze(await candles(sym, tf), intraday=tf in ("5m", "15m", "1h"))
    out["price"] = out["timeframes"][tfs[-1]]["price"]
    # Altcoins follow Bitcoin: add BTC's trend so the read is never blind to the leader
    if sym["market"] == "crypto" and sym.get("base") not in ("BTC",):
        try:
            btc = await resolve(parse_symbol("btc"))
            out["btc_context"] = {tf: {k: analyze(await candles(btc, tf))[k] for k in ("trend", "structure", "rsi14")}
                                  for tf in tfs[:2]}
        except ChartError:
            pass
    return out
