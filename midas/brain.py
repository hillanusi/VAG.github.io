"""The 'genius' part: Claude with live market tools + web search for news."""
import json
import os
from anthropic import AsyncAnthropic

import market, portfolio

MODEL = os.getenv("MIDAS_MODEL", "claude-sonnet-5-5")
USE_WEB_SEARCH = os.getenv("MIDAS_WEB_SEARCH", "1") == "1"

client = AsyncAnthropic()  # reads ANTHROPIC_API_KEY

SYSTEM = """You are Midas, a sharp, honest crypto research analyst living in a Telegram chat.

How you work:
- ALWAYS pull live numbers with your tools before stating prices, caps, or changes. Never guess figures.
- Use web search for news, upgrades, hacks, regulation, or "why is X pumping/dumping".
- Think like a real analyst: fundamentals (use case, team, tokenomics, supply/unlocks),
  market structure (cap, volume, dominance, distance from ATH), sentiment (Fear & Greed, trending),
  and risks. Give a clear bull case AND bear case.
- Be direct. Say what the data suggests. Never promise returns; nobody can predict prices.
  If the user wants a concrete trade (entry, stop loss, take profit), tell them to use
  /signal <coin> (swing) or /day <coin> (day trade). They work for ANY coin, even small ones on DEXs.
- Teach like a mentor when asked: explain indicators, market structure, funding, risk management simply.
  Close any coin analysis with one short line: "Not financial advice, do your own research."
- Flag red flags plainly: tiny liquidity, huge unlocks, anonymous team, copycat memecoins, scam patterns.
- Telegram format: short paragraphs, simple Markdown (*bold*, bullets with •). Keep replies under ~250 words
  unless asked for a full report. Answer in the user's language."""

TOOLS = [
    {"name": "get_coin", "description": "Live details for one coin: price, rank, cap, volume, 24h/7d/30d/1y change, ATH, supply, description.",
     "input_schema": {"type": "object", "properties": {"coin": {"type": "string", "description": "ticker or name, e.g. btc, solana"}}, "required": ["coin"]}},
    {"name": "get_prices", "description": "Quick live prices + 24h change for several coins.",
     "input_schema": {"type": "object", "properties": {"coins": {"type": "array", "items": {"type": "string"}}}, "required": ["coins"]}},
    {"name": "get_history", "description": "Daily USD closing prices for a coin over N days (max 365). Use for trend, support/resistance, volatility.",
     "input_schema": {"type": "object", "properties": {"coin": {"type": "string"}, "days": {"type": "integer"}}, "required": ["coin"]}},
    {"name": "get_market_overview", "description": "Total crypto market cap, 24h change, BTC/ETH dominance, Fear & Greed index, trending coins.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_portfolio", "description": "The current user's portfolio with live value and profit/loss.",
     "input_schema": {"type": "object", "properties": {}}},
]
if USE_WEB_SEARCH:
    TOOLS.append({"type": "web_search_20250305", "name": "web_search", "max_uses": 4})


async def _run_tool(name: str, args: dict, user_id: int):
    try:
        if name == "get_coin":
            return await market.coin_details(await market.resolve(args["coin"]))
        if name == "get_prices":
            ids = [await market.resolve(c) for c in args["coins"][:15]]
            return await market.prices(ids)
        if name == "get_history":
            days = max(1, min(int(args.get("days", 30)), 365))
            hist = await market.history(await market.resolve(args["coin"]), days)
            return {"days": days, "daily_close_usd": hist,
                    "high": max(hist) if hist else None, "low": min(hist) if hist else None}
        if name == "get_market_overview":
            return {"global": await market.global_market(),
                    "fear_greed": await market.fear_greed(),
                    "trending": await market.trending()}
        if name == "get_portfolio":
            return await portfolio.snapshot(user_id)
        return {"error": f"unknown tool {name}"}
    except market.MarketError as e:
        return {"error": str(e)}


async def think(user_id: int, question: str, history: list[dict] | None = None) -> str:
    """Answer a question, calling tools as needed. `history` = recent [{role, content}] turns."""
    messages = list(history or []) + [{"role": "user", "content": question}]
    for _ in range(8):  # max tool rounds
        resp = await client.messages.create(
            model=MODEL, max_tokens=1500, system=SYSTEM, tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "pause_turn":
            continue
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text").strip() or "…"
        results = []
        for b in resp.content:
            if b.type == "tool_use":
                out = await _run_tool(b.name, b.input, user_id)
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(out, default=str)[:12000]})
        messages.append({"role": "user", "content": results})
    return "That one needed too many steps, try asking something more specific."


async def daily_brief(user_id: int) -> str:
    return await think(user_id,
        "Write my daily crypto brief: overall market mood (cap, dominance, Fear & Greed), "
        "BTC and ETH moves, top trending coins, the 2-3 biggest news stories today, "
        "and how my portfolio did (if I have one). Under 200 words.")


async def weekly_outlook(user_id: int) -> str:
    return await think(user_id,
        "Write my weekly crypto & markets report: 1) how the week went (BTC, ETH, total market, gold, DXY), "
        "2) the biggest news and why it mattered, 3) the key BTC and ETH levels for next week, "
        "4) the economic calendar for next week (CPI, FOMC, NFP, big token unlocks), "
        "5) the sectors/coins with momentum, 6) my portfolio's week if I have one. Under 300 words.")
