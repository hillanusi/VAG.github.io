"""Free market data: CoinGecko (prices, coins, trending) + alternative.me (Fear & Greed)."""
import time
import httpx

CG = "https://api.coingecko.com/api/v3"
FNG = "https://api.alternative.me/fng/"

# Fast path for the most common tickers (avoids a search call)
COMMON = {
    "btc": "bitcoin", "eth": "ethereum", "sol": "solana", "bnb": "binancecoin",
    "xrp": "ripple", "ada": "cardano", "doge": "dogecoin", "ton": "the-open-network",
    "trx": "tron", "avax": "avalanche-2", "dot": "polkadot", "link": "chainlink",
    "matic": "matic-network", "pol": "polygon-ecosystem-token", "ltc": "litecoin",
    "usdt": "tether", "usdc": "usd-coin", "shib": "shiba-inu", "pepe": "pepe",
    "sui": "sui", "near": "near", "apt": "aptos", "arb": "arbitrum", "op": "optimism",
}

_cache: dict[str, tuple[float, object]] = {}


class MarketError(Exception):
    pass


async def _get(url: str, params: dict | None = None, ttl: int = 30):
    key = url + str(sorted((params or {}).items()))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(url, params=params, headers={"accept": "application/json"})
    if r.status_code == 429:
        raise MarketError("Rate limited by CoinGecko, try again in a minute.")
    if r.status_code != 200:
        raise MarketError(f"Data source error ({r.status_code}).")
    data = r.json()
    _cache[key] = (time.time(), data)
    return data


async def resolve(symbol_or_name: str) -> str:
    """Turn 'btc' / 'Bitcoin' / 'bitcoin' into a CoinGecko id."""
    q = symbol_or_name.strip().lower()
    if q in COMMON:
        return COMMON[q]
    data = await _get(f"{CG}/search", {"query": q}, ttl=3600)
    coins = data.get("coins", [])
    if not coins:
        raise MarketError(f"I couldn't find a coin called '{symbol_or_name}'.")
    exact = [c for c in coins if c["symbol"].lower() == q or c["id"] == q]
    pick = exact[0] if exact else coins[0]
    COMMON[q] = pick["id"]
    return pick["id"]


async def prices(ids: list[str], vs: str = "usd") -> dict:
    """{id: {usd, usd_24h_change, usd_market_cap}}"""
    if not ids:
        return {}
    return await _get(f"{CG}/simple/price", {
        "ids": ",".join(sorted(set(ids))), "vs_currencies": vs,
        "include_24hr_change": "true", "include_market_cap": "true",
    })


async def coin_details(coin_id: str) -> dict:
    d = await _get(f"{CG}/coins/{coin_id}", {
        "localization": "false", "tickers": "false", "community_data": "false",
        "developer_data": "false", "sparkline": "false",
    }, ttl=120)
    m = d.get("market_data", {})
    usd = lambda k: (m.get(k) or {}).get("usd")
    return {
        "id": d["id"], "name": d["name"], "symbol": d["symbol"].upper(),
        "rank": d.get("market_cap_rank"),
        "price": usd("current_price"), "market_cap": usd("market_cap"),
        "volume_24h": usd("total_volume"),
        "change_24h_pct": m.get("price_change_percentage_24h"),
        "change_7d_pct": m.get("price_change_percentage_7d"),
        "change_30d_pct": m.get("price_change_percentage_30d"),
        "change_1y_pct": m.get("price_change_percentage_1y"),
        "ath": usd("ath"), "ath_change_pct": usd("ath_change_percentage"),
        "circulating_supply": m.get("circulating_supply"),
        "max_supply": m.get("max_supply"),
        "categories": d.get("categories", [])[:5],
        "description": (d.get("description", {}).get("en") or "")[:800],
        "homepage": (d.get("links", {}).get("homepage") or [""])[0],
    }


async def history(coin_id: str, days: int = 30) -> list[float]:
    d = await _get(f"{CG}/coins/{coin_id}/market_chart",
                   {"vs_currency": "usd", "days": days, "interval": "daily"}, ttl=600)
    return [round(p[1], 6) for p in d.get("prices", [])]


SKIP_WORDS = ("usd", "wrapped", "staked", "bridged", "restaked", "liquid staking", "gold", "tokenized")
SKIP_SYMBOLS = {"usdt", "usdc", "dai", "fdusd", "usde", "tusd", "usds", "pyusd", "usd1", "busd", "usdd",
                "wbtc", "weth", "steth", "wsteth", "weeth", "cbbtc", "reth", "wbeth", "lbtc", "solvbtc",
                "jitosol", "msol", "bnsol", "susde", "xaut", "paxg", "bsc-usd", "usdtb", "buidl"}


async def top_coins(n: int = 30) -> list[str]:
    """Top coins by market cap, without stablecoins, wrapped and staked copies."""
    d = await _get(f"{CG}/coins/markets", {"vs_currency": "usd", "order": "market_cap_desc",
                                            "per_page": min(n * 2, 250), "page": 1}, ttl=1800)
    out = []
    for c in d:
        sym, name = c["symbol"].lower(), c["name"].lower()
        if sym in SKIP_SYMBOLS or any(w in name for w in SKIP_WORDS):
            continue
        out.append(c["symbol"].upper())
        if len(out) >= n:
            break
    return out


async def trending() -> list[dict]:
    d = await _get(f"{CG}/search/trending", ttl=300)
    return [{"name": c["item"]["name"], "symbol": c["item"]["symbol"],
             "rank": c["item"].get("market_cap_rank")} for c in d.get("coins", [])[:10]]


async def global_market() -> dict:
    d = (await _get(f"{CG}/global", ttl=300))["data"]
    return {
        "total_market_cap_usd": d["total_market_cap"]["usd"],
        "volume_24h_usd": d["total_volume"]["usd"],
        "market_cap_change_24h_pct": d["market_cap_change_percentage_24h_usd"],
        "btc_dominance_pct": d["market_cap_percentage"]["btc"],
        "eth_dominance_pct": d["market_cap_percentage"]["eth"],
    }


async def fear_greed() -> dict:
    d = await _get(FNG, {"limit": 1}, ttl=1800)
    x = d["data"][0]
    return {"value": int(x["value"]), "label": x["value_classification"]}


def fmt_usd(x: float | None) -> str:
    if x is None:
        return "n/a"
    if x < 0:
        return "-" + fmt_usd(-x)
    if x >= 1e12: return f"${x/1e12:.2f}T"
    if x >= 1e9: return f"${x/1e9:.2f}B"
    if x >= 1e6: return f"${x/1e6:.2f}M"
    if x >= 1: return f"${x:,.2f}"
    return f"${x:.6f}"


def fmt_pct(x: float | None) -> str:
    if x is None:
        return "n/a"
    arrow = "🟢" if x >= 0 else "🔴"
    return f"{arrow} {x:+.2f}%"
