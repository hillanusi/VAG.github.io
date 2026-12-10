"""Portfolio valuation and profit/loss."""
import market, storage


async def snapshot(user_id: int) -> dict:
    rows = storage.holdings(user_id)
    if not rows:
        return {"positions": [], "total_value": 0, "total_cost": 0, "pnl": 0, "pnl_pct": 0}
    px = await market.prices([r["coin_id"] for r in rows])
    positions, total_value, total_cost = [], 0.0, 0.0
    for r in rows:
        p = px.get(r["coin_id"], {})
        price = p.get("usd") or 0
        value = price * r["amount"]
        cost = r["avg_price"] * r["amount"]
        total_value += value
        total_cost += cost
        positions.append({
            "coin": r["coin_id"], "amount": r["amount"], "avg_price": r["avg_price"],
            "price": price, "value": value, "pnl": value - cost,
            "pnl_pct": ((value - cost) / cost * 100) if cost else 0,
            "change_24h_pct": p.get("usd_24h_change"),
        })
    for pos in positions:
        pos["weight_pct"] = pos["value"] / total_value * 100 if total_value else 0
    positions.sort(key=lambda x: -x["value"])
    pnl = total_value - total_cost
    return {"positions": positions, "total_value": total_value, "total_cost": total_cost,
            "pnl": pnl, "pnl_pct": (pnl / total_cost * 100) if total_cost else 0}


def render(s: dict) -> str:
    if not s["positions"]:
        return "Your portfolio is empty. Add a coin with:\n/add btc 0.05 65000  (coin, amount, buy price)"
    lines = ["💼 *Your portfolio*\n"]
    for p in s["positions"]:
        lines.append(
            f"*{p['coin']}*: {p['amount']:g} @ {market.fmt_usd(p['avg_price'])}\n"
            f"  now {market.fmt_usd(p['price'])} · value {market.fmt_usd(p['value'])} "
            f"({p['weight_pct']:.0f}%)\n"
            f"  P/L {market.fmt_usd(p['pnl'])} {market.fmt_pct(p['pnl_pct'])} · 24h {market.fmt_pct(p['change_24h_pct'])}"
        )
    lines.append(f"\n*Total*: {market.fmt_usd(s['total_value'])}  "
                 f"P/L {market.fmt_usd(s['pnl'])} {market.fmt_pct(s['pnl_pct'])}")
    top = s["positions"][0]
    if top["weight_pct"] > 60 and len(s["positions"]) > 1:
        lines.append(f"⚠️ {top['coin']} is {top['weight_pct']:.0f}% of your portfolio, that's a lot of risk in one coin.")
    return "\n".join(lines)
