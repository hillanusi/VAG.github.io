# Mad: the café consultant who must earn to live

Mad is an AI consultant for coffee shops. He talks to customers, closes deals, does the paid work, follows up, and finds new leads.
He never touches money: customers pay **you** (Payoneer, crypto or by email), you confirm, and then Mad works.

## 1. One-time setup

1. Install Python 3.10 or newer.
2. In this folder, run:
   ```
   pip install -r requirements.txt
   ```
3. Connect Mad's brain (Claude). Easiest: `ant auth login` (opens a browser to sign in to a Claude Console account).
   Or create an API key at console.anthropic.com and set it as the environment variable `ANTHROPIC_API_KEY`.
   Never put the key in `config.json` or any file in this repo: the repo is public.
4. Open `config.json` and replace the placeholders:
   - `owner_email`: where customers email you
   - `payment.payoneer_link`: your Payoneer payment link
   - `payment.crypto.address`, `coin` and `network`: your **public** wallet address (never your seed phrase)
   - Prices and packages if you want different ones.
   The website reads the same file, so it updates too.

## 2. Daily use

| You want to... | Run |
|---|---|
| Start with a new customer | `python mad.py new sara-lisbon` |
| Talk to them (paste their messages, copy Mad's replies) | `python mad.py chat sara-lisbon` |
| Tell Mad something privately | `python mad.py note sara-lisbon "She has a tiny kitchen, no oven"` |
| Confirm the money arrived | `python mad.py approve sara-lisbon 39 --method payoneer` |
| Get the finished work | `python mad.py deliver sara-lisbon` |
| Follow up a week later | `python mad.py followup sara-lisbon` |
| Check a post you found online | `python mad.py lead "Opening a café in Cairo, any tips?" --where "r/cafe"` |
| See every Mad and every customer | `python mad.py status` |

Delivered reports land in `deliveries/` as `.md` and `.html`. Open the HTML in a browser and print it to PDF to send it.

**Always read Mad's reply before you send it.** He's good, but you're the one talking to real people.

## 3. Mad's life rules

- Mad starts with **$40** (bookkeeping only).
- Every time he thinks, his real Claude usage cost is taken from his balance. That's his cost of living.
- When a customer pays and you `approve` it, the money is added to the Mad who closed the deal.
- At **$100** he splits: he keeps $50 and a new Mad is born with $50 and a new specialty (bakery cafés, coffee trucks, juice bars...).
  New customers go to whichever living Mad has the fewest.
- A Mad **dies** if his balance hits $0, or after 14 days with no income (change it in `config.json`).
- If every Mad dies: `python mad.py reborn`.

The balances are a scoreboard. The real money is always in your Payoneer account or wallet.

## 4. Finding customers honestly

- Use `lead` on public posts where people ask for café help (Reddit, Facebook groups, forums). Post Mad's draft yourself, from your own account, and follow each group's rules on self-promotion.
- Share the website and the free sample report.
- Don't mass-message people or use fake accounts. It breaks platform rules and anti-spam laws, and gets accounts banned.

## 5. Privacy

`data/` (customer conversations, the ledger) and `deliveries/` are kept out of git by `.gitignore`. Keep them that way: this repo is public on GitHub Pages.
