# 👑 Midas: AI crypto & forex analyst and signal bot on Telegram

Midas researches crypto and forex, gives you trade setups to copy, watches the market and tracks your portfolio.
By default it **never places trades**: you copy the trade into your exchange or broker yourself. The optional
auto-trader runs on a paper (pretend) account, and only trades on Binance if you connect API keys and turn on `/live`.

## What it does
- **Trade signals**: `/signal btc`, `/signal eurusd`, `/signal gold`. Midas reads the chart on 1D/4H/1H
  (trend, EMAs, RSI, MACD, ATR, support/resistance), searches the web and X for news and sentiment,
  then gives one trade in a copy-paste block (entry zone, stop loss, TP1, TP2, risk/reward, confidence)
  or **NO TRADE** if there's no edge. Every trade is checked: stop loss on the right side, R:R ≥ 1.5, entry near the real price.
- **Scan**: `/scan` checks your watchlist and gives the 1-2 best setups.
- **Hunt the whole market**: `/hunt` (swing) or `/dayhunt` (day trades) screens every liquid coin on Binance,
  longs and shorts. A free local scorer ranks them all on trend, structure, pullback location, RSI, momentum,
  divergence, volume and BTC's trend. Counter-trend setups and coins that already ran 25%+ today are filtered out.
  Only the best few get the full AI research, so a 120-coin hunt costs about the same as one signal.
- **Track record**: every signal is scored against real candles (TP1, TP2 or SL). You get pinged on each hit,
  and `/stats` shows the real win rate and total R. **Paper trade until it has 30+ scored trades with positive R.**
- **Research**: ask anything in plain language ("Is SOL a good long-term bet?", "Why is BTC down today?").
  Midas pulls live data (CoinGecko, Fear & Greed) and searches the web for news, then gives a bull case, bear case and red flags.
- **Reports**: `/report sol` gives a full write-up on one coin.
- **Alerts**: price above/below a target, or any % move. Checked every minute.
- **Portfolio**: add your holdings, see live value and profit/loss, get a warning if one coin is too much of your bag.
- **Daily brief**: market mood, top news and your portfolio, every morning.

## Setup (10 minutes)
1. **Create the bot**: on Telegram, message **@BotFather** → `/newbot` → copy the token.
2. **Get a Claude API key** at console.anthropic.com.
3. **(For forex/gold)** get a free key at twelvedata.com. Crypto charts need no key.
4. Install and configure:
   ```bash
   pip install -r requirements.txt
   cp env.example.txt .env      # then paste both keys into .env
   python bot.py
   ```
5. Open your bot in Telegram and send `/start`.

## Commands
Only a few, and the Telegram `/` menu shows just these:

| Command | What it does |
|---|---|
| `/signal` | 🐺 Best trade on EVERYTHING (crypto + forex) |
| `/crypto` | Best trade on the whole crypto market (every liquid coin, longs + shorts) |
| `/forex` | Best trade on forex pairs, gold and silver (needs `TWELVE_DATA_API_KEY`) |
| `/signal btc` · `/signal gold` | One coin or pair |
| add `day` | Day trade instead of swing: `/crypto day`, `/signal eurusd day` |
| `/autotrade` | `on` · `off` · `now` · `stats` · `log` · `rules` · `paper 150` |
| `/live` | `on` · `off` · `panic` (close everything on Binance NOW) |
| any message | Ask anything: prices, news, "is SOL a good buy?" |

**Hunter mode** (ON by default, `/hunter off` to stop it): Midas always hunts down a trade instead of saying
NO TRADE. It keeps researching the next-best market until one has a valid setup. Every trade still has a stop loss
and R:R ≥ 1.5, and gets a grade: **A** strong, **B** solid, **C** weak. The auto-trader risks less on weaker grades
(A 100%, B 70-85%, C 35-50% of normal) and hunts every 2 hours.

The older commands (`/scan`, `/whales`, `/portfolio`, `/alert`, `/balance`, `/brief`, `/weekly`…) still work if you
type them; they're just hidden from the menu.

## Project layout
```
bot.py        Telegram commands and background jobs
brain.py      Claude chat analyst
signals.py    Signal agent: charts + web + X -> trade
charts.py     Candles + indicators
tracker.py    Scores signals (TP/SL, win rate)
market.py     CoinGecko + Fear & Greed
portfolio.py  Valuation and P/L
alerts.py     Alert checker
storage.py    SQLite database
autotrade.py  Auto-trader: paper account + risk engine
screener.py   Whole-market screener (free local scoring, then AI on the best few)
binance_live.py  Binance USDⓈ-M Futures execution (demo or real)
derivatives.py   Funding, open interest, long/short ratio
whales.py     Big trades on exchanges and DEX pools
wallets.py    Read-only BTC/ETH/SOL wallet lookup
chart_image.py   Chart pictures with trade levels
```

## Every signal now comes with
- a chart picture with entry, stop loss and targets drawn on it
- position size for your account (after `/balance`)

## Auto-trader (paper mode)
Midas trades a pretend account with real prices and fees: 1% risk per trade, -3% daily stop, max 3 trades/day
and 2 open, min confidence 6/10, max 2x leverage, drawdown breaker (-15% from peak = 48h pause), safety stop
below 50% of the start, losing-streak pause. First goal $300, day trading unlocks at $500.
It hunts the whole liquid market when your watchlist is empty (set `/watchlist` to limit it).
Extra risk rules: full risk only at confidence 8+ (85% at 7, 70% at 6), half risk on a second trade in the same
direction (alts move together), and no thin DEX-only coins.
## Binance live trading (USDⓈ-M Futures, long + short)
Set `BINANCE_API_KEY`, `BINANCE_API_SECRET` and `BINANCE_DEMO=1` (demo, default) or `BINANCE_DEMO=0` (real money)
in Railway, then `/live on` (real money needs `/live on CONFIRM`). Isolated margin, max 2x, stop loss + TP1/TP2 placed
on Binance itself, stop moves to breakeven after TP1, same risk engine and breakers as paper, `/panic` kill switch.
Key permissions: Futures ON, Withdrawals OFF. The server must NOT be in the US (Binance blocks US IPs).

## Any coin
Midas finds charts for almost any coin: Binance, then KuCoin, Gate, MEXC, Bybit, OKX, then DEX pools
(GeckoTerminal) for on-chain meme coins. Names work too (`/signal dogecoin`).

## How signals are scored
- Entry fills when price trades inside the entry zone (within 48h, otherwise expired).
- SL hit → **-1R**. TP1 hit → half closed, SL moves to entry. Then TP2 → full win, or back to entry → small win.
- If one candle touches both SL and TP, it counts as a loss (conservative).

## Good to know
- Forex free tier (Twelve Data) allows about 8 requests a minute, so keep the forex watchlist small.
- X search: without `X_BEARER_TOKEN`, Midas reads X posts that show up in web search. Full X search needs a paid X developer plan.
- Use `MIDAS_SIGNAL_MODEL=claude-opus-5-5` for the deepest research (costs more per signal).

## Hosting
Any always-on machine works: a cheap VPS, Railway, Render or Fly.io. Run `python bot.py` as a background service.
In this repo the bot lives in the `midas/` folder, so on Railway set the service's **Root Directory** to `midas`.

## Ideas for v2
- Discord version (same core, new front end)
- Auto-fill the portfolio from saved wallets

> Midas gives analysis, not financial advice. Crypto is volatile, so only risk what you can afford to lose.
