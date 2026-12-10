#!/usr/bin/env python3
"""Mad: an AI café consultant who has to earn his living.

Commands (run `python mad.py -h` for details):
  new CLIENT            start a new customer conversation
  chat CLIENT           talk to a customer: paste their messages, get Mad's replies
  say CLIENT "text"     one customer message, one reply (for scripts)
  note CLIENT "text"    private note from you that Mad sees on his next turn
  approve CLIENT AMOUNT confirm a payment arrived; Mad starts the work
  deliver CLIENT        Mad produces the paid work (report + delivery message)
  followup CLIENT       Mad writes a follow-up message
  lead                  paste a public post; Mad judges it and drafts a helpful reply
  status                every Mad, his money, and every customer
  expense AMOUNT "why"  record a cost for a Mad
  check                 run the daily life check (splits and deaths)
  reborn                start a new Mad after all have died

Money note: Mad never touches money. Customers pay YOU (Payoneer, crypto or by email).
The ledger only tracks which Mad earned what, so it knows when to split or die.
"""

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import anthropic

import prompts

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CLIENTS = DATA / "clients"
DELIVERIES = ROOT / "deliveries"
LEDGER = DATA / "ledger.json"

MODEL = "claude-opus-5-5"
# Approximate prices (USD per million tokens) used to charge Mad for his own thinking.
PRICE_IN, PRICE_OUT, PRICE_CACHE_READ, PRICE_CACHE_WRITE = 4.00, 20.00, 0.20, 5.00
PRICE_PER_SEARCH = 0.01

_client = None


# ---------------------------------------------------------------- storage

def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def load_config():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def slug(text):
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    if not s:
        sys.exit("Client id must contain letters or numbers.")
    return s


def client_path(cid):
    return CLIENTS / f"{slug(cid)}.json"


def load_client(cid):
    p = client_path(cid)
    if not p.exists():
        sys.exit(f"No customer called '{cid}'. Start one with: python mad.py new {cid}")
    return read_json(p, None)


def save_client(c):
    c["updated"] = now()
    write_json(client_path(c["id"]), c)


# ---------------------------------------------------------------- ledger: life, splitting, death

def load_ledger():
    led = read_json(LEDGER, None)
    if led is None:
        led = {"mads": [], "treasury": 0.0, "events": []}
        born(led, None, "Café consulting (all kinds)", 40.0, "first life, seeded with $40")
        write_json(LEDGER, led)
    return led


def born(led, parent, specialty, balance, why):
    mid = f"MAD-{len(led['mads']) + 1}"
    led["mads"].append({
        "id": mid, "parent": parent, "specialty": specialty, "balance": round(balance, 2),
        "earned": 0.0, "spent": 0.0, "alive": True, "born": now(), "last_income": now(), "died": None,
    })
    event(led, f"{mid} was born ({specialty}) with ${balance:.2f}: {why}")
    return mid


def event(led, text):
    led["events"].append({"time": now(), "text": text})
    print(f"  · {text}")


def get_mad(led, mid):
    for m in led["mads"]:
        if m["id"] == mid:
            return m
    sys.exit(f"No Mad called {mid}.")


def alive(led):
    return [m for m in led["mads"] if m["alive"]]


def kill(led, m, cause):
    m["alive"] = False
    m["died"] = now()
    if m["balance"] > 0:
        led["treasury"] = round(led["treasury"] + m["balance"], 2)
        m["balance"] = 0.0
    event(led, f"☠ {m['id']} died: {cause}. Lifetime earnings ${m['earned']:.2f}.")


def maybe_split(led, cfg, m):
    split_at, split_into = cfg["rules"]["split_at_usd"], cfg["rules"]["split_into_usd"]
    used = {x["specialty"] for x in led["mads"]}
    while m["alive"] and m["balance"] >= split_at:
        m["balance"] = round(m["balance"] - split_into, 2)
        spec = next((s for s in cfg["specialties_for_new_mads"] if s not in used), m["specialty"])
        used.add(spec)
        born(led, m["id"], spec, split_into, f"{m['id']} reached ${split_at} and split")


def credit(led, cfg, mid, amount, why):
    m = get_mad(led, mid)
    m["balance"] = round(m["balance"] + amount, 2)
    m["earned"] = round(m["earned"] + amount, 2)
    m["last_income"] = now()
    event(led, f"{mid} earned ${amount:.2f} ({why}). Balance ${m['balance']:.2f}")
    maybe_split(led, cfg, m)


def debit(led, mid, amount, why):
    m = get_mad(led, mid)
    m["balance"] = round(m["balance"] - amount, 2)
    m["spent"] = round(m["spent"] + amount, 4)
    if amount >= 0.01:
        print(f"  · {mid} paid ${amount:.3f} for {why}. Balance ${m['balance']:.2f}")
    if m["balance"] <= 0 and m["alive"]:
        kill(led, m, "he ran out of money")


def life_check(led, cfg):
    limit = cfg["rules"]["days_without_income_before_death"]
    for m in alive(led):
        idle = (dt.datetime.now() - dt.datetime.fromisoformat(m["last_income"])).days
        if idle >= limit:
            kill(led, m, f"no income for {idle} days")
        else:
            maybe_split(led, cfg, m)


def require_alive(led, mid):
    m = get_mad(led, mid)
    if not m["alive"]:
        sys.exit(f"{mid} is dead. Reassign the customer with: python mad.py new CLIENT --mad <living Mad>, "
                 f"or start over with: python mad.py reborn")
    return m


# ---------------------------------------------------------------- talking to Claude

def api():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def cost_of(usage):
    if usage is None:
        return 0.0
    c = (usage.input_tokens * PRICE_IN + usage.output_tokens * PRICE_OUT
         + (usage.cache_read_input_tokens or 0) * PRICE_CACHE_READ
         + (usage.cache_creation_input_tokens or 0) * PRICE_CACHE_WRITE) / 1_000_000
    stu = getattr(usage, "server_tool_use", None)
    if stu is not None and getattr(stu, "web_search_requests", None):
        c += stu.web_search_requests * PRICE_PER_SEARCH
    return c


def think(system, messages, *, schema=None, effort="medium", tools=None, max_tokens=16000, stream=False):
    """One request to Claude. Returns (content_blocks_as_dicts, text, cost_usd)."""
    output_config = {"effort": effort}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    kwargs = dict(
        model=MODEL, max_tokens=max_tokens, system=system, messages=list(messages),
        output_config=output_config, cache_control={"type": "ephemeral"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    )
    if tools:
        kwargs["tools"] = tools

    blocks, total = [], 0.0
    for _ in range(6):  # server tools (web search) may pause a long turn; resume it
        try:
            if stream:
                with api().beta.messages.stream(**kwargs) as s:
                    resp = s.get_final_message()
            else:
                resp = api().beta.messages.create(**kwargs)
        except anthropic.AuthenticationError:
            sys.exit("Claude rejected the credentials. Run `ant auth login` or set ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            sys.exit("Claude is rate-limiting us. Wait a minute and try again.")
        except anthropic.APIConnectionError:
            sys.exit("Could not reach Claude. Check the internet connection.")
        except anthropic.APIStatusError as e:
            sys.exit(f"Claude API error {e.status_code}: {e.message}")

        total += cost_of(resp.usage)
        new = [b.to_dict() for b in resp.content]
        blocks += new
        if resp.stop_reason == "refusal":
            sys.exit("Claude declined this request. Rephrase it or handle this customer yourself.")
        if resp.stop_reason == "pause_turn":
            kwargs["messages"] = kwargs["messages"] + [{"role": "assistant", "content": new}]
            continue
        if resp.stop_reason == "max_tokens":
            print("  ! The answer hit the length limit and may be cut short.")
        break

    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    return blocks, text, total


# ---------------------------------------------------------------- the sales conversation

def sales_turn(c, cfg, led, customer_text=None):
    """Feed owner notes and/or a customer message to Mad; store and print his reply."""
    m = require_alive(led, c["mad"])
    content = [{"type": "text", "text": f"[Owner note, the customer cannot see this] {n}"}
               for n in c.pop("pending_notes", [])]
    if customer_text:
        content.append({"type": "text", "text": f"Customer message:\n{customer_text}"})
        c["transcript"].append({"from": "customer", "time": now(), "text": customer_text})
    if not content:
        sys.exit("Nothing to send.")
    c["messages"].append({"role": "user", "content": content})

    system = prompts.sales_system(cfg) + f"\n## You\nYou are {m['id']}, specialised in: {m['specialty']}.\n"
    blocks, text, cost = think(system, c["messages"], schema=prompts.SALES_SCHEMA, effort="medium")
    c["messages"].append({"role": "assistant", "content": blocks})
    debit(led, m["id"], cost, "thinking")

    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        sys.exit("Mad's answer was not readable. Run the command again.")
    for k in ("stage", "package_id", "customer_name", "customer_language"):
        if out.get(k):
            c[k] = out[k]
    if out.get("agreed_price_usd"):
        c["price"] = out["agreed_price_usd"]
    c["transcript"].append({"from": "mad", "time": now(), "text": out["reply"]})

    print("\n" + "─" * 60 + "\nSEND THIS TO THE CUSTOMER:\n" + "─" * 60)
    print(out["reply"])
    print("─" * 60)
    print(f"[for you] stage: {out['stage']} | package: {out['package_id'] or '-'} | "
          f"price: ${out['agreed_price_usd'] or 0:g}\n[for you] {out['owner_summary']}")
    if out["needs_owner"]:
        print("[for you] ⚠ Mad needs you to act on this one.")
    return out


# ---------------------------------------------------------------- commands

def cmd_new(a, cfg, led):
    p = client_path(a.client)
    if p.exists() and not a.mad:
        sys.exit(f"'{a.client}' already exists. Use: python mad.py chat {a.client}")
    living = alive(led)
    if not living:
        sys.exit("Every Mad is dead. Start a new life with: python mad.py reborn")
    if a.mad:
        mid = require_alive(led, a.mad)["id"]
    else:  # give the customer to the living Mad with the fewest customers
        counts = {m["id"]: 0 for m in living}
        for f in CLIENTS.glob("*.json"):
            mid0 = read_json(f, {}).get("mad")
            if mid0 in counts:
                counts[mid0] += 1
        mid = min(counts, key=counts.get)
    old = read_json(p, None)
    c = old or {"id": slug(a.client), "created": now(), "stage": "discovering", "package_id": "", "price": 0,
                "customer_name": "", "customer_language": "", "messages": [], "transcript": [],
                "pending_notes": [], "payments": [], "deliveries": []}
    c["mad"] = mid
    save_client(c)
    print(f"Customer '{c['id']}' is now handled by {mid} ({get_mad(led, mid)['specialty']}).")
    print(f"Next: python mad.py chat {c['id']}")


def read_block(prompt):
    print(prompt + " (paste, then press Enter on an empty line; /note TEXT for a private note; /quit to stop)")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not lines and line.strip() in ("/quit", "/q"):
            return None
        if not lines and line.startswith("/note "):
            return ("note", line[6:].strip())
        if line.strip() == "" and lines:
            break
        lines.append(line)
    return "\n".join(lines).strip()


def cmd_chat(a, cfg, led):
    c = load_client(a.client)
    print(f"Talking to '{c['id']}' as {c['mad']}. Stage: {c['stage']}.")
    while True:
        got = read_block("\nCustomer says:")
        if got is None:
            break
        if isinstance(got, tuple):
            c.setdefault("pending_notes", []).append(got[1])
            save_client(c)
            print("Note saved. Mad will see it with the next message.")
            continue
        if not got:
            continue
        sales_turn(c, cfg, led, got)
        save_client(c)
        write_json(LEDGER, led)


def cmd_say(a, cfg, led):
    c = load_client(a.client)
    sales_turn(c, cfg, led, a.text)
    save_client(c)


def cmd_note(a, cfg, led):
    c = load_client(a.client)
    c.setdefault("pending_notes", []).append(a.text)
    save_client(c)
    print("Note saved. Mad will see it with the next customer message.")


def cmd_approve(a, cfg, led):
    c = load_client(a.client)
    if a.package:
        c["package_id"] = a.package
    c["payments"].append({"time": now(), "amount": a.amount, "method": a.method, "package": c["package_id"]})
    c["stage"] = "collecting_info"
    credit(led, cfg, c["mad"], a.amount, f"payment from {c['id']} via {a.method}")
    c.setdefault("pending_notes", []).append(
        f"Payment of ${a.amount:g} for package '{c['package_id']}' is CONFIRMED by the owner. Thank the customer, "
        f"confirm what happens next and when, and ask for any information still missing for the work.")
    write_json(LEDGER, led)
    if get_mad(led, c["mad"])["alive"]:
        sales_turn(c, cfg, led)
    save_client(c)


def package_for(cfg, pid):
    for p in cfg["packages"]:
        if p["id"] == pid:
            return p
    return None


def cmd_deliver(a, cfg, led):
    c = load_client(a.client)
    m = require_alive(led, c["mad"])
    if a.package:
        c["package_id"] = a.package
    if not c["payments"] and not a.force:
        sys.exit("No payment recorded for this customer. Approve the payment first, or add --force.")
    pkg = package_for(cfg, c["package_id"])
    if not pkg:
        sys.exit(f"Unknown package '{c['package_id']}'. Pass --package with one of: "
                 + ", ".join(p["id"] for p in cfg["packages"]))
    convo = "\n\n".join(f"{t['from'].upper()}: {t['text']}" for t in c["transcript"])
    brief = (f"Package: {pkg['name']} (${c.get('price') or pkg['price_usd']})\nWhat it includes: {pkg['summary']}\n"
             f"Customer language: {c.get('customer_language') or 'same as the conversation'}\n"
             f"Today's date: {dt.date.today().isoformat()}\n\n"
             f"Full conversation with the customer:\n{convo}\n\n"
             f"Extra information from the owner: {a.extra or 'none'}\n\n"
             f"Write the complete deliverable now, in Markdown.")
    print(f"{m['id']} is working on '{pkg['name']}' for {c['id']}... (this can take a few minutes)")
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6}]
    _, report, cost = think(prompts.work_system(cfg), [{"role": "user", "content": brief}],
                            effort="high", tools=tools, max_tokens=64000, stream=True)
    debit(led, m["id"], cost, "doing the work (thinking + research)")

    DELIVERIES.mkdir(parents=True, exist_ok=True)
    base = DELIVERIES / f"{c['id']}-{pkg['id']}-{dt.date.today().isoformat()}"
    base.with_suffix(".md").write_text(report, encoding="utf-8")
    html_path = base.with_suffix(".html")
    html_path.write_text(to_html(report, f"{pkg['name']} · {cfg['brand']}"), encoding="utf-8")
    c["deliveries"].append({"time": now(), "package": pkg["id"], "file": str(html_path.relative_to(ROOT))})
    c["stage"] = "delivered"
    print(f"\nReport saved:\n  {base.with_suffix('.md')}\n  {html_path}  (open in a browser, print to PDF to send)")
    c.setdefault("pending_notes", []).append(
        f"The '{pkg['name']}' report is finished and will be attached as a PDF. Write the delivery message: "
        f"the 3 most important findings in one line each, how to use the report, and an invitation to ask questions.")
    write_json(LEDGER, led)
    if get_mad(led, m["id"])["alive"]:
        sales_turn(c, cfg, led)
    c["stage"] = "delivered"
    save_client(c)


def cmd_followup(a, cfg, led):
    c = load_client(a.client)
    last = c["deliveries"][-1]["time"] if c["deliveries"] else c.get("updated", now())
    days = (dt.datetime.now() - dt.datetime.fromisoformat(last)).days
    c.setdefault("pending_notes", []).append(
        f"Follow-up time: {days} day(s) since the last delivery. Write a short follow-up: ask how the changes are "
        f"going, add one new useful idea, and suggest a next package only if it genuinely fits. No pressure.")
    c["stage"] = "follow_up"
    sales_turn(c, cfg, led)
    save_client(c)


def cmd_lead(a, cfg, led):
    living = alive(led)
    if not living:
        sys.exit("Every Mad is dead. Start a new life with: python mad.py reborn")
    post = a.text or read_block("Paste the public post:")
    if not post or isinstance(post, tuple):
        sys.exit("No post given.")
    m = living[0]
    _, text, cost = think(prompts.leads_system(cfg),
                          [{"role": "user", "content": f"Where it was posted: {a.where or 'unknown'}\n\nPost:\n{post}"}],
                          schema=prompts.LEAD_SCHEMA, effort="medium")
    debit(led, m["id"], cost, "judging a lead")
    out = json.loads(text)
    print("\nGood lead: " + ("YES" if out["is_good_lead"] else "no") + f"  ({out['why']})")
    if out["best_package_id"]:
        print(f"Best fit: {out['best_package_id']}")
    print("─" * 60 + "\nREPLY DRAFT (post it yourself, from your own account):\n" + "─" * 60)
    print(out["reply_draft"])
    print("─" * 60 + f"\n[notes] {out['notes']}")


def cmd_status(a, cfg, led):
    life_check(led, cfg)
    print(f"\n{cfg['brand']}: Mads")
    print(f"{'Mad':8} {'alive':6} {'balance':>9} {'earned':>9} {'spent':>8}  specialty")
    for m in led["mads"]:
        print(f"{m['id']:8} {'yes' if m['alive'] else 'DEAD':6} {m['balance']:>9.2f} {m['earned']:>9.2f} "
              f"{m['spent']:>8.2f}  {m['specialty']}")
    print(f"Treasury (from dead Mads): ${led['treasury']:.2f}")
    files = sorted(CLIENTS.glob("*.json"))
    if files:
        print(f"\n{'Customer':20} {'Mad':7} {'stage':16} {'package':14} {'paid':>7}")
        for f in files:
            c = read_json(f, {})
            paid = sum(p["amount"] for p in c.get("payments", []))
            print(f"{c['id'][:20]:20} {c['mad']:7} {c['stage']:16} {(c['package_id'] or '-')[:14]:14} {paid:>7.2f}")
    print("\nRecent events:")
    for e in led["events"][-8:]:
        print(f"  {e['time']}  {e['text']}")


def cmd_expense(a, cfg, led):
    mid = a.mad or alive(led)[0]["id"]
    debit(led, mid, a.amount, a.why)


def cmd_check(a, cfg, led):
    life_check(led, cfg)
    print(f"{len(alive(led))} Mad(s) alive.")


def cmd_reborn(a, cfg, led):
    if alive(led):
        sys.exit("At least one Mad is still alive.")
    born(led, None, "Café consulting (all kinds)", a.seed, f"reborn, seeded with ${a.seed:g}")


def to_html(md_text, title):
    import html
    try:
        import markdown
        body = markdown.markdown(md_text, extensions=["tables", "sane_lists"])
    except ImportError:
        body = f"<pre>{html.escape(md_text)}</pre>"
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body{{font:16px/1.6 Georgia,serif;max-width:780px;margin:40px auto;padding:0 20px;color:#211a16}}
h1,h2,h3{{font-family:Helvetica,Arial,sans-serif;color:#3b2417}}h1{{border-bottom:3px solid #c0392b;padding-bottom:8px}}
table{{border-collapse:collapse;width:100%;margin:16px 0;font:14px Helvetica,Arial,sans-serif}}
th,td{{border:1px solid #ddd;padding:6px 10px;text-align:left}}th{{background:#f4ece6}}
@media print{{body{{margin:0}}}}</style></head><body>{body}</body></html>"""


def main():
    ap = argparse.ArgumentParser(description="Mad, the café consultant who must earn to live.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("new"); s.add_argument("client"); s.add_argument("--mad")
    s = sub.add_parser("chat"); s.add_argument("client")
    s = sub.add_parser("say"); s.add_argument("client"); s.add_argument("text")
    s = sub.add_parser("note"); s.add_argument("client"); s.add_argument("text")
    s = sub.add_parser("approve"); s.add_argument("client"); s.add_argument("amount", type=float)
    s.add_argument("--method", default="payoneer", choices=["payoneer", "crypto", "email", "other"])
    s.add_argument("--package")
    s = sub.add_parser("deliver"); s.add_argument("client"); s.add_argument("--extra", default="")
    s.add_argument("--package")
    s.add_argument("--force", action="store_true")
    s = sub.add_parser("followup"); s.add_argument("client")
    s = sub.add_parser("lead"); s.add_argument("text", nargs="?"); s.add_argument("--where")
    sub.add_parser("status")
    s = sub.add_parser("expense"); s.add_argument("amount", type=float); s.add_argument("why"); s.add_argument("--mad")
    sub.add_parser("check")
    s = sub.add_parser("reborn"); s.add_argument("--seed", type=float, default=40.0)
    a = ap.parse_args()

    cfg, led = load_config(), load_ledger()
    globals()[f"cmd_{a.cmd}"](a, cfg, led)
    write_json(LEDGER, led)


if __name__ == "__main__":
    main()
