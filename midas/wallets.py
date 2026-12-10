"""Read-only wallet tracking: paste a PUBLIC address, see what it holds and what it's worth.
Bitcoin (mempool.space), Ethereum + ERC-20 (Ethplorer), Solana + SPL tokens (public RPC + Jupiter prices).
Never asks for private keys or seed phrases."""
import os
import re

import httpx

SOL_RPC = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
ETHPLORER_KEY = os.getenv("ETHPLORER_KEY", "freekey")
SPL_PROGRAMS = ["TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"]
SOL_MINT = "So11111111111111111111111111111111111111112"


def chain_of(addr: str) -> str | None:
    if re.fullmatch(r"0x[a-fA-F0-9]{40}", addr): return "ethereum"
    if re.fullmatch(r"(bc1[a-z0-9]{25,62}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})", addr): return "bitcoin"
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", addr): return "solana"
    return None


async def _get(c, url, params=None):
    try:
        r = await c.get(url, params=params)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def _btc(c, addr):
    d = await _get(c, f"https://mempool.space/api/address/{addr}")
    if not d:
        return None
    s = d["chain_stats"]; m = d["mempool_stats"]
    btc = (s["funded_txo_sum"] - s["spent_txo_sum"] + m["funded_txo_sum"] - m["spent_txo_sum"]) / 1e8
    p = await _get(c, "https://api.coingecko.com/api/v3/simple/price", {"ids": "bitcoin", "vs_currencies": "usd"})
    price = (p or {}).get("bitcoin", {}).get("usd", 0)
    return [{"symbol": "BTC", "amount": btc, "usd": btc * price}]


async def _eth(c, addr):
    d = await _get(c, f"https://api.ethplorer.io/getAddressInfo/{addr}", {"apiKey": ETHPLORER_KEY})
    if not d or "ETH" not in d:
        return None
    eth = d["ETH"]
    out = [{"symbol": "ETH", "amount": eth.get("balance", 0),
            "usd": eth.get("balance", 0) * ((eth.get("price") or {}).get("rate") or 0)}]
    for t in d.get("tokens", []):
        info = t.get("tokenInfo", {})
        dec = int(info.get("decimals") or 0)
        amt = float(t.get("rawBalance") or t.get("balance") or 0) / (10 ** dec)
        rate = (info.get("price") or {}).get("rate") if isinstance(info.get("price"), dict) else 0
        if amt > 0:
            out.append({"symbol": info.get("symbol") or "?", "amount": amt, "usd": amt * (rate or 0)})
    return out


async def _rpc(c, method, params):
    try:
        r = await c.post(SOL_RPC, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        return r.json().get("result") if r.status_code == 200 else None
    except Exception:
        return None


async def _sol(c, addr):
    bal = await _rpc(c, "getBalance", [addr])
    if bal is None:
        return None
    holdings = {SOL_MINT: bal["value"] / 1e9}
    for prog in SPL_PROGRAMS:
        res = await _rpc(c, "getTokenAccountsByOwner", [addr, {"programId": prog}, {"encoding": "jsonParsed"}])
        for acc in (res or {}).get("value", []):
            try:
                info = acc["account"]["data"]["parsed"]["info"]
                amt = float(info["tokenAmount"]["uiAmount"] or 0)
            except (KeyError, TypeError):
                continue
            if amt > 0:
                holdings[info["mint"]] = holdings.get(info["mint"], 0) + amt
    mints = list(holdings)[:50]
    prices = await _get(c, "https://lite-api.jup.ag/price/v3", {"ids": ",".join(mints)}) or {}
    out = []
    for m in mints:
        p = (prices.get(m) or {}).get("usdPrice") or 0
        sym = "SOL" if m == SOL_MINT else None
        if not sym:
            meta = await _get(c, "https://lite-api.jup.ag/tokens/v2/search", {"query": m})
            sym = (meta[0].get("symbol") if isinstance(meta, list) and meta else None) or f"{m[:4]}…"
        out.append({"symbol": sym, "amount": holdings[m], "usd": holdings[m] * p})
    return out


async def lookup(addr: str) -> dict:
    chain = chain_of(addr.strip())
    if not chain:
        return {"error": "That doesn't look like a Bitcoin, Ethereum or Solana address."}
    async with httpx.AsyncClient(timeout=20) as c:
        fn = {"bitcoin": _btc, "ethereum": _eth, "solana": _sol}[chain]
        rows = await fn(c, addr.strip())
    if rows is None:
        return {"error": f"Couldn't read that {chain} wallet right now, try again later."}
    rows = sorted([r for r in rows if r["amount"] > 0], key=lambda r: -r["usd"])
    return {"chain": chain, "address": addr, "holdings": rows, "total_usd": sum(r["usd"] for r in rows)}


def _usd(x):
    return f"${x:,.2f}" if x >= 1 else f"${x:.4f}"


def render(w: dict, label: str | None = None) -> str:
    if "error" in w:
        return f"👛 {w['error']}"
    a = w["address"]
    lines = [f"👛 *{label or w['chain'].title()} wallet* `{a[:6]}…{a[-4:]}`",
             f"Total: *{_usd(w['total_usd'])}*"]
    shown = [r for r in w["holdings"] if r["usd"] >= 1][:15]
    for r in shown:
        pct = r["usd"] / w["total_usd"] * 100 if w["total_usd"] else 0
        lines.append(f"• {r['symbol']}: {r['amount']:,.4g} = {_usd(r['usd'])} ({pct:.0f}%)")
    hidden = len(w["holdings"]) - len(shown)
    if hidden > 0:
        lines.append(f"_+{hidden} tiny/unpriced tokens hidden_")
    return "\n".join(lines)
