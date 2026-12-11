"""Market screener: finds trade candidates across the WHOLE market, not just a watchlist.

Step 1  Universe: every Binance USDT pair with real liquidity (24h volume), without stablecoins or wrapped
        coins, and without coins that already pumped or dumped too hard today (chasing = bad entries).
Step 2  A quick local score for every coin from two timeframes (no AI cost): higher-timeframe trend,
        structure, pullback location, RSI, momentum, divergence, volume and the BTC regime. Longs AND shorts.
Step 3  Only the best few go to the full AI research (signals.pick_best -> signals.generate), which still has
        to pass every validation and risk rule. So scanning 120 coins costs about the same as scanning 5.
"""
import asyncio
import os

import httpx

import charts
import market

MIN_VOL = float(os.getenv("SCAN_MIN_VOLUME_USD", "10000000"))   # $10M/day: enough liquidity for clean fills
MAX_COINS = int(os.getenv("SCAN_MAX_COINS", "120"))              # most liquid N coins are screened
MAX_24H_MOVE = float(os.getenv("SCAN_MAX_24H_MOVE", "25"))       # skip coins already +/-25% today
MIN_SCORE = float(os.getenv("SCAN_MIN_SCORE", "5.5"))            # out of 10

SKIP = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "EUR", "AEUR", "EURI", "USDE", "USD1", "PYUSD",
        "XUSD", "BFUSD", "RLUSD", "USDS", "WBTC", "WBETH", "WETH", "STETH", "BETH", "PAXG", "XAUT"}


class ScreenError(Exception):
    pass


async def universe(min_vol: float = MIN_VOL, limit: int = MAX_COINS) -> list[dict]:
    """Liquid Binance USDT pairs, most traded first: [{base, vol, chg}]."""
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get("https://data-api.binance.vision/api/v3/ticker/24hr")
        data = r.json() if r.status_code == 200 else None
    except Exception:
        data = None
    if not isinstance(data, list):                         # Binance unreachable: fall back to CoinGecko top 60
        try:
            return [{"base": s, "vol": None, "chg": None} for s in await market.top_coins(60)]
        except Exception as e:
            raise ScreenError(f"Couldn't load the market list: {e}")
    out = []
    for t in data:
        s = t.get("symbol", "")
        if not s.endswith("USDT"):
            continue
        base = s[:-4]
        try:
            vol, chg = float(t["quoteVolume"]), float(t["priceChangePercent"])
        except (KeyError, ValueError, TypeError):
            continue
        if base in SKIP or vol < min_vol or abs(chg) > MAX_24H_MOVE:
            continue
        out.append({"base": base, "vol": vol, "chg": chg})
    out.sort(key=lambda x: -x["vol"])
    return out[:limit]


def _bias(cs: list[dict]) -> str | None:
    closes = [c["c"] for c in cs]
    e50, e200 = charts.ema(closes, 50)[-1], charts.ema(closes, 200)[-1]
    st = charts.structure(cs)["structure"]
    if closes[-1] > e50 > e200 and not st.startswith("bearish"):
        return "LONG"
    if closes[-1] < e50 < e200 and not st.startswith("bullish"):
        return "SHORT"
    return None


def score(h: list[dict], l: list[dict], btc_bias: str | None = None) -> dict:
    """h = higher timeframe candles (bias), l = lower timeframe (setup). Returns {direction, score, reasons}."""
    ch, cl = [c["c"] for c in h], [c["c"] for c in l]
    price = cl[-1]
    e50h, e200h = charts.ema(ch, 50)[-1], charts.ema(ch, 200)[-1]
    e20l = charts.ema(cl, 20)[-1]
    atr_l = charts.atr(l) or 1e-12
    rsi_l = charts.rsi(cl)
    st_h, st_l = charts.structure(h)["structure"], charts.structure(l)["structure"]
    m = charts.macd(cl)
    div = charts.divergence(l)
    vol = [c["v"] for c in l]
    avg_v = sum(vol[-21:-1]) / 20
    best = None
    for d in ("LONG", "SHORT"):
        up = d == "LONG"
        s, why = 0.0, []
        # 1. higher-timeframe trend (0-3). Without it, no trade (see the cap below).
        htf = 0
        if (ch[-1] > e50h > e200h) if up else (ch[-1] < e50h < e200h):
            htf = 2; why.append("higher-timeframe trend aligned (price, EMA50, EMA200)")
        elif (ch[-1] > e200h) if up else (ch[-1] < e200h):
            htf = 1
        s += htf
        if st_h.startswith("bullish" if up else "bearish"):
            s += 1; why.append("higher-timeframe structure " + ("HH/HL" if up else "LH/LL"))
        # 2. lower-timeframe structure agrees (-1.5 to +1.5)
        if st_l.startswith("bullish" if up else "bearish"):
            s += 1.5; why.append("lower-timeframe structure agrees")
        elif st_l.startswith("bearish" if up else "bullish"):
            s -= 1.5
        # 3. location: buy pullbacks, never chase (-2 to +2)
        dist = (price - e20l) / atr_l * (1 if up else -1)      # ATRs beyond the EMA20, in trade direction
        if -1.0 <= dist <= 0.8:
            s += 2; why.append("price on a pullback to the EMA20 (good location)")
        elif dist > 2.5:
            s -= 2; why.append("stretched far from the EMA20 (would be chasing)")
        # 4. RSI healthy, not exhausted
        if (40 <= rsi_l <= 65) if up else (35 <= rsi_l <= 60):
            s += 1
        elif (rsi_l > 75) if up else (rsi_l < 25):
            s -= 1.5; why.append(f"RSI {rsi_l:.0f} exhausted")
        # 5. momentum turning our way
        if (m["hist"] > m["hist_prev"]) == up:
            s += 1; why.append("MACD momentum turning " + ("up" if up else "down"))
        # 6. divergence against the trade
        if div and (("bearish" in div) if up else ("bullish" in div)):
            s -= 2; why.append(div + " against the trade")
        # 7. volume alive
        if avg_v and vol[-1] >= 0.8 * avg_v:
            s += 0.5
        # 8. BTC regime: alts follow Bitcoin
        if btc_bias == d:
            s += 0.5
        elif btc_bias and btc_bias != d:
            s -= 1.5; why.append(f"BTC trend is against a {d.lower()}")
        if htf == 0:                    # counter-trend: never a candidate, however good the rest looks
            s = min(s, 3.0)
        sc = round(max(0.0, s) / 9.5 * 10, 1)
        if not best or sc > best["score"]:
            best = {"direction": d, "score": sc, "reasons": why}
    return best


async def scan_market(mode: str = "swing", top: int = 8, min_vol: float = MIN_VOL,
                      min_score: float | None = None, hunter: bool = False) -> tuple[list[dict], int]:
    """Screen the liquid market. Returns (best candidates, number of coins screened).
    hunter: screen more coins and always return the best ones, whatever their score."""
    if min_score is None:
        min_score = 0.0 if hunter else MIN_SCORE
    coins = await universe(min_vol / 3 if hunter else min_vol, int(MAX_COINS * 1.7) if hunter else MAX_COINS)
    tfs = ("1h", "15m") if mode == "day" else ("4h", "1h")
    btc_bias = None
    try:
        btc_bias = _bias(await charts.candles(await charts.resolve(charts.parse_symbol("btc")), tfs[0], 300))
    except charts.ChartError:
        pass
    sem = asyncio.Semaphore(8)

    async def one(c):
        async with sem:
            try:
                sym = charts.parse_symbol(c["base"])
                if c["vol"] is not None:                 # from Binance's list: we already know where it trades
                    sym["source"] = {"name": "Binance"}
                else:
                    await charts.resolve(sym)
                h = await charts.candles(sym, tfs[0], 300)
                l = await charts.candles(sym, tfs[1], 300)
                return {**c, **score(h, l, None if c["base"] == "BTC" else btc_bias)}
            except Exception:
                return None

    res = [r for r in await asyncio.gather(*(one(c) for c in coins)) if r]
    res.sort(key=lambda r: -r["score"])
    return [r for r in res if r["score"] >= min_score][:top], len(coins)


FOREX = [x.strip().upper() for x in os.getenv(
    "FOREX_LIST", "EURUSD,GBPUSD,USDJPY,AUDUSD,USDCAD,USDCHF,NZDUSD,EURJPY,GBPJPY,XAUUSD,XAGUSD").split(",") if x.strip()]


async def scan_forex(mode: str = "swing", top: int = 6, min_score: float | None = None,
                     hunter: bool = False) -> tuple[list[dict], int]:
    """Same scoring for forex pairs and gold/silver (data: Twelve Data)."""
    if not charts.TWELVE_KEY:
        raise ScreenError("Forex needs a free TWELVE_DATA_API_KEY (twelvedata.com) in your Railway Variables.")
    if min_score is None:
        min_score = 0.0 if hunter else MIN_SCORE
    tfs = ("1h", "15m") if mode == "day" else ("4h", "1h")

    async def one(pair):
        try:
            sym = charts.parse_symbol(pair)
            h = await charts.candles(sym, tfs[0], 300)
            l = await charts.candles(sym, tfs[1], 300)
            return {"base": pair, "vol": None, "chg": None, **score(h, l)}
        except Exception:
            return None

    res = [r for r in await asyncio.gather(*(one(p) for p in FOREX)) if r]
    if not res:
        raise ScreenError("Couldn't load forex charts (check TWELVE_DATA_API_KEY, or the daily limit was reached).")
    res.sort(key=lambda r: -r["score"])
    return [r for r in res if r["score"] >= min_score][:top], len(FOREX)


def note(c: dict) -> str:
    """Context for the AI research: why the screener picked this coin."""
    return (f"(Market screener flagged a possible {c['direction']} with score {c['score']}/10: "
            f"{'; '.join(c['reasons'][:4])}. Verify it yourself; NO_TRADE is fine if it doesn't hold up.)")


def render(cands: list[dict], screened: int) -> str:
    lines = [f"🌐 *Screened {screened} markets*, best candidates:"]
    for c in cands:
        icon = "🟢" if c["direction"] == "LONG" else "🔴"
        extra = f" · 24h {c['chg']:+.1f}%" if c.get("chg") is not None else ""
        lines.append(f"{icon} *{c['base']}* {c['direction']} · score {c['score']}/10{extra}")
    lines.append("_Now researching the cleanest ones in depth (charts, whales, derivatives, news)…_")
    return "\n".join(lines)
