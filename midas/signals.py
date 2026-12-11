"""Signal agent: reads charts on several timeframes, researches the web and X,
then submits ONE validated trade (or NO TRADE) through a strict tool."""
import json
import os
import httpx
from anthropic import AsyncAnthropic

import charts, derivatives, market, storage, whales

MODEL = os.getenv("MIDAS_SIGNAL_MODEL", os.getenv("MIDAS_MODEL", "claude-sonnet-5-5"))
X_BEARER = os.getenv("X_BEARER_TOKEN", "")
MIN_RR = float(os.getenv("MIN_RR", "1.5"))
MIN_CONF_DAY = int(os.getenv("MIN_CONF_DAY", "6"))      # weaker day setups become NO TRADE
MIN_CONF_SWING = int(os.getenv("MIN_CONF_SWING", "5"))

client = AsyncAnthropic()

SYSTEM = f"""You are Midas, an elite, disciplined trader and market analyst (crypto, forex, gold).
Your job: research one market and deliver ONE high-quality trade, or NO TRADE when there is no edge.
Protecting capital comes first. A skipped trade costs nothing; a bad trade costs money.

PROCESS (do all of it):
1. analyze_chart. Read top-down: higher timeframe = direction, middle = structure, lowest = entry.
   You get trend, EMA20/50/200, RSI, RSI divergence, MACD momentum, ATR, Bollinger (position, squeeze),
   market structure (HH/HL or LH/LL, break of structure), last candle pattern, volatility regime,
   support/resistance, VWAP (intraday) and, for altcoins, btc_context.
2. Crypto: get_whales (are big players buying or selling right now?) and get_derivatives (funding, open
   interest, long/short ratio) to see how crowded the trade is.
   Then get_market_overview (Fear & Greed, BTC dominance, trending).
3. web_search: news for this asset in the last 24-48h, macro calendar (CPI, NFP, FOMC, rate decisions),
   token unlocks, ETF flows, hacks, listings/delistings, regulation. Check X sentiment (search_x, or web
   search with site:x.com). Social hype is a weak and often contrarian signal.
4. Decide with the playbook below, then call submit_signal once. If it returns an error, fix it.

PLAYBOOK (what separates pros from gamblers):
- Trend alignment: only trade in the direction where the higher and middle timeframes agree. If they
  disagree, NO_TRADE or wait for a pullback.
- Altcoins follow BTC. Never long an alt while BTC's structure is bearish on the higher timeframe
  (and the reverse for shorts), unless the alt is clearly decoupled with its own strong catalyst.
- Location: buy near support / demand / VWAP / EMA20-50 pullbacks in an uptrend; sell near resistance in a
  downtrend. NEVER enter in the middle of a range, and never chase a big candle that already moved more than
  ~1.5 ATR. Wait for the retest.
- Confirmation: prefer an entry with a reason on the lowest timeframe: engulfing or pin-bar rejection at the
  level, break and retest, or reclaim of VWAP.
- Liquidity: obvious equal highs/lows and round numbers attract stop hunts. Put the stop BEYOND the swing plus a
  buffer (at least ~1 ATR of the entry timeframe), never exactly on the level. Stops that are too tight are the
  #1 reason good ideas lose.
- Momentum warnings: RSI divergence against your direction, RSI above 75 for longs or below 25 for shorts,
  price at an outer Bollinger band = lower confidence or wait.
- Bollinger squeeze + low volatility = breakout coming; trade the confirmed break, not the guess.
- Crowding: very positive funding + high long/short ratio = longs crowded (squeeze risk down). Negative
  funding + crowded shorts = squeeze risk up. Don't join the crowd at extremes.
- Volume: breakouts need volume above average; low-volume moves often fail.
- Whales: whale buying + bullish chart = stronger long. Whales selling into a pump = distribution, so avoid
  longs. On meme coins this matters most: one wallet dumping or few big wallets = very high risk, so lower
  confidence or NO_TRADE.
- Thin liquidity (DEX pools, small exchanges, tiny caps): wider stops, lower confidence, and say so.
- Targets: TP1 at the next real level, TP2 at the one after. Risk/reward to TP1 must be at least {MIN_RR}.
- Confidence: 5 = coin flip with a small edge, 6-7 = solid aligned setup, 8 = everything agrees (rare),
  9-10 almost never. Count the factors for and against honestly.

LEARN FROM YOUR RECORD: you'll be given your recent closed trades. If similar trades lost recently
(same asset, same direction, same mode, stops hit fast), find the likely cause (stop too tight? against BTC?
chased? news?) and avoid repeating it. Mention it in the reasons if it changed your decision.

Never invent numbers; use tool data. Write the reasons in the user's language: short, concrete,
4-6 bullets covering chart, BTC/market context, derivatives, news."""

DAY_RULES = """

DAY TRADING MODE (this request): the trade must open and close within the same day.
- analyze_chart returns 4h (bias), 1h (structure), 15m (setup) and 5m (entry). Trade in the direction of the 1h/4h bias.
- The 1h AND 15m structure must agree with your direction. If not: NO_TRADE.
- Best day-trade entries: pullback to VWAP or the 15m EMA20 in the trend direction, with a 5m/15m rejection
  candle; or a break-and-retest of the day's range. Avoid trading the first spike after news.
- Stop loss: beyond the nearest 15m swing PLUS a buffer, at least 1.2x the 15m ATR from entry (the system
  rejects tighter stops). Targets: the next 15m/1h levels, reachable within hours.
- Price far from VWAP (more than ~2 ATR) is stretched: don't chase, wait for mean reversion.
- Entry must be very close to current price (it can trigger soon).
- Check the economic calendar with web search (CPI, NFP, FOMC, central bank speeches). If high-impact news is due
  within the next 60 minutes, choose NO_TRADE.
- Forex/gold: the best hours are the London and New York sessions (about 07:00-17:00 UTC). If the market is quiet
  (Asian session, low 5m volume/ATR, weekend), prefer NO_TRADE.
- Set timeframe to something like '15M/5M intraday (close by end of day)'. Any trade not finished by the end of the day gets closed."""

HUNTER_RULES = f"""

HUNTER MODE (this request): the user wants a TRADE. Crypto always moves somewhere, so find the best available one.
- Do NOT answer NO_TRADE because the setup is imperfect. Pick the better side (long or short) and build the cleanest
  trade you can: entry near a real level, stop BEYOND the swing with an ATR buffer, targets at the next real levels,
  risk/reward to TP1 at least {MIN_RR}. Ranges are tradable too: buy support / sell resistance with the stop outside.
- Be HONEST with confidence. A weak setup gets 4-5; the system then sizes it small. Never inflate confidence.
- Put the main weakness of the trade in the reasons, so the user knows the risk.
- NO_TRADE is only allowed if: there is no chart data, high-impact news (CPI, FOMC, NFP) is due within 60 minutes,
  or no stop/target combination reaches R:R {MIN_RR} near the current price."""

TOOLS = [
    {"name": "analyze_chart",
     "description": "Multi-timeframe technical read: trend, EMAs, RSI + divergence, MACD, ATR, Bollinger, market structure, candle pattern, volatility, support/resistance, VWAP (intraday), BTC context for altcoins, and the data source. Works for ANY crypto coin (any exchange or DEX) and forex/metals.",
     "input_schema": {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]}},
    {"name": "get_derivatives",
     "description": "Crypto futures data for a coin: funding rate, open interest (24h change), long/short ratio, with plain meaning. Shows how crowded longs/shorts are.",
     "input_schema": {"type": "object", "properties": {"coin": {"type": "string", "description": "ticker, e.g. BTC, SOL, PEPE"}}, "required": ["coin"]}},
    {"name": "get_whales",
     "description": "Whale tracking: recent big trades for a coin (exchange trades or DEX pool swaps): whale buys vs sells, net flow, biggest trades, and for meme coins how many big wallets are buying/selling.",
     "input_schema": {"type": "object", "properties": {"coin": {"type": "string"}}, "required": ["coin"]}},
    {"name": "get_market_overview",
     "description": "Crypto market mood: total cap, BTC dominance, Fear & Greed, trending coins.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "submit_signal",
     "description": "Submit the final trade. Call once at the end.",
     "input_schema": {"type": "object", "properties": {
         "symbol": {"type": "string"},
         "direction": {"type": "string", "enum": ["LONG", "SHORT", "NO_TRADE"]},
         "entry_low": {"type": "number"}, "entry_high": {"type": "number"},
         "stop_loss": {"type": "number"}, "tp1": {"type": "number"}, "tp2": {"type": "number"},
         "timeframe": {"type": "string", "description": "e.g. '4H swing (1-5 days)' or '1H intraday'"},
         "confidence": {"type": "integer", "minimum": 1, "maximum": 10},
         "reasons": {"type": "array", "items": {"type": "string"}, "description": "3-5 short bullets: chart + news + sentiment"},
         "invalidation": {"type": "string", "description": "what would cancel the idea"},
     }, "required": ["symbol", "direction", "confidence", "reasons"]}},
    {"type": "web_search_20250305", "name": "web_search", "max_uses": 6},
]
if X_BEARER:
    TOOLS.insert(2, {"name": "search_x",
        "description": "Recent posts from X/Twitter (last 7 days). Use queries like '$BTC lang:en -is:retweet'.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}})


async def _search_x(query: str) -> dict:
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get("https://api.x.com/2/tweets/search/recent",
                        headers={"Authorization": f"Bearer {X_BEARER}"},
                        params={"query": query, "max_results": 25,
                                "tweet.fields": "created_at,public_metrics", "sort_order": "relevancy"})
    if r.status_code != 200:
        return {"error": f"X API {r.status_code}: {r.text[:200]}"}
    return {"posts": [{"text": t["text"][:280], "likes": t["public_metrics"]["like_count"],
                       "at": t["created_at"]} for t in r.json().get("data", [])]}


def validate(sig: dict, price: float | None, mode: str = "swing", atr_entry: float | None = None) -> str | None:
    """Return an error message if the trade is broken, else None. Fills computed fields."""
    if sig["direction"] == "NO_TRADE":
        return None
    need = ["entry_low", "entry_high", "stop_loss", "tp1", "tp2"]
    if any(sig.get(k) is None for k in need):
        return f"Missing fields: {[k for k in need if sig.get(k) is None]}"
    lo, hi = sorted([sig["entry_low"], sig["entry_high"]])
    sig["entry_low"], sig["entry_high"] = lo, hi
    entry = (lo + hi) / 2
    sl, t1, t2 = sig["stop_loss"], sig["tp1"], sig["tp2"]
    if sig["direction"] == "LONG" and not (sl < lo and hi < t1 <= t2):
        return "For LONG: stop_loss < entry_low <= entry_high < tp1 <= tp2."
    if sig["direction"] == "SHORT" and not (sl > hi and lo > t1 >= t2):
        return "For SHORT: stop_loss > entry_high >= entry_low > tp1 >= tp2."
    risk = abs(entry - sl)
    rr1, rr2 = abs(t1 - entry) / risk, abs(t2 - entry) / risk
    if rr1 < MIN_RR:
        return f"Risk/reward to TP1 is {rr1:.2f}, needs >= {MIN_RR}. Adjust levels or choose NO_TRADE."
    if mode == "day" and atr_entry and abs(entry - sl) < 1.2 * atr_entry:
        return (f"Stop loss is too tight: {abs(entry - sl):.6g} from entry but the 15m ATR is {atr_entry:.6g}. "
                f"Put it beyond the swing with at least {1.2 * atr_entry:.6g} of room (then re-check R:R), or NO_TRADE.")
    max_dist = 0.015 if mode == "day" else 0.08
    if price and abs(entry - price) / price > max_dist:
        return f"Entry {entry} is too far from current price {price}. Use a realistic entry zone."
    sig["rr1"], sig["rr2"] = round(rr1, 2), round(rr2, 2)
    sig["risk_pct"] = round(risk / entry * 100, 2)
    return None


def track_record_text(n: int = 12) -> str:
    rows = storage.recent_closed(n)
    if not rows:
        return "YOUR RECENT TRACK RECORD: no closed trades yet."
    lines = ["YOUR RECENT TRACK RECORD (newest first). Learn from it:"]
    for r in rows:
        why = (r.get("first_reason") or "")[:110]
        lines.append(f"- #{r['id']} {r['symbol']} {r['direction']} {r.get('mode') or 'swing'} conf {r['confidence']}/10 "
                     f"-> {r['result']} ({(r['r_multiple'] or 0):+.2f}R). Reason given: {why}")
    for mode in ("day", "swing"):
        sub = [r for r in rows if (r.get("mode") or "swing") == mode]
        if sub:
            w = sum(1 for r in sub if (r["r_multiple"] or 0) > 0)
            lines.append(f"{mode} trades: {w}/{len(sub)} wins recently.")
    return "\n".join(lines)


DAY_WORDS = ("day", "intraday", "scalp", "today", "jour")


def is_day_request(note: str) -> bool:
    return any(w in note.lower() for w in DAY_WORDS)


def grade(conf: int) -> str:
    return "A" if conf >= 8 else "B" if conf >= 6 else "C"


async def generate(symbol: str, user_note: str = "", mode: str | None = None, force: bool = False) -> dict:
    """Run the research loop and return a validated signal dict. mode: 'swing' or 'day'.
    force (hunter mode): always look for a tradable setup and grade it, instead of skipping weak ones."""
    mode = mode or ("day" if is_day_request(user_note) else "swing")
    sym = charts.parse_symbol(symbol)
    try:
        await charts.resolve(sym)
    except charts.ChartError as e:
        return {"symbol": sym["display"], "market": sym["market"], "direction": "NO_TRADE", "mode": mode,
                "confidence": 0, "reasons": [str(e)]}
    state = {"price": None, "atr_entry": None, "pushed": False}
    system = SYSTEM + (DAY_RULES if mode == "day" else "") + (HUNTER_RULES if force else "")
    tfs = ("4h", "1h", "15m", "5m") if mode == "day" else ("1d", "4h", "1h")
    kind = "day trade (open and close today)" if mode == "day" else "trade"
    prompt = (f"Give me your best {kind} on {sym['display']} ({sym['market']}, data: {charts.source_label(sym)}). "
              f"{user_note}\n\n{track_record_text()}").strip()
    messages = [{"role": "user", "content": prompt}]

    for _ in range(12):
        resp = await client.messages.create(model=MODEL, max_tokens=2500, system=system,
                                            tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "pause_turn":   # long web search, let Claude continue
            continue
        if resp.stop_reason != "tool_use":
            messages.append({"role": "user", "content": "Now call submit_signal with your final decision."})
            continue
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                if b.name == "analyze_chart":
                    out = await charts.multi_timeframe(b.input["symbol"], tfs)
                    state["price"] = out["price"]
                    entry_tf = "15m" if mode == "day" else tfs[-1]
                    state["atr_entry"] = out["timeframes"].get(entry_tf, {}).get("atr14")
                elif b.name == "get_whales":
                    out = await whales.get(b.input["coin"])
                elif b.name == "get_derivatives":
                    out = await derivatives.get(b.input["coin"])
                elif b.name == "get_market_overview":
                    out = {"global": await market.global_market(), "fear_greed": await market.fear_greed(),
                           "trending": await market.trending()}
                elif b.name == "search_x":
                    out = await _search_x(b.input["query"])
                elif b.name == "submit_signal":
                    sig = dict(b.input)
                    sig["symbol"] = sym["display"]
                    sig["market"] = sym["market"]
                    sig["mode"] = mode
                    err = validate(sig, state["price"], mode, state["atr_entry"] if mode == "day" else None)
                    if not err and force and sig["direction"] == "NO_TRADE" and not state["pushed"]:
                        state["pushed"] = True      # hunter: push back once, then accept a real NO_TRADE reason
                        err = ("Hunter mode: give the best available LONG or SHORT with honest (even low) confidence. "
                               "Only NO_TRADE for missing data, high-impact news within 60 min, or no valid "
                               f"stop/targets with R:R >= {MIN_RR}. If so, say exactly which one.")
                    if err:
                        out = {"error": err}
                    else:
                        sig["price_at_signal"] = state["price"]
                        sig["source"] = charts.source_label(sym)
                        floor = MIN_CONF_DAY if mode == "day" else MIN_CONF_SWING
                        if sig["direction"] != "NO_TRADE":
                            sig["grade"] = grade(sig.get("confidence", 0))
                        if not force and sig["direction"] != "NO_TRADE" and sig.get("confidence", 0) < floor:
                            sig["reasons"] = [f"Best idea was {sig['direction']} at only {sig['confidence']}/10, "
                                              f"below the {floor}/10 minimum, so I'm skipping it."] + sig.get("reasons", [])
                            sig["direction"] = "NO_TRADE"
                        return sig
                else:
                    out = {"error": "unknown tool"}
            except (charts.ChartError, market.MarketError) as e:
                out = {"error": str(e)}
            results.append({"type": "tool_result", "tool_use_id": b.id,
                            "content": json.dumps(out, default=str)[:15000],
                            **({"is_error": True} if "error" in out else {})})
        messages.append({"role": "user", "content": results})
    return {"symbol": sym["display"], "market": sym["market"], "direction": "NO_TRADE", "mode": mode,
            "confidence": 0, "reasons": ["Research did not converge, try again."]}


def _fmt(x) -> str:
    if x is None: return "-"
    if abs(x) >= 1000: return f"{x:,.2f}"
    if abs(x) >= 1: return f"{x:.4f}".rstrip("0").rstrip(".")
    return f"{x:.8f}".rstrip("0")


def render(sig: dict, signal_id: int | None = None) -> str:
    """Copy-paste block (Telegram code block = tap to copy) + reasons."""
    head = f"#{signal_id} " if signal_id else ""
    if sig["direction"] == "NO_TRADE":
        reasons = "\n".join(f"• {r}" for r in sig.get("reasons", []))
        return f"⏸ *{head}{sig['symbol']}: NO TRADE*\n\n{reasons}\n\n_No edge right now. Sitting out is a position too._"
    emoji = "🟢" if sig["direction"] == "LONG" else "🔴"
    day = sig.get("mode") == "day"
    tag = "⚡ DAY TRADE · " if day else ""
    block = (
        f"{sig['symbol']} {sig['direction']}\n"
        f"Entry: {_fmt(sig['entry_low'])} - {_fmt(sig['entry_high'])}\n"
        f"SL: {_fmt(sig['stop_loss'])}\n"
        f"TP1: {_fmt(sig['tp1'])}\n"
        f"TP2: {_fmt(sig['tp2'])}\n"
        f"R:R {sig['rr1']} / {sig['rr2']} | Risk {sig['risk_pct']}%"
    )
    reasons = "\n".join(f"• {r}" for r in sig.get("reasons", []))
    g = sig.get("grade") or grade(sig.get("confidence", 0))
    gtext = {"A": "A, strong setup", "B": "B, solid setup", "C": "C, weak setup: small size, or skip it"}[g]
    return (f"{emoji} *{head}{tag}{sig['symbol']} {sig['direction']}*  ·  {sig.get('timeframe', '')}\n"
            f"Confidence: *{sig['confidence']}/10*  ·  Grade *{gtext}*\n\n"
            f"```\n{block}\n```\n"
            f"*Why*\n{reasons}\n\n"
            f"*Cancel if:* {sig.get('invalidation', '-')}\n\n"
            + ("⏰ _Close it before the end of the day if TP/SL isn't hit. Midas will remind you._\n\n" if day else "")
            + (f"📡 _Data: {sig['source']}_\n" if sig.get("source") else "")
            + f"_Risk max 1-2% of your account per trade. Not financial advice._")


async def pick_best(reads: dict[str, dict], max_picks: int = 2) -> list[str]:
    """One quick Claude pass over all charts to choose which symbols deserve full research."""
    keep = ("price", "trend", "structure", "break_of_structure", "rsi14", "rsi_divergence", "macd_momentum",
            "last_candle_pattern", "bb_position", "bb_squeeze", "volatility", "volume_vs_avg",
            "nearest_support", "nearest_resistance", "price_vs_vwap", "atr14")
    summary = {s: {tf: {k: d.get(k) for k in keep if d.get(k) is not None}
                   for tf, d in r["timeframes"].items()} for s, r in reads.items()}
    btc = next((r["btc_context"] for r in reads.values() if r.get("btc_context")), None)
    if btc:
        summary["_BTC_CONTEXT_for_altcoins"] = btc
    resp = await client.messages.create(
        model=MODEL, max_tokens=300,
        system="You are a trader scanning charts. Pick symbols with the cleanest, highest-quality setups "
               "(clear trend alignment across timeframes, price near a key level, room to the next level, "
               "no divergence against the move, altcoins in line with BTC). Prefer quality over quantity. "
               f"Return ONLY a JSON list of up to {max_picks} symbol keys, or [] if nothing is clean.",
        messages=[{"role": "user", "content": json.dumps(summary)}])
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        picks = json.loads(text[text.index("["): text.rindex("]") + 1])
        return [p for p in picks if p in reads][:max_picks]
    except ValueError:
        return []


def position_size(sig: dict, balance: float | None, risk_pct: float = 1.0) -> str:
    """How much to buy so that hitting the stop loses only risk_pct of the account."""
    if not balance or sig.get("direction") not in ("LONG", "SHORT"):
        return ""
    entry = (sig["entry_low"] + sig["entry_high"]) / 2
    per_unit = abs(entry - sig["stop_loss"])
    if per_unit <= 0:
        return ""
    risk_usd = balance * risk_pct / 100
    units = risk_usd / per_unit
    value = units * entry
    base = sig["symbol"].split("/")[0]
    lines = [f"💰 *Position size* (account ${balance:,.0f}, risk {risk_pct:g}%)",
             f"Buy/sell *{units:,.6g} {base}* ≈ ${value:,.2f}",
             f"If SL hits you lose ≈ ${risk_usd:,.2f}. TP1 ≈ +${risk_usd * sig['rr1']:,.2f}, "
             f"TP2 ≈ +${risk_usd * sig['rr2']:,.2f}"]
    if value > balance:
        lines.append(f"⚠️ That's {value / balance:.1f}x your account, so it needs leverage. "
                     f"Without leverage, use your full balance at most, which means less than {risk_pct:g}% risk.")
    return "\n".join(lines)
