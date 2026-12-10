"""Futures market data: funding rate, open interest and long/short ratio.
Tells Midas how crowded a trade is. Tries several exchanges, uses the first that answers."""
import httpx


async def _j(c, url, params=None):
    try:
        r = await c.get(url, params=params)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def _binance(c, b):
    p = await _j(c, "https://fapi.binance.com/fapi/v1/premiumIndex", {"symbol": f"{b}USDT"})
    if not p or "lastFundingRate" not in p:
        return None
    out = {"funding_rate_pct": float(p["lastFundingRate"]) * 100}
    oi = await _j(c, "https://fapi.binance.com/futures/data/openInterestHist",
                  {"symbol": f"{b}USDT", "period": "1h", "limit": 25})
    if oi and len(oi) > 1:
        a, z = float(oi[0]["sumOpenInterestValue"]), float(oi[-1]["sumOpenInterestValue"])
        out["open_interest_usd"] = z
        out["oi_change_24h_pct"] = (z - a) / a * 100 if a else None
    ls = await _j(c, "https://fapi.binance.com/futures/data/globalLongShortAccountRatio",
                  {"symbol": f"{b}USDT", "period": "1h", "limit": 1})
    if ls:
        out["long_short_ratio"] = float(ls[-1]["longShortRatio"])
    return out


async def _bybit(c, b):
    t = await _j(c, "https://api.bybit.com/v5/market/tickers", {"category": "linear", "symbol": f"{b}USDT"})
    try:
        x = t["result"]["list"][0]
    except (TypeError, KeyError, IndexError):
        return None
    out = {"funding_rate_pct": float(x["fundingRate"]) * 100,
           "open_interest_usd": float(x.get("openInterestValue") or 0)}
    r = await _j(c, "https://api.bybit.com/v5/market/account-ratio",
                 {"category": "linear", "symbol": f"{b}USDT", "period": "1h", "limit": 1})
    try:
        y = r["result"]["list"][0]
        out["long_short_ratio"] = float(y["buyRatio"]) / float(y["sellRatio"])
    except (TypeError, KeyError, IndexError, ZeroDivisionError):
        pass
    return out


async def _okx(c, b):
    f = await _j(c, "https://www.okx.com/api/v5/public/funding-rate", {"instId": f"{b}-USDT-SWAP"})
    try:
        out = {"funding_rate_pct": float(f["data"][0]["fundingRate"]) * 100}
    except (TypeError, KeyError, IndexError):
        return None
    oi = await _j(c, "https://www.okx.com/api/v5/public/open-interest",
                  {"instType": "SWAP", "instId": f"{b}-USDT-SWAP"})
    try:
        out["open_interest_usd"] = float(oi["data"][0]["oiUsd"])
    except (TypeError, KeyError, IndexError, ValueError):
        pass
    ls = await _j(c, "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio",
                  {"ccy": b, "period": "1H"})
    try:
        out["long_short_ratio"] = float(ls["data"][0][1])
    except (TypeError, KeyError, IndexError, ValueError):
        pass
    return out


async def _gate(c, b):
    t = await _j(c, "https://api.gateio.ws/api/v4/futures/usdt/tickers", {"contract": f"{b}_USDT"})
    try:
        x = t[0]
        return {"funding_rate_pct": float(x["funding_rate"]) * 100}
    except (TypeError, KeyError, IndexError):
        return None


async def _mexc(c, b):
    t = await _j(c, f"https://contract.mexc.com/api/v1/contract/funding_rate/{b}_USDT")
    try:
        return {"funding_rate_pct": float(t["data"]["fundingRate"]) * 100}
    except (TypeError, KeyError):
        return None


SOURCES = [("Binance", _binance), ("Bybit", _bybit), ("OKX", _okx), ("Gate", _gate), ("MEXC", _mexc)]


def explain(d: dict) -> list[str]:
    notes = []
    f = d.get("funding_rate_pct")
    if f is not None:
        if f > 0.05: notes.append("funding very positive: longs are crowded and paying, so a long squeeze (drop) is possible")
        elif f < -0.03: notes.append("funding negative: shorts are crowded, so a short squeeze (pump) is possible")
        else: notes.append("funding neutral")
    ls = d.get("long_short_ratio")
    if ls:
        if ls > 2: notes.append("far more accounts long than short (crowded long, contrarian bearish)")
        elif ls < 0.7: notes.append("more accounts short than long (crowded short, contrarian bullish)")
    oi = d.get("oi_change_24h_pct")
    if oi is not None:
        notes.append(f"open interest {'rising' if oi > 0 else 'falling'} {oi:+.1f}% in 24h "
                     "(rising OI + rising price = new money pushing the trend; rising OI + falling price = new shorts)")
    return notes


async def get(base: str) -> dict:
    base = base.upper()
    async with httpx.AsyncClient(timeout=12) as c:
        for name, fn in SOURCES:
            try:
                d = await fn(c, base)
            except Exception:
                d = None
            if d:
                d = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}
                d["source"] = name
                d["meaning"] = explain(d)
                return d
    return {"error": f"No futures market found for {base} (spot-only coin, so skip this factor)."}
