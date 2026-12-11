"""Midas: crypto research, alerts and portfolio tracking on Telegram.

Run:  python bot.py
"""
import asyncio
import datetime as dt
import logging
import os

from dotenv import load_dotenv
load_dotenv()

from telegram import InputFile, Update
from telegram.constants import ChatAction
from telegram.ext import (Application, CommandHandler, ContextTypes, MessageHandler, filters)

import alerts, autotrade, binance_live, brain, chart_image, charts, market, portfolio, screener, signals, storage, tracker, wallets, whales

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("midas")

HELP = """👑 *Midas*, your trading hunter

🎯 *Signals*
/signal: best trade on EVERYTHING (crypto + forex)
/crypto: best trade on the whole crypto market
/forex: best trade on forex, gold and silver
/signal btc · /signal gold: one coin or pair
Add *day* for a day trade: /crypto day · /signal eurusd day

🤖 */autotrade*: Midas trades by itself
/autotrade on · off · now · stats · log · rules · paper 150

🔌 */live*: Binance
/live on · off · panic (close everything NOW)

💬 *Anything else, just ask*: "price of SOL?", "why is BTC down?", "is PEPE a good buy?"

_Every trade has a stop loss and a grade (A strong, B solid, C weak). Not financial advice._"""


async def reply(update: Update, text: str):
    """Send Markdown, fall back to plain text if Telegram rejects the formatting."""
    for chunk in [text[i:i + 4000] for i in range(0, len(text), 4000)]:
        try:
            await update.effective_message.reply_text(chunk, parse_mode="Markdown",
                                                      disable_web_page_preview=True)
        except Exception:
            await update.effective_message.reply_text(chunk, disable_web_page_preview=True)


async def send(bot, chat_id: int, text: str):
    """Background message: Markdown, plain text if Telegram rejects the formatting."""
    try:
        await bot.send_message(chat_id, text, parse_mode="Markdown", disable_web_page_preview=True)
    except Exception:
        await bot.send_message(chat_id, text, disable_web_page_preview=True)


async def typing(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await ctx.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)


# ---------- research ----------
async def start(update: Update, ctx):
    await reply(update, HELP)


async def price(update: Update, ctx):
    if not ctx.args:
        return await reply(update, "Usage: /price btc eth sol")
    try:
        ids = [await market.resolve(a) for a in ctx.args[:10]]
        px = await market.prices(ids)
    except market.MarketError as e:
        return await reply(update, str(e))
    lines = [f"*{i}*: {market.fmt_usd(px.get(i, {}).get('usd'))}  {market.fmt_pct(px.get(i, {}).get('usd_24h_change'))}"
             for i in ids]
    await reply(update, "\n".join(lines))


async def market_cmd(update: Update, ctx):
    try:
        g, f, t = await market.global_market(), await market.fear_greed(), await market.trending()
    except market.MarketError as e:
        return await reply(update, str(e))
    trend = ", ".join(c["symbol"] for c in t[:7])
    await reply(update,
        f"🌍 *Crypto market*\n"
        f"Total cap: {market.fmt_usd(g['total_market_cap_usd'])} {market.fmt_pct(g['market_cap_change_24h_pct'])}\n"
        f"24h volume: {market.fmt_usd(g['volume_24h_usd'])}\n"
        f"BTC dominance: {g['btc_dominance_pct']:.1f}% · ETH: {g['eth_dominance_pct']:.1f}%\n"
        f"Fear & Greed: *{f['value']}* ({f['label']})\n"
        f"🔥 Trending: {trend}")


async def report(update: Update, ctx):
    if not ctx.args:
        return await reply(update, "Usage: /report sol")
    await typing(update, ctx)
    coin = " ".join(ctx.args)
    text = await brain.think(update.effective_user.id,
        f"Give me a full research report on {coin}: what it is, key numbers, 30-day trend, "
        f"tokenomics/supply, latest news, bull case, bear case, red flags, and your overall take. "
        f"Up to 400 words.")
    await reply(update, text)


async def chat(update: Update, ctx):
    """Any normal message → the analyst brain, with short conversation memory."""
    await typing(update, ctx)
    hist = ctx.chat_data.setdefault("history", [])
    q = update.effective_message.text
    try:
        answer = await brain.think(update.effective_user.id, q, hist[-8:])
    except Exception as e:
        log.exception("brain error")
        return await reply(update, f"Something went wrong on my side: {e}")
    hist += [{"role": "user", "content": q}, {"role": "assistant", "content": answer}]
    ctx.chat_data["history"] = hist[-8:]
    await reply(update, answer)


# ---------- portfolio ----------
async def add(update: Update, ctx):
    if len(ctx.args) < 2:
        return await reply(update, "Usage: /add btc 0.05 65000  (buy price optional, defaults to current price)")
    try:
        cid = await market.resolve(ctx.args[0])
        amount = float(ctx.args[1])
        buy = float(ctx.args[2]) if len(ctx.args) > 2 else (await market.prices([cid]))[cid]["usd"]
    except (ValueError, KeyError):
        return await reply(update, "Amount and price must be numbers, e.g. /add btc 0.05 65000")
    except market.MarketError as e:
        return await reply(update, str(e))
    storage.add_holding(update.effective_user.id, cid, amount, buy)
    await reply(update, f"✅ Added {amount:g} *{cid}* at {market.fmt_usd(buy)}")


async def remove(update: Update, ctx):
    if not ctx.args:
        return await reply(update, "Usage: /remove btc [amount]")
    try:
        cid = await market.resolve(ctx.args[0])
        amt = float(ctx.args[1]) if len(ctx.args) > 1 else None
    except (ValueError, market.MarketError) as e:
        return await reply(update, str(e))
    ok = storage.remove_holding(update.effective_user.id, cid, amt)
    await reply(update, f"✅ Updated {cid}" if ok else f"You don't hold {cid}.")


async def portfolio_cmd(update: Update, ctx):
    try:
        text = portfolio.render(await portfolio.snapshot(update.effective_user.id))
    except market.MarketError as e:
        text = str(e)
    saved = storage.get_wallets(update.effective_chat.id)
    if saved:
        total = 0.0
        for w in saved:
            total += (await wallets.lookup(w["address"])).get("total_usd", 0)
        text += f"\n\n👛 Saved wallets: *${total:,.2f}* (details: /wallets)"
    await reply(update, text)


# ---------- alerts ----------
async def alert(update: Update, ctx):
    a = ctx.args
    if len(a) != 3 or a[1].lower() not in ("above", "below", "move"):
        return await reply(update, "Usage:\n/alert btc above 100000\n/alert eth below 3000\n/alert sol move 5")
    try:
        cid = await market.resolve(a[0])
        value = float(a[2].replace(",", "").rstrip("%"))
        now = (await market.prices([cid]))[cid]["usd"]
    except (ValueError, KeyError):
        return await reply(update, "The last part must be a number.")
    except market.MarketError as e:
        return await reply(update, str(e))
    kind = a[1].lower()
    aid = storage.add_alert(update.effective_user.id, update.effective_chat.id, cid, kind, value, now)
    what = f"moves {value:g}%" if kind == "move" else f"goes {kind} {market.fmt_usd(value)}"
    await reply(update, f"🔔 Alert #{aid}: I'll ping you when *{cid}* {what} (now {market.fmt_usd(now)})")


async def list_alerts(update: Update, ctx):
    rows = storage.user_alerts(update.effective_user.id)
    if not rows:
        return await reply(update, "No active alerts. Try /alert btc above 100000")
    lines = [f"#{r['id']} {r['coin_id']} {r['kind']} "
             f"{str(r['value']) + '%' if r['kind'] == 'move' else market.fmt_usd(r['value'])}" for r in rows]
    await reply(update, "🔔 *Your alerts*\n" + "\n".join(lines))


async def del_alert(update: Update, ctx):
    try:
        ok = storage.delete_alert(update.effective_user.id, int(ctx.args[0]))
    except (IndexError, ValueError):
        return await reply(update, "Usage: /delalert 3")
    await reply(update, "🗑 Deleted." if ok else "No alert with that number.")


# ---------- daily brief ----------
async def brief(update: Update, ctx):
    arg = (ctx.args or ["now"])[0].lower()
    if arg == "off":
        storage.set_brief(update.effective_chat.id, None)
        return await reply(update, "Daily brief turned off.")
    if arg.isdigit() and 0 <= int(arg) <= 23:
        storage.set_brief(update.effective_chat.id, int(arg))
        return await reply(update, f"☀️ Daily brief set for {int(arg):02d}:00 UTC.")
    await typing(update, ctx)
    await reply(update, await brain.daily_brief(update.effective_user.id))


async def brief_job(ctx: ContextTypes.DEFAULT_TYPE):
    hour = dt.datetime.now(dt.timezone.utc).hour
    for chat_id in storage.briefs_at(hour):
        try:
            text = await brain.daily_brief(chat_id)  # in private chats chat_id == user_id
            await send(ctx.bot, chat_id, text)
        except Exception as e:
            log.warning("brief failed for %s: %s", chat_id, e)


async def alert_job(ctx: ContextTypes.DEFAULT_TYPE):
    await alerts.check(ctx.bot)



STREAK_LIMIT = int(os.getenv("STREAK_LIMIT", "3"))
STREAK_PAUSE_H = int(os.getenv("STREAK_PAUSE_HOURS", "12"))


async def guard(update: Update) -> bool:
    """Losing-streak guard: after STREAK_LIMIT losses in a row, pause new signals for a while."""
    chat = update.effective_chat.id
    st = storage.get_settings(chat)
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    streak, last = storage.losing_streak(chat)
    if streak >= STREAK_LIMIT and st["paused_until"] < last:      # new streak: start a pause
        storage.update_settings(chat, paused_until=last + STREAK_PAUSE_H * 3600)
        st = storage.get_settings(chat)
    if st["paused_until"] > now:
        until = dt.datetime.fromtimestamp(st["paused_until"], dt.timezone.utc).strftime("%H:%M UTC")
        await reply(update, f"🧊 *Cooling off.* {streak} losses in a row, so new signals are paused until {until}.\n"
                            f"Losing streaks happen to every trader. Taking a break stops revenge trading and "
                            f"lets the market reset.\nTo override: /resume")
        return False
    return True


async def deliver(update: Update, ctx, sig: dict):
    """Save the signal, send it with position size and a chart picture."""
    chat = update.effective_chat.id
    sid = storage.save_signal(chat, sig)
    st = storage.get_settings(chat)
    text = signals.render(sig, sid)
    size = signals.position_size(sig, st["balance"], st["risk_pct"] or 1.0)
    if size:
        text += "\n\n" + size
    elif sig.get("direction") in ("LONG", "SHORT"):
        text += "\n\n_Tip: /balance 500 and I'll tell you exactly how much to buy._"
    await reply(update, text)
    try:
        png = await chart_image.for_signal(sig)
        if png:
            await ctx.bot.send_photo(chat, InputFile(png, filename=f"signal_{sid}.png"),
                                     caption=f"#{sid} {sig['symbol']} {sig['direction']}: entry, SL and targets")
    except Exception as e:
        log.warning("chart image failed: %s", e)


# ---------- trade signals ----------
WATCHLIST = os.getenv("WATCHLIST", "BTC,ETH,SOL,XAUUSD,EURUSD").split(",")


def _split_day(args: list[str]) -> tuple[list[str], str]:
    """'day' anywhere in the arguments = day-trade mode."""
    rest = [a for a in args if a.lower() not in ("day", "intraday", "scalp")]
    return rest, "day" if len(rest) < len(args) else "swing"


async def crypto_cmd(update: Update, ctx):
    _, mode = _split_day(ctx.args or [])
    await _scan(update, ctx, mode=mode, args=["crypto"])


async def forex_cmd(update: Update, ctx):
    _, mode = _split_day(ctx.args or [])
    await _scan(update, ctx, mode=mode, args=["forex"])


async def signal_cmd(update: Update, ctx):
    args, mode = _split_day(ctx.args or [])
    if not args:                                    # no coin: hunt everything
        return await _scan(update, ctx, mode=mode, args=["everything"])
    if mode == "day":
        ctx.args = args
        return await day_cmd(update, ctx)
    if not await guard(update):
        return
    sym, note = args[0], " ".join(args[1:])
    disp = charts.parse_symbol(sym)["display"]
    await reply(update, f"🔎 Researching *{disp}*: charts (1D/4H/1H), news, X sentiment… ~1 min")
    await typing(update, ctx)
    sig = await signals.generate(sym, note, force=is_hunter(update))
    await deliver(update, ctx, sig)


async def day_cmd(update: Update, ctx):
    if not ctx.args:
        return await reply(update, "Usage: /day btc  ·  /day gold  ·  /day eurusd")
    if not await guard(update):
        return
    sym, note = ctx.args[0], " ".join(ctx.args[1:])
    disp = charts.parse_symbol(sym)["display"]
    await reply(update, f"⚡ Day-trade research on *{disp}*: 4H/1H/15M/5M charts, news calendar, X… ~1 min")
    await typing(update, ctx)
    sig = await signals.generate(sym, note, mode="day", force=is_hunter(update))
    await deliver(update, ctx, sig)


HUNT_TRIES = int(os.getenv("HUNT_TRIES", "5"))     # max coins researched in depth per hunt


def is_hunter(update: Update) -> bool:
    return bool(storage.get_settings(update.effective_chat.id)["hunter"])


async def hunter_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    arg = (ctx.args or [""])[0].lower()
    if arg in ("on", "off"):
        storage.update_settings(chat, hunter=int(arg == "on"))
    on = bool(storage.get_settings(chat)["hunter"])
    await reply(update, ("🐺 *Hunter mode ON*: Midas always hunts down a trade. /signal, /crypto and /forex screen "
                         "every market and keep researching until they find a valid one. Every trade still has a stop loss, R:R ≥ "
                         f"{signals.MIN_RR:g}, and a grade: A strong, B solid, C weak (the auto-trader risks less on "
                         "weak ones).\nTurn off: /hunter off" if on else
                         "🛡 *Hunter mode OFF*: Midas only gives a trade when the setup is clean, otherwise NO TRADE.\n"
                         "Turn on: /hunter on"))


async def dayscan(update: Update, ctx):
    await _scan(update, ctx, mode="day")


async def scan(update: Update, ctx):
    await _scan(update, ctx, mode="swing")


async def hunt(update: Update, ctx):
    await _scan(update, ctx, mode="swing", args=["all"])


async def dayhunt(update: Update, ctx):
    await _scan(update, ctx, mode="day", args=["all"])


async def watchlist_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    if ctx.args and ctx.args[0].lower() in ("reset", "clear", "default"):
        storage.set_watchlist(chat, None)
        return await reply(update, f"Watchlist reset to default: {', '.join(WATCHLIST)}")
    if ctx.args:
        syms = [a.upper() for a in ctx.args[:15]]
        storage.set_watchlist(chat, syms)
        return await reply(update, f"👀 Watchlist saved: {', '.join(syms)}\n/scan and /dayscan will use it.")
    cur = storage.get_watchlist(chat) or WATCHLIST
    await reply(update, f"👀 Your watchlist: {', '.join(cur)}\nChange it: /watchlist btc pepe wif gold\nReset: /watchlist reset")


async def _scan(update: Update, ctx, mode: str, args: list[str] | None = None):
    if not await guard(update):
        return
    args = ctx.args if args is None else args
    first = args[0].lower() if args else ""
    hunter = is_hunter(update)
    label = "day trades" if mode == "day" else "setups"
    notes: dict[str, str] = {}
    markets = {"all": ["crypto"], "market": ["crypto"], "any": ["crypto"], "crypto": ["crypto"],
               "forex": ["forex"], "everything": ["crypto", "forex"]}.get(first)
    if markets:
        what = " + ".join(markets)
        await reply(update, f"🐺 Hunting {what} for the best {'day trade' if mode == 'day' else 'trade'}: "
                            f"every market, longs and shorts… "
                            f"{'~3-5 min (forex data is slow on the free plan)' if 'forex' in markets else '~1-3 min'}")
        await typing(update, ctx)
        cands, n, problems = [], 0, []
        for mk in markets:
            try:
                c, k = await (screener.scan_market(mode, hunter=hunter) if mk == "crypto"
                              else screener.scan_forex(mode, hunter=hunter))
                cands += c; n += k
            except screener.ScreenError as e:
                problems.append(str(e))
        if problems:
            await reply(update, "⚠️ " + "\n⚠️ ".join(problems))
        cands.sort(key=lambda c: -c["score"])
        cands = cands[:8]
        if not cands:
            return await reply(update, f"⏸ Screened {n} markets: nothing clean right now. Waiting is a position too.")
        await reply(update, screener.render(cands, n))
        syms = [c["base"] for c in cands]
        notes = {c["base"]: screener.note(c) for c in cands}
    elif first in ("trending", "hot"):
        try:
            syms = [c["symbol"] for c in (await market.trending())[:7]]
        except market.MarketError as e:
            return await reply(update, str(e))
    elif first == "top":
        try:
            n = max(5, min(int(args[1]), 50)) if len(args) > 1 else 30
        except ValueError:
            n = 30
        try:
            syms = await market.top_coins(n)
        except market.MarketError as e:
            return await reply(update, str(e))
    else:
        syms = args or storage.get_watchlist(update.effective_chat.id) or WATCHLIST
    names = ", ".join(s.upper() for s in syms[:12]) + (f" +{len(syms) - 12} more" if len(syms) > 12 else "")
    if not notes:
        await reply(update, f"🛰 Scanning {len(syms)} markets for {label}: {names}\n"
                            f"{'This takes 1-3 min for a big scan…' if len(syms) > 10 else ''}")
    await typing(update, ctx)
    tfs = ("1h", "15m", "5m") if mode == "day" else ("1d", "4h", "1h")
    sem = asyncio.Semaphore(6)          # read several charts at once, but politely

    async def read(sym):
        async with sem:
            try:
                return sym, await charts.multi_timeframe(sym, tfs)
            except Exception as e:
                log.warning("scan skip %s: %s", sym, e)
                return sym, None

    results = await asyncio.gather(*(read(x) for x in syms))
    reads = {k: v for k, v in results if v}
    skipped = [k for k, v in results if not v]
    if skipped:
        await reply(update, f"_Skipped (no chart data): {', '.join(x.upper() for x in skipped[:15])}_")
    if not reads:
        return await reply(update, "Couldn't load any charts.")
    picks = await signals.pick_best(reads)
    if hunter:   # best picks first, then the rest by screener rank, until one gives a valid trade
        order = picks + [s for s in (list(notes) or list(reads)) if s in reads and s not in picks]
        return await _hunt_until_found(update, ctx, order[:HUNT_TRIES], notes, mode)
    if not picks:
        return await reply(update, "⏸ No clean setups right now. Patience pays. (Want a trade anyway? /hunter on)")
    for s in picks:
        sig = await signals.generate(s, notes.get(s, ""), mode=mode)
        await deliver(update, ctx, sig)


async def _hunt_until_found(update: Update, ctx, order: list[str], notes: dict, mode: str):
    misses = []
    for i, s in enumerate(order):
        await typing(update, ctx)
        sig = await signals.generate(s, notes.get(s, ""), mode=mode, force=True)
        if sig.get("direction") in ("LONG", "SHORT"):
            if misses:
                await reply(update, "🐺 Passed on: " + " · ".join(misses))
            return await deliver(update, ctx, sig)
        why = (sig.get("reasons") or ["no valid levels"])[0][:90]
        misses.append(f"{s.upper()} ({why})")
        if i + 1 < len(order):
            await reply(update, f"🔄 {s.upper()}: no valid trade ({why}). Hunting the next one: {order[i + 1].upper()}…")
    await reply(update, f"🐺 Researched {len(order)} coins and none had a valid stop/target with R:R ≥ "
                        f"{signals.MIN_RR:g} right now:\n" + "\n".join(f"• {m}" for m in misses) +
                        "\nTry /dayhunt (shorter moves) or again in an hour.")


async def list_signals(update: Update, ctx):
    rows = storage.open_signals(update.effective_chat.id)
    if not rows:
        return await reply(update, "No open signals. Try /signal btc")
    icon = {"pending": "⏳ waiting entry", "active": "▶️ live", "tp1": "✅ TP1 hit, SL at entry"}
    await reply(update, "🎯 *Open signals*\n" + "\n".join(
        f"#{r['id']} {'⚡' if r.get('mode') == 'day' else ''}{r['symbol']} {r['direction']}: {icon[r['status']]}" for r in rows))


async def stats_cmd(update: Update, ctx):
    await reply(update, tracker.stats(update.effective_chat.id))


# ---------- account: balance, risk, resume ----------
async def balance_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    if not ctx.args:
        st = storage.get_settings(chat)
        if st["balance"]:
            return await reply(update, f"💰 Account: ${st['balance']:,.2f} · risk per trade: {st['risk_pct']:g}%\n"
                                       f"Change: /balance 750 · /risk 1.5")
        return await reply(update, "Tell me your trading account size: /balance 500")
    try:
        bal = float(ctx.args[0].replace(",", "").replace("$", ""))
        assert bal > 0
    except (ValueError, AssertionError):
        return await reply(update, "Use a number, e.g. /balance 500")
    storage.update_settings(chat, balance=bal)
    st = storage.get_settings(chat)
    await reply(update, f"✅ Account set to ${bal:,.2f}. Each signal will size the trade so a stop loss costs "
                        f"only {st['risk_pct']:g}% (${bal * st['risk_pct'] / 100:,.2f}).")


async def risk_cmd(update: Update, ctx):
    try:
        r = float(ctx.args[0].replace("%", ""))
    except (IndexError, ValueError):
        return await reply(update, "Usage: /risk 1  (percent of your account per trade, 0.25 to 3)")
    r = max(0.25, min(r, 3.0))
    storage.update_settings(update.effective_chat.id, risk_pct=r)
    note = " Pros usually stay at 0.5-1%." if r > 2 else ""
    await reply(update, f"✅ Risk per trade: {r:g}%.{note}")


async def resume_cmd(update: Update, ctx):
    storage.update_settings(update.effective_chat.id,
                            paused_until=int(dt.datetime.now(dt.timezone.utc).timestamp()))
    await reply(update, "▶️ Signals resumed. Keep the size small for the next few trades.")


# ---------- wallets ----------
async def wallet_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    if not ctx.args:
        return await reply(update, "Usage: /wallet <address>  ·  /wallet add <address> main  ·  /wallet remove main\n"
                                   "Public addresses only. Never share your seed phrase or private key with anyone.")
    if ctx.args[0].lower() == "add" and len(ctx.args) >= 2:
        addr = ctx.args[1]
        if not wallets.chain_of(addr):
            return await reply(update, "That doesn't look like a BTC, ETH or SOL address.")
        storage.add_wallet(chat, addr, ctx.args[2] if len(ctx.args) > 2 else None)
        return await reply(update, f"✅ Wallet saved. /wallets shows all of them, and /portfolio includes them.")
    if ctx.args[0].lower() == "remove" and len(ctx.args) >= 2:
        ok = storage.remove_wallet(chat, ctx.args[1])
        return await reply(update, "🗑 Removed." if ok else "No saved wallet with that address or name.")
    await typing(update, ctx)
    await reply(update, wallets.render(await wallets.lookup(ctx.args[0])))


async def wallets_cmd(update: Update, ctx):
    rows = storage.get_wallets(update.effective_chat.id)
    if not rows:
        return await reply(update, "No saved wallets. /wallet add <address> main")
    await typing(update, ctx)
    total, parts = 0.0, []
    for w in rows:
        res = await wallets.lookup(w["address"])
        total += res.get("total_usd", 0)
        parts.append(wallets.render(res, w["label"]))
    await reply(update, "\n\n".join(parts) + f"\n\n*All wallets: ${total:,.2f}*")


# ---------- auto-trader (paper) ----------
async def paper_cmd(update: Update, ctx):
    try:
        start = float(ctx.args[0].replace("$", "").replace(",", "")) if ctx.args else 150.0
        assert 10 <= start <= 1_000_000
    except (ValueError, AssertionError):
        return await reply(update, "Usage: /autotrade paper 150  (start balance of the pretend account)")
    acc = autotrade.reset_account(update.effective_chat.id, start)
    await reply(update, f"🧪 Paper account ready: *${start:,.2f}* (pretend money, real prices and fees).\n"
                        f"⚠️ It is OFF until you send /autotrade on. Rules: /autotrade rules\n\n" + autotrade.stats_text(acc))


async def autotrade_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    arg = (ctx.args or ["status"])[0].lower()
    if arg == "paper":
        ctx.args = ctx.args[1:]
        return await paper_cmd(update, ctx)
    acc = autotrade.get_account(chat)
    if not acc:
        return await reply(update, "First create the pretend account: /autotrade paper 150")
    if arg in ("stats", "status"):
        return await reply(update, autotrade.stats_text(acc))
    if arg == "log":
        return await reply(update, autotrade.log_text(chat))
    if arg == "rules":
        ctx.args = ctx.args[1:]
        return await autorules_cmd(update, ctx)
    if arg == "on":
        if acc["stopped"]:
            return await reply(update, "🛑 This account was stopped by the safety breaker. Start fresh with /autotrade paper 150")
        autotrade.update_account(chat, enabled=1)
        return await reply(update, f"🤖 Auto-trader *ON* (paper). I'll scan every {autotrade.scan_every_h(acc):g}h and "
                                   f"trade only when a setup passes every safety rule. You'll get a message for "
                                   f"every trade. Run a cycle right now: /autotrade now")
    if arg == "off":
        autotrade.update_account(chat, enabled=0)
        return await reply(update, "⚪ Auto-trader OFF. Open paper trades keep being tracked until they close.")
    if arg == "now":
        await reply(update, "🤖 Running one auto-trade cycle: scanning, researching, risk checks… ~1-2 min")
        await typing(update, ctx)
        await auto_cycle(ctx.bot, acc, verbose=True)
        return
    await reply(update, "Options: /autotrade on · off · now · stats · log · rules · paper 150")


async def autostats_cmd(update: Update, ctx):
    acc = autotrade.get_account(update.effective_chat.id)
    await reply(update, autotrade.stats_text(acc) if acc else "No paper account yet: /autotrade paper 150")


RULES = {"risk": ("risk_pct", 0.25, 2.0), "dailystop": ("daily_loss_pct", 1, 10), "maxtrades": ("max_trades_day", 1, 10),
         "maxopen": ("max_open", 1, 5), "minconf": ("min_conf", 5, 9), "leverage": ("max_leverage", 1, 5),
         "unlock": ("unlock_balance", 50, 1_000_000), "target": ("target_usd", 0, 100_000)}


async def autorules_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    acc = autotrade.get_account(chat)
    if not acc:
        return await reply(update, "No paper account yet: /autotrade paper 150")
    if len(ctx.args) == 2 and ctx.args[0].lower() in RULES:
        field, lo, hi = RULES[ctx.args[0].lower()]
        try:
            v = max(lo, min(float(ctx.args[1].replace("$", "").replace("%", "")), hi))
        except ValueError:
            return await reply(update, "Use a number, e.g. /autotrade rules risk 1")
        autotrade.update_account(chat, **{field: v})
        return await reply(update, f"✅ {ctx.args[0]} set to {v:g} (allowed {lo:g}-{hi:g}).")
    await reply(update, autotrade.stats_text(acc) + "\n\n*Change a rule:* /autotrade rules risk 1\n"
                "risk 1 (% per trade) · dailystop 3 (%) · maxtrades 3 · maxopen 2\n"
                "minconf 6 · leverage 2 (max 5) · unlock 500 ($) · target 5 ($/day, only after unlock)\n"
                "Hunter mode (always find a trade): /hunter on · /hunter off")


async def auto_cycle(bot, acc: dict, verbose: bool = False):
    chat = acc["chat_id"]
    try:
        status, sig, sid, size = await autotrade.run_once(acc)
    except Exception as e:
        log.exception("auto cycle failed")
        status, sig, sid, size = f"🤖 Cycle error: {e}", None, None, None
    autotrade.update_account(chat, last_scan=int(dt.datetime.now(dt.timezone.utc).timestamp()))
    autotrade.log_cycle(chat, status, bool(sid))
    if size and size.get("risk_factor", 1) < 1:
        status += (f"\n⚖️ Risk scaled to {size['risk_factor'] * 100:.0f}% of normal "
                   f"(confidence {sig.get('confidence')}/10" + (", correlated with an open trade)" if size.get("correlated") else ")"))
    if sid and sig and autotrade.is_live(autotrade.get_account(chat)):
        text = (f"🔌 *Auto-trader: Binance {binance_live.env_label()}* (risk ${size['risk_usd']:.2f}, "
                f"size ≈ ${size['notional']:,.2f}, {size['leverage']:g}x)\n{status}\n\n" + signals.render(sig, sid))
        await send(bot, chat, text)
    elif sid and sig:
        text = (f"🤖 *Auto-trader opened a PAPER trade* (risk ${size['risk_usd']:.2f}, "
                f"size {size['qty']:.6g} ≈ ${size['notional']:,.2f}, {size['leverage']:g}x)\n{status}\n\n"
                + signals.render(sig, sid))
        await send(bot, chat, text)
        try:
            png = await chart_image.for_signal(sig)
            if png:
                await bot.send_photo(chat, InputFile(png, filename=f"auto_{sid}.png"))
        except Exception as e:
            log.warning("auto chart failed: %s", e)
    elif verbose:
        await bot.send_message(chat, status)


async def autotrade_job(ctx: ContextTypes.DEFAULT_TYPE):
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    for acc in autotrade.enabled_accounts():
        if now - (acc["last_scan"] or 0) >= autotrade.scan_every_h(acc) * 3600 - 60:
            await auto_cycle(ctx.bot, acc)
        if dt.datetime.now(dt.timezone.utc).hour >= 20:          # once a day, in the evening (UTC)
            text = autotrade.daily_summary(autotrade.get_account(acc["chat_id"]))
            if text:
                try:
                    await send(ctx.bot, acc["chat_id"], text)
                except Exception as e:
                    log.warning("daily summary failed: %s", e)


async def autolog_cmd(update: Update, ctx):
    await reply(update, autotrade.log_text(update.effective_chat.id))


# ---------- Binance live ----------
async def live_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    arg = (ctx.args or ["status"])[0].lower()
    if arg == "panic":
        return await panic_cmd(update, ctx)
    if not binance_live.enabled():
        return await reply(update, "🔌 Binance isn't connected yet. Add BINANCE_API_KEY and BINANCE_API_SECRET in "
                                   "Railway Variables (and BINANCE_DEMO=1 for demo), then /live again.")
    if arg == "on":
        if not binance_live.DEMO and (len(ctx.args) < 2 or ctx.args[1] != "CONFIRM"):
            return await reply(update, "⚠️ This is *REAL MONEY* mode (BINANCE_DEMO=0).\n"
                                       "Midas will open real Futures trades with your rules (/autotrade rules).\n"
                                       "If you're sure, send: /live on CONFIRM")
        try:
            await binance_live.prepare_account()
            bal = await binance_live.balance()
        except binance_live.LiveError as e:
            return await reply(update, f"🔌 Couldn't connect: {e}")
        if bal < 20:
            return await reply(update, f"Futures USDT balance is ${bal:,.2f}. Move at least $20 USDT to your "
                                       f"USDⓈ-M Futures wallet first.")
        acc = autotrade.get_account(chat) or autotrade.reset_account(chat, bal)
        autotrade.update_account(chat, exchange=1, start_balance=bal, balance=bal, peak=bal, stopped=0,
                                 paused_until=0, unlocked_notified=0,
                                 unlock_balance=autotrade._round10(bal * autotrade.UNLOCK_X))
        return await reply(update, f"🔌 *Auto-trader now uses Binance {binance_live.env_label()}*\n"
                                   f"Balance: ${bal:,.2f} · goals: ${autotrade._round10(bal * autotrade.GOAL_X):,.0f} "
                                   f"then ${autotrade._round10(bal * autotrade.UNLOCK_X):,.0f}\n"
                                   f"Rules: /autotrade rules · Start it: /autotrade on · Emergency: /panic")
    if arg == "off":
        autotrade.update_account(chat, exchange=0)
        return await reply(update, "🧪 Back to PAPER mode. Live trades that are still open stay protected by "
                                   "their stop loss on Binance, and I keep watching them until they close.")
    await typing(update, ctx)
    await reply(update, await binance_live.status_text(chat))


async def panic_cmd(update: Update, ctx):
    chat = update.effective_chat.id
    if autotrade.get_account(chat):
        autotrade.update_account(chat, enabled=0)
    if not binance_live.enabled():
        return await reply(update, "Auto-trader OFF. (Binance isn't connected, so there's nothing to close.)")
    await reply(update, "🛑 Closing all Midas positions and cancelling orders…")
    msg = await binance_live.panic(chat)
    acc = autotrade.get_account(chat)
    if acc and autotrade.is_live(acc):
        try:
            autotrade.apply_balance(acc, await binance_live.balance())
        except binance_live.LiveError:
            pass
    await reply(update, msg + "\nAuto-trader is OFF. Turn it back on with /autotrade on")


async def live_job(ctx: ContextTypes.DEFAULT_TYPE):
    if not binance_live.enabled():
        return
    try:
        events = await binance_live.watch()
    except Exception as e:
        log.warning("live watch failed: %s", e)
        return
    for chat_id, msg, closed in events:
        try:
            if closed is not None:
                text = await autotrade.settle_live(closed)
                msg = (msg + "\n" + text) if msg and text else (msg or text)
            if msg:
                await ctx.bot.send_message(chat_id, msg)
        except Exception as e:
            log.warning("live notify failed: %s", e)


# ---------- whales ----------
async def whales_cmd(update: Update, ctx):
    if not ctx.args:
        return await reply(update, "Usage: /whales pepe  ·  /whales btc")
    await typing(update, ctx)
    await reply(update, whales.render(await whales.get(ctx.args[0])))


async def whalealert_cmd(update: Update, ctx):
    if len(ctx.args) < 1:
        return await reply(update, "Usage: /whalealert pepe 10000  (coin, minimum trade in $)")
    try:
        min_usd = float(ctx.args[1].replace(",", "").replace("$", "")) if len(ctx.args) > 1 else 50000
        sym = await charts.resolve(charts.parse_symbol(ctx.args[0]))
    except ValueError:
        return await reply(update, "The amount must be a number, e.g. /whalealert pepe 10000")
    except charts.ChartError as e:
        return await reply(update, str(e))
    wid = storage.add_whale_watch(update.effective_chat.id, sym["base"], min_usd)
    await reply(update, f"🐋 Whale alert #{wid}: I'll ping you on every *{sym['display']}* trade over ${min_usd:,.0f}\n"
                        f"📡 _{charts.source_label(sym)}_")


async def whalealerts_cmd(update: Update, ctx):
    rows = storage.whale_watches(update.effective_chat.id)
    if not rows:
        return await reply(update, "No whale alerts. Try /whalealert pepe 10000")
    await reply(update, "🐋 *Whale alerts*\n" + "\n".join(f"#{r['id']} {r['coin']} over ${r['min_usd']:,.0f}" for r in rows))


async def delwhale_cmd(update: Update, ctx):
    try:
        ok = storage.delete_whale_watch(update.effective_chat.id, int(ctx.args[0]))
    except (IndexError, ValueError):
        return await reply(update, "Usage: /delwhale 2")
    await reply(update, "🗑 Deleted." if ok else "No whale alert with that number.")


async def whale_job(ctx: ContextTypes.DEFAULT_TYPE):
    for w in storage.whale_watches():
        try:
            big, newest, disp = await whales.new_big_trades(w["coin"], w["min_usd"], w["last_ts"])
        except Exception as e:
            log.warning("whale watch %s failed: %s", w["id"], e)
            continue
        storage.update_whale_watch(w["id"], max(newest, w["last_ts"]))
        if not big:
            continue
        buys = sum(t["usd"] for t in big if t["side"] == "buy")
        sells = sum(t["usd"] for t in big if t["side"] == "sell")
        lines = [f"🐋 *{disp}*: {len(big)} whale trade(s)  ·  buys ${buys:,.0f} / sells ${sells:,.0f}"]
        for t in big[-6:]:
            who = f" `{t['wallet'][:6]}…{t['wallet'][-4:]}`" if t.get("wallet") else ""
            lines.append(f"{'🟢 BUY' if t['side'] == 'buy' else '🔴 SELL'} ${t['usd']:,.0f}{who}")
        try:
            await send(ctx.bot, w["chat_id"], "\n".join(lines))
        except Exception as e:
            log.warning("whale notify failed: %s", e)


# ---------- weekly report ----------
async def build_weekly(chat_id: int) -> str:
    outlook = await brain.weekly_outlook(chat_id)
    return f"📅 *Midas weekly report*\n\n*Your signals this week*\n{tracker.weekly_stats(chat_id)}\n\n{outlook}"


async def weekly_cmd(update: Update, ctx):
    arg = (ctx.args or ["now"])[0].lower()
    if arg == "on":
        storage.set_weekly(update.effective_chat.id, True)
        return await reply(update, "📅 Weekly report on: every Sunday at 18:00 UTC.")
    if arg == "off":
        storage.set_weekly(update.effective_chat.id, False)
        return await reply(update, "Weekly report off.")
    await reply(update, "📅 Writing your weekly report… ~1 min")
    await typing(update, ctx)
    await reply(update, await build_weekly(update.effective_chat.id))


async def weekly_job(ctx: ContextTypes.DEFAULT_TYPE):
    now = dt.datetime.now(dt.timezone.utc)
    if now.weekday() != 6 or now.hour != 18:   # Sunday 18:00 UTC
        return
    for chat_id in storage.weekly_chats():
        try:
            await send(ctx.bot, chat_id, await build_weekly(chat_id))
        except Exception as e:
            log.warning("weekly failed for %s: %s", chat_id, e)


async def tracker_job(ctx: ContextTypes.DEFAULT_TYPE):
    await tracker.check(ctx.bot)


async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    log.error("handler error", exc_info=ctx.error)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("⚠️ Something went wrong, please try again.")


MENU = [("signal", "Best trade on everything (crypto + forex)"),
        ("crypto", "Best trade on the whole crypto market"),
        ("forex", "Best trade on forex, gold and silver"),
        ("autotrade", "Auto-trader: on · off · now · stats · log · rules"),
        ("live", "Binance: on · off · panic"),
        ("help", "How to use Midas")]


async def set_menu(app):
    """The '/' menu in Telegram shows only the main commands (old ones still work if typed)."""
    from telegram import BotCommand
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in MENU])
    except Exception as e:
        log.warning("set menu failed: %s", e)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in your .env file")
    storage.init()
    autotrade.init()
    app = Application.builder().token(token).concurrent_updates(True).post_init(set_menu).build()

    for name, fn in [("start", start), ("help", start), ("price", price), ("market", market_cmd),
                     ("report", report), ("add", add), ("remove", remove),
                     ("portfolio", portfolio_cmd), ("alert", alert), ("alerts", list_alerts),
                     ("delalert", del_alert), ("brief", brief),
                     ("signal", signal_cmd), ("scan", scan), ("signals", list_signals),
                     ("stats", stats_cmd), ("day", day_cmd), ("dayscan", dayscan),
                     ("hunt", hunt), ("dayhunt", dayhunt), ("hunter", hunter_cmd),
                     ("crypto", crypto_cmd), ("forex", forex_cmd),
                     ("watchlist", watchlist_cmd), ("whales", whales_cmd), ("whalealert", whalealert_cmd),
                     ("whalealerts", whalealerts_cmd), ("delwhale", delwhale_cmd), ("weekly", weekly_cmd),
                     ("balance", balance_cmd), ("risk", risk_cmd), ("resume", resume_cmd),
                     ("wallet", wallet_cmd), ("wallets", wallets_cmd), ("paper", paper_cmd),
                     ("autotrade", autotrade_cmd), ("autostats", autostats_cmd), ("autolog", autolog_cmd), ("autorules", autorules_cmd),
                     ("live", live_cmd), ("panic", panic_cmd)]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))
    app.add_error_handler(on_error)

    jq = app.job_queue
    jq.run_repeating(alert_job, interval=int(os.getenv("ALERT_INTERVAL", "60")), first=10)
    now = dt.datetime.now(dt.timezone.utc)
    next_hour = (now + dt.timedelta(hours=1)).replace(minute=0, second=5, microsecond=0)
    jq.run_repeating(brief_job, interval=3600, first=next_hour)
    jq.run_repeating(tracker_job, interval=int(os.getenv("TRACKER_INTERVAL", "300")), first=30)
    jq.run_repeating(whale_job, interval=int(os.getenv("WHALE_INTERVAL", "120")), first=45)
    jq.run_repeating(weekly_job, interval=3600, first=next_hour)
    jq.run_repeating(autotrade_job, interval=900, first=120)    # checks every 15 min, trades every few hours
    jq.run_repeating(live_job, interval=int(os.getenv("LIVE_WATCH_SECONDS", "20")), first=15)   # watches live orders/positions

    log.info("Midas is running 👑")
    app.run_polling()


if __name__ == "__main__":
    main()
