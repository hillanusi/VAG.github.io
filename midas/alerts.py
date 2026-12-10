"""Background price-alert checker. Runs every minute via the bot's job queue."""
import logging
import market, storage

log = logging.getLogger(__name__)


async def check(bot) -> None:
    alerts = storage.active_alerts()
    if not alerts:
        return
    try:
        px = await market.prices([a["coin_id"] for a in alerts])
    except market.MarketError as e:
        log.warning("alert check skipped: %s", e)
        return

    for a in alerts:
        price = (px.get(a["coin_id"]) or {}).get("usd")
        if price is None:
            continue
        msg = None
        if a["kind"] == "above" and price >= a["value"]:
            msg = f"🚀 *{a['coin_id']}* is above your target {market.fmt_usd(a['value'])}, now {market.fmt_usd(price)}"
            storage.deactivate_alert(a["id"])
        elif a["kind"] == "below" and price <= a["value"]:
            msg = f"📉 *{a['coin_id']}* dropped below {market.fmt_usd(a['value'])}, now {market.fmt_usd(price)}"
            storage.deactivate_alert(a["id"])
        elif a["kind"] == "move" and a["ref_price"]:
            change = (price - a["ref_price"]) / a["ref_price"] * 100
            if abs(change) >= a["value"]:
                msg = (f"⚡ *{a['coin_id']}* moved {market.fmt_pct(change)} "
                       f"({market.fmt_usd(a['ref_price'])} → {market.fmt_usd(price)})")
                storage.reset_move_ref(a["id"], price)  # keeps watching from the new price
        if msg:
            try:
                try:
                    await bot.send_message(a["chat_id"], msg, parse_mode="Markdown")
                except Exception:
                    await bot.send_message(a["chat_id"], msg)
            except Exception as e:  # user blocked bot, etc.
                log.warning("could not send alert %s: %s", a["id"], e)
