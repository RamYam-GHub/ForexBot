# Forex Bot – strategy manager + MT5 execution

A web app where you create and maintain strategies and bots. Each bot trades through
MetaTrader 5 (e.g. a Vantage MT5 account) with **SL, TP and a trailing stop loss**, and you can
**backtest** the exact same strategy code first.

```
Browser dashboard (app/static/index.html)
        │  REST + X-API-Key
FastAPI  (app/main.py)
  ├─ BotStore        data/bots.json           bot configs
  ├─ TradingEngine   app/engine.py            new-bar signals → orders, trailing SL, risk limits
  ├─ Backtester      app/backtest.py          same strategies + same trailing logic
  └─ Broker (interface, app/brokers/base.py)
       ├─ MT5Broker   → MetaTrader5 Python pkg → MT5 terminal → Vantage
       └─ PaperBroker → built-in simulator (no MT5 needed)
```

## 1. Install

```powershell
cd "D:\Trading_Automation\Forex\MT4 Automation"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then edit .env
```

## 2. Run (paper mode – no MT5 needed)

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8010
```
Open http://127.0.0.1:8010, enter the `API_KEY` from `.env` at the top right, create a bot, then press **Start**.

## 3. Connect Vantage MT5

1. Open an **MT5 demo** account at Vantage and install their MT5 terminal (Windows).
2. Log in once in the terminal. Enable **Algo Trading** (toolbar button) and, under
   *Tools → Options → Expert Advisors*, allow algorithmic trading.
3. In `.env` set `BROKER=mt5` and `MT5_LOGIN`, `MT5_PASSWORD`, and `MT5_SERVER` (the exact server name
   shown in the terminal login dialog, e.g. `VantageInternational-Demo`). Set `MT5_PATH` if you have
   more than one MT5 install.
4. Restart uvicorn. The header shows **MT5** and your real balance.

> The MetaTrader5 Python package only works with **MT5** (not MT4) and only on **Windows**.
> The terminal must stay open while the bot runs: use a Windows VPS for 24/5 operation.

Symbol names can have a broker suffix (e.g. `EURUSD+`, `EURUSD.r`). Use the exact name from MT5's Market Watch.

## How a bot trades

* Every `POLL_SECONDS` the engine:
  1. **Trailing stop:** for each open position of the bot (matched by its *magic number*), once the
     profit is at least `trail_activation_pips`, it moves the SL to `price − trail_pips` (buys) or `price + trail_pips` (sells).
     The SL only moves when it improves by at least `trail_step_pips`. The trailing runs in this app,
     so it works even though MT5's built-in trailing stop is terminal-side.
  2. **New closed bar:** it runs the strategy. On a +1 or −1 signal it optionally closes opposite positions, then sends
     a market order with SL and TP attached (so the broker holds them server-side even if the app dies).
* **Sizing:** fixed `lots`, or `risk_percent`, which sizes the trade so that hitting the SL loses that % of equity.
* **Global safety:**
  * `MAX_OPEN_POSITIONS` caps the total number of open positions.
  * `MAX_DAILY_LOSS_PCT` disables all bots and closes their positions when daily equity loss reaches the limit (UTC day).
  * The **Kill switch** button does the same manually. **Resume** clears a halt.
* Bots never act on the bar that was already closed when they were started or edited. They wait for the next one.

## Strategy details & trade plan (dashboard)

Under **New bot**, hover over any label (ⓘ) for a short description. Press **📘 Strategy details & trade plan**
for a panel that updates live as you edit the form. It uses the live price, contract size and equity:

1. **Strategy**: the exact BUY/SELL rules, a parameter table, a chart of recent candles with indicators and signal markers, where the market stands now, signal frequency, and the next check time.
2. **Order, SL & TP**: when orders are sent, ASK vs BID entry, the SL/TP formulas, and a BUY/SELL example with money at SL/TP and the reward:risk ratio.
3. **Lots & Risk %**: pip value, the fixed-lot vs risk-% formula with your numbers, rounding to the lot step, and a risk table.
4. **Trailing stop**: how activation, distance and step interact, plus a step-by-step table of how the SL follows the price.
5. **Max positions & Close on opposite**: example timelines, and side-by-side **Yes / No** outcomes for an opposite signal.

`max_positions` counts **all** of a bot's open positions, BUY and SELL together. With Close on opposite = No and Max positions = 1,
an opposite signal is skipped. With Max positions ≥ 2 it opens a hedge.

## Pages

- **Dashboard** (`/`): running bots (switch to *All* to see stopped ones) with Start/Stop/Edit/Delete and a **+ New bot** button, open positions (click one for the live chart), and the engine log.
- **Strategies** (`/strategies`): from top to bottom:
  1. a card for every strategy, showing its timeframe ratings and how many bots use it;
  2. the **New bot** form for the selected strategy. The **Name** fills in automatically as *Symbol Timeframe Strategy* (e.g. `XAUUSD M15 Donchian Breakout`, with `#2`, `#3` added if that name is taken) and follows those fields until you type your own name. "use auto name" switches back. When editing a bot, a name you chose yourself is kept;
     Below the form, the **📈 Trade plan preview** draws the plan at today's live price and redraws as you type. It shows:
     - entry, SL and TP with pips and money;
     - where trailing starts and the break-even trigger;
     - an example price path (dashed) with the trailing SL stepping up (purple), and where that example trade would exit.
     Switch between BUY and SELL examples. Warnings appear when the SL is inside the broker minimum or barely wider than the spread;
  3. **Strategy details & trade plan**, always open and updated live as you change the form;
  4. **Backtest**, where *↓ Use bot settings* copies the bot form into the backtest.

  Links: `/strategies?s=rsi_reversion` selects a strategy, and `/strategies?edit=<bot id>` opens a bot for editing (the Dashboard's Edit button uses it).
- **Trade history** (`/history`). Click a closed trade to open the same right-hand chart panel, with no live updates. It shows the candles and the bot's strategy indicators around the trade, from about 80 candles before entry to 40 after exit. On top are the entry and exit markers, the final SL/TP (MT5 keeps them on the position's opening order), the SL/TP zones up to the exit, and the trailing-SL replay. The stat strip shows entry, exit and reason, net P/L, final SL (and where it started), TP and R:R, best/worst excursion, and whether the trail started. "How this trade ended" explains the exit and flags when the trade was in profit by more than it lost, or ran well past its TP. Long trades step up to a larger timeframe automatically; pick any timeframe in the panel. API: `GET /api/history/{position_id}/chart?close_time=&timeframe=`.

## Symbols

Every **Symbol** box (New bot, Backtest, Trade history filter) is a dropdown that also accepts typing. It lists **XAUUSD, EURUSD, CL-OIL, BTCUSD, NG-Cr**, plus symbols your bots use and symbols you added. Type any other MT5 symbol (e.g. GBPUSD, US30): it is checked against MT5 and, if it exists, added to the list for next time (stored in the browser). Use the exact Market Watch name; the app also finds broker suffixes such as `EURUSD.r` when unambiguous. Defaults are in `app/static/symbols.js`.

Pip sizes follow the broker's digits: XAUUSD, CL-OIL, NG-Cr and BTCUSD use 0.01. So BTCUSD at 60,000 moves about 60,000 "pips" per 1%. Size SL/TP for these with the **Size SL / TP / trailing from ATR** idea instead of guessing pips.

## Tables

Every data table (bots, open positions, backtest trades, trade history, per-bot summary, skipped signals) has:
- a **Filter** button that shows or hides a filter box under each column (text = contains; numbers accept `>0`, `<=-10`, `=5`). While hidden, active filters still apply, and the button shows how many are active, e.g. "Filter (2)", next to **Clear filters**;
- **sorting**: click a header for ascending, again for descending, a third time to clear;
- **pagination**: 10 / 25 / 50 / 100 rows or all, with first / previous / next / last;
- **Group by ▾**: group rows by any column under collapsible headers (click a header to collapse or expand it). Each header shows the row count and totals, e.g. on **Open positions** grouped by **Bot**: number of positions, total lots and total profit per bot. Pagination is off while grouped. Positions whose bot was deleted show as "Deleted bot (magic …)", and trades placed by hand as "Manual trade";
- **Columns ▾**: hide or show columns. It is always available and turns yellow when the table is wider than the screen.

Sorting, page size, hidden columns, grouping, collapsed groups and whether the filter row is open are remembered per table, and survive the dashboard's 3-second refresh. Implemented in `app/static/datatable.js`; mark any table with `data-dt="name"` to use it.

## MT5 indicators

Native MetaTrader 5 indicators live in `mt5/` (see `mt5/README.md`). The first one is **IST_TimeZone**: a live IST clock panel showing server time and UTC, IST time labels along the bottom of the chart, the IST time under the mouse, IST day separators, and IST session range/entry boxes. It is already installed and compiled in this PC's MT5 under Navigator → Indicators → ForexBot.

## Navigation

Both pages share a GitHub-style **left menu** (as in OptionsDesk) with Dashboard and Trade history, plus links to the sections of the current page. The section in view is highlighted. Collapse it to icons with the ☰ button, the « Collapse button at the bottom, or the `[` key; the choice is remembered. On narrow screens it opens as an overlay.

## AI assistant (floating chat)

Every page has an **✦ Ask AI** button (bottom right) that opens a chat with Claude (`claude-opus-5-5`, change it with `CHAT_MODEL`). Ask about strategies, bot performance, why trades or bots fail, what to improve, and what the advisor recommends. It answers from your real data through read-only tools: account, bots, open positions, trade history, strategy rules and timeframe ratings, improvement ideas, backtests and before/after idea tests, the recommendations log, skipped signals, the engine log and each strategy's live state. A collapsible list under each answer shows which data it looked at.

It never changes anything; apply its suggestions from the Strategies or Advisor pages. Each question is billed to your Anthropic account. Conversations are stored in the browser ("New chat" clears them). The page you are on (strategy, bot being edited, open chart) is passed along as context.

**On/off:** the assistant is **off by default**. Turn it on in **Settings** (left menu, `/settings`); the switch is saved in `DATA_DIR/app_settings.json`. While it is off, the "Ask AI" button is hidden and `POST /api/chat` returns 403, so no API credits are used.

**Setup:** add `ANTHROPIC_API_KEY=sk-ant-...` to `.env` (get a key at console.anthropic.com) and restart the server. Code: `app/assistant.py` (tools and system prompt), `app/static/assistant.js` (widget).

The Dashboard's **Engine log** has a **Clear log** button (asks for confirmation). It only clears the on-screen log; bots, trades and history are not affected.

## Improvement ideas & the strategy advisor

**Improvement ideas** (Strategies page, purple section) lists actionable ideas for the selected strategy. They come from industry research (sources linked) and our backtests, and include:
- trend and ADX filters, a slower SMA pair or moving to a better timeframe;
- ATR-sized stops;
- London+NY trading hours, a time stop, and moving the SL to break-even at +1R;
- range and session filters for the session breakout.

To use them, pick the target (one of your bots, or the New bot form), tick ideas, then:
- **Test selected**: backtests them together against the current settings and shows before/after;
- **Apply selected**: saves them to the bot and records the change in the log, where it can be undone.
- **Remove**: applied ideas are shown in green with **✓ applied**. Use **Remove** on a card, or tick several and press **Remove selected**. Only the settings those ideas changed go back to their values from before the idea was applied (other changes you made are kept). The removal is logged and can be undone. On the New bot form, removing resets those params to the strategy defaults and clears the rule fields.

The **Advisor** page (`/advisor`) keeps studying the bots, every `ADVISOR_HOURS` (default 6) or with **Run study now**:
1. **Idea backtests**: each idea is tested against each bot's current settings on recent history. It is only recommended if it clearly improves results (at least 15 trades, more net pips, and PF up by 0.05 or more).
2. **Trade review**: the bot's real trades over the last 30 days. It flags live losses, stop losses hit within 3 candles, losers that were +1R first, and spread taking a large share of each trade.
3. **Missed opportunities**: every signal the engine skipped (max positions, trading hours, global limit, price ran away) is stored in `data/skips.jsonl`, replayed, and summarised with suggested fixes.
4. **New strategies**: the other strategies (with their idea variants and ATR stops) are tested on each bot's market. Clear winners are offered as **Create bot**, which creates the bot stopped.
5. **Research notes**: what was learned from online sources and which ideas or strategies it produced.

All findings go into the **Recommendations log** (`data/recommendations.json`). Each entry has a status (Open / Applied / Dismissed / Expired / Undone), the evidence, before/after metrics, sources and its full history. Nothing changes until you press Apply. Dismissed items stay dismissed, and findings that stop being true expire on their own.

New bot rules available to every strategy: **Trading hours (UTC)**, **Time stop (candles)** and **Break-even at R**. They work in the backtester and the live engine.

New strategies built from research: **donchian_breakout** (Turtle-style channel breakout; strongest on gold H1–H4) and **bollinger_reversion** (band fade with an ADX/trend regime filter).

## Timeframe tips (strategy recommendations)

The Strategy details panel has a **6 · Timeframe tips** tab. For each strategy it rates every timeframe (Good / OK / Weak / Avoid) and suggests params plus SL/TP/trailing as multiples of ATR (the median candle range). **Apply to the form** turns those multiples into pips at the current volatility and fills the form; nothing is saved until you press Save bot. The ratings come from backtests on Vantage history (XAUUSD and EURUSD, 1 Dec 2026) and are stored in `app/strategies/advice.py`. Re-run backtests and update that file as markets change.

## Live position chart

Click a row in **Open positions** to open a chart panel on the right. It refreshes every 3 s and shows:

- candles for the bot's timeframe (switchable), including the forming candle, plus the strategy's indicators (overlays and RSI-style panels) and buy/sell signals
- lines for entry, SL, TP, trailing start, live bid/ask and the trailing-SL path, with shaded risk and reward zones (levels outside the view are pinned to the edge)
- a **Trailing stop movement** section at the bottom: status, initial and current SL, locked profit, a mini chart of price against the SL path, and a table of every SL move
- a crosshair on hover with a tooltip (OHLC, change, indicator values, distance from entry, trailing SL at that bar)
- **⤢ Maximize** (or press M) to fill the whole window with a taller chart; Esc restores the size and Esc again closes the panel
- zoom: **− / +** buttons, mouse wheel or the +/− keys change the time scale. **↕+ / ↕−**, Ctrl+wheel, ↑/↓ or dragging the price axis change the price scale. **Auto** re-fits the price scale, and 0 or Reset restores both
- mouse-wheel zoom, drag to pan, double-click to reset, and a **time slider** below the chart (drag the window or its edges)

The trailing-SL line shows the real SL moves logged by the engine since the server started. Before the first logged move, it is an estimate replayed on candle closes. API: `GET /api/positions/{ticket}/chart?timeframe=M5`.

## Trade history

The dashboard has a **Trade history** link, which opens `/history`. The page shows closed trades from the broker
(MT5 deal history, so manual trades and trades from other EAs appear too), with:
* filters by period (or a custom date range), bot ("Manual / other" = trades not opened by a bot) and symbol
* summary figures: net profit, win rate, profit factor, pips, average win and loss, best and worst trade, max drawdown, commission and swap
* a cumulative profit chart, a per-bot breakdown, a sortable trades table, and **Export CSV**

## Telegram alerts

1. In Telegram, open **@BotFather**, send `/newbot`, and copy the token.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates`
   and copy the number in `"chat":{"id": ...}`. For a group, add the bot to the group; its id starts with `-`.
3. In `.env`, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, restart, and press **Test Telegram** on the dashboard.

You get alerts for:
* orders opened (with SL, TP and trailing distance)
* positions closed, with the reason (TP, SL, manual), pips and profit
* bots started or stopped, and engine start
* the kill switch, the daily loss limit, and a resume

Errors are sent too (`TELEGRAM_NOTIFY_ERRORS`), and a repeated error is sent at most once every 15 minutes.
Trailing-SL moves are off by default (`TELEGRAM_NOTIFY_TRAILING=true` turns them on).
Messages go out from a background queue, so Telegram problems never delay trading.

### Commands (send them to your bot)

| Command | What it does |
|---|---|
| `/status` | Balance and equity, today's realised P/L, each bot running or stopped, and open positions with floating P/L |
| `/stop` | Stops **all** running bots (no new trades). Open positions keep their SL and TP, and trailing stops are still managed |
| `/stop <name>` | Stops one bot (name, or the start of the name, case-insensitive) |
| `/kill` | Asks for confirmation (buttons, valid for 60 s), then disables all bots and **closes every bot position**. Manual trades are not touched |
| `/kill confirm` | Kill switch without the button step |
| `/help` | Lists the commands |

Safety:
* Commands are accepted **only from `TELEGRAM_CHAT_ID`**. Anything else is ignored without a reply.
* If you use a group chat, set `TELEGRAM_ALLOWED_USER_IDS` (comma-separated; your user id is in `getUpdates` under `"from":{"id":...}`) so that only you can send commands.
* Commands sent while the app was offline are **discarded** at startup, so an old `/kill` never fires later.
* Commands are processed between trading cycles, so a kill can never interleave with an order being placed.
* There is no `/start` for bots. Restarting trading is deliberately left to the dashboard.
* Only one running copy of the app can listen per bot token. A second copy logs a `409 conflict` and keeps retrying.
  Set `TELEGRAM_COMMANDS=false` on a test copy.

## Included strategies

| Strategy | Timeframe | Idea | SL / TP |
|---|---|---|---|
| `sma_cross` | any | Fast/slow SMA crossover (trend-following) | bot pips |
| `rsi_reversion` | any | RSI leaves the oversold/overbought zone (mean reversion), with an optional EMA trend filter | bot pips |
| `session_fib_breakout` | **M1 only** | Port of `pinescripts/Session Hr trade.txt`. In each IST session (05:30, 12:30, 17:30) the first hour (candle A) sets a range. In the next hour (candle B), the first touch of A's high is a BUY and of A's low is a SELL | **set by the strategy:** SL = range midpoint (0.5), TP = high + ½ range (1.5) / low − ½ range (−0.5) |

For `session_fib_breakout`, the bot's SL pips / TP pips fields are ignored. Recommended bot settings: **M1**, Max positions **1**,
Close on opposite **No**, Trailing **empty**, and Risk % to keep the money at risk constant even though the range width varies.
A signal is skipped (and logged) if the price has already moved more than `max_entry_slip` × range past the level, or past the SL or TP.
Session times, time zone, range/window length, TP extension, SL level and one trade per day are all strategy params.

**Time zones:** MT5 reports candle times in the broker's server time (Vantage: UTC+2 in winter, UTC+3 in summer). The app converts
them to real UTC using `MT5_SERVER_TZ` (default `ny+7`, i.e. New York time + 7 h, which is correct for Vantage) and checks this against the live
server clock at startup. The dashboard shows times in your local time. CSV files for backtests must be in UTC (Dukascopy data is).

## Writing a strategy

Drop a file in `app/strategies/`. It is auto-loaded:

```python
import numpy as np, pandas as pd
from app.strategies.base import Strategy, register

@register
class Breakout(Strategy):
    name = "breakout"
    description = "Buy above N-bar high, sell below N-bar low"
    default_params = {"lookback": 20}

    @property
    def min_bars(self): return self.params["lookback"] + 2

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        n = int(self.params["lookback"])
        hi = df["high"].rolling(n).max().shift(1)
        lo = df["low"].rolling(n).min().shift(1)
        return pd.Series(np.where(df["close"] > hi, 1, np.where(df["close"] < lo, -1, 0)), index=df.index)
```

Rules: return +1, −1 or 0 per bar, decided on that bar's **close**, and never use future bars
(no `shift(-1)`). Restart the server to load new files.

## Backtesting

* **From the dashboard:** use *Backtest*, with source = broker history (MT5 or paper) or a CSV in `data/`.
* **From the CLI**, including parameter sweeps:
  ```powershell
  python -m scripts.backtest_cli --synthetic
  python -m scripts.backtest_cli --mt5 EURUSD --timeframe H1 --bars 20000 --sweep "fast=10,20,30" "slow=50,100,200"
  python -m scripts.backtest_cli --csv data/EURUSD_M15.csv --strategy rsi_reversion --params "{\"trend_ema\":200}"
  ```
* **CSV format:** columns `time,open,high,low,close`, or an MT5 export with `<DATE>,<TIME>,<OPEN>,...`.
  For long, free history, download from **Dukascopy** (e.g. `npx dukascopy-node -i eurusd -from 2018-01-01 -to 2025-01-01 -t m15 -f csv`).
* **Model:** the signal comes on the bar close, entry is at the next bar's open, and SL/TP are checked against each bar's high/low
  (SL wins if both are hit in one bar). Trailing is updated on each bar close, and the spread and commission are applied.
  It is bar-based, so for strategies with tight stops, confirm the result in the **MT5 Strategy Tester** using
  "Every tick based on real ticks" before going live.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/status` | account, broker, halt state |
| GET | `/api/strategies` | available strategies + default params |
| GET/POST | `/api/bots` | list / create bots |
| PUT/DELETE | `/api/bots/{id}` | edit / delete |
| POST | `/api/bots/{id}/start` · `/stop` | enable / disable |
| GET | `/api/positions` · POST `/api/positions/{ticket}/close` | |
| POST | `/api/backtest` | run a backtest |
| GET | `/api/history?days=30` (or `date_from`/`date_to`, `bot_id`, `symbol`) | closed trades + stats |
| POST | `/api/telegram/test` | send a test alert |
| POST | `/api/kill` · `/api/resume` | kill switch / clear halt |
| GET | `/api/events` | engine log |

Interactive docs are at `/docs`.

## Members & admin (multi-user mode)

Several people can use the app, each with their **own** bots, accounts, trades and settings.

```
Browser ──HTTPS──> Gateway (app/gateway/app.py, port 8010)
                    ├─ logins, sessions, members, admin dashboard   data/app.db (SQLite)
                    ├─ /api/* ──> the logged-in member's own worker (never anyone else's)
                    └─ WorkerManager starts one worker per active member:
                          worker = app.main (engine, advisor, backtests) on 127.0.0.1:<random port>
                          data:   data/members/<member id>/   (bots.json, settings, advisor files)
                          broker: the member's ACTIVE account
                             ├─ MT5 account → its own terminal copy in data/terminals/acct_<id>/ (portable)
                             └─ Paper account → simulated orders on REAL prices from the admin's MT5 feed
```

Why one worker per account: the MetaTrader5 Python package talks to one terminal and one account per process.

### First-time setup

```powershell
pip install -r requirements.txt
# 1. create the first admin. Your current bots, settings and the MT5 account in .env move into the admin's space
#    (copied; the originals in data\ stay as a backup). The password is typed hidden.
python -m app.manage create-admin --name "Your Name" --email you@example.com --phone "+91 98765 43210"
# 2. stop the old single-user server, then run the gateway instead
uvicorn app.gateway.app:app --host 0.0.0.0 --port 8010 --proxy-headers
```
Open http://<this PC's IP>:8010, log in, and open **Admin** in the left menu.

* `--host 0.0.0.0` makes it reachable on your local network (allow port 8010 in Windows Firewall for *Private* networks only).
* Forgot the admin password: `python -m app.manage reset-password --email you@example.com`.
* The old single-user mode still works (`uvicorn app.main:app ...` with the API key), but **never run both** on the same MT5 account: every bot would trade twice.

### Members

1. **Register** at `/register`: name, email, contact number and password (8+ characters with a letter and a number) are all required.
2. Until an admin approves the account the member can log in and look around, but every button is disabled and a banner explains why.
3. After approval the member gets a **Paper** account (simulated money, real prices) and a running trading service. They can create bots, backtest and paper-trade at once.
4. **Accounts** page: add MT5 accounts (login, password, server). Only **one account is active** at a time; switching stops all running bots first
   (open positions stay at the broker with their SL/TP). Activating an MT5 account copies the terminal (~300 MB) and logs in (up to a minute the first time).
5. **My profile**: name, contact number, Telegram chat ID (for alerts), email (needs the current password), password change
   (signs out other devices), photo (JPG/PNG/WEBP/GIF up to 3 MB).

### Admin dashboard (`/admin`)

* **Overview (live every 3 s)**: members by status, running trading services, server RAM (meter), RAM per member
  (Python worker + its MT5 terminal), CPU, uptime and restarts, plus **warnings**: RAM ≥ 80 % / ≥ 90 %, not enough free RAM for another
  live account, low disk, crashed or failed services, MT5 login errors, Algo Trading switched off, price feed down, members waiting.
* **Approvals**: approve or reject new registrations.
* **Members**: search and filter; view/manage each member: edit details and role, upload or remove the photo, reset the password,
  activate / deactivate (signs them out and stops their bots), delete permanently (type the email to confirm), restart their service.
  Tabs show their accounts, **strategies & bots** with all parameters, **active and closed orders**, **P&L by bot**, and their activity log.
* **Copy (clone) bots** from one member to others: the copies are created *stopped*; each member decides when to start them.
* **Reports**: per member balance, equity, bots, strategies, active orders, floating P/L, closed orders, net P/L, win rate and profit factor
  for a period, totals, strategies across members, and CSV export.
* **Audit log**: logins, failed logins, approvals, edits, deletions, account switches, password changes, clones.

The price feed for paper accounts comes from an **admin's running MT5 account**. If none is running, paper accounts can't get prices (the dashboard warns).

### Security

* Passwords: scrypt with a random salt per user. MT5 passwords: encrypted with the key in `data/secret.key` (**back this file up**;
  without it the saved MT5 passwords can't be decrypted). Saved MT5 passwords are never shown, not even to admins.
* Sessions: random 256-bit token in an HttpOnly, SameSite=Lax cookie (Secure over HTTPS); 12 h idle / 7 day maximum; a new token at every login;
  password change, deactivation and deletion end sessions.
* CSRF: every write needs the session's token (`X-CSRF-Token`) and cross-site `Origin`s are refused.
* Brute force: 5 failed logins per email and 20 per IP per 15 min; 5 registrations per IP per hour. Login errors don't reveal whether an email exists.
* SQL injection: every query uses placeholders. Script injection: names and labels refuse `< > " \` { } \`, pages render member data as text only,
  user data put into pages is JSON-escaped, and a Content-Security-Policy, `X-Frame-Options: DENY` and `nosniff` are sent.
* Uploads: photos are checked with Pillow, limited to 3 MB, re-encoded to a 320×320 JPEG (no metadata or hidden content) and only shown to the owner and admins.
* Isolation: each member's worker has its own data folder and a random key, listens on 127.0.0.1 only, and never receives the admin's `.env`
  secrets. Members can only reach their own worker; `/api/internal/*` is never proxied.
* Workers exit by themselves if the gateway stops, so no bot keeps trading unattended.

### Public URL (internet)

Put the gateway behind HTTPS, e.g. **Cloudflare Tunnel** (`cloudflared tunnel --url http://localhost:8010`), Caddy or nginx with a certificate.
Keep `--proxy-headers` so the app sees the real visitor IP (rate limits) and `https` (Secure cookies, HSTS). Don't open port 8010 to the internet directly.

## Tests

```powershell
pytest -q
```

## Deploying online

* Run it on a **Windows VPS** next to the MT5 terminal (pick one near Vantage's servers, e.g. in London or Equinix LD4).
* Put it behind HTTPS (Caddy, nginx, or a Cloudflare Tunnel) and use a long random `API_KEY`. Never expose port 8010 directly.
* Run uvicorn as a service (e.g. NSSM) with a **single worker**, because the engine runs in-process.
* To run the web app in the cloud without a Windows box, implement a `MetaApiBroker` (metaapi.cloud)
  with the same `Broker` interface and add it to `app/brokers/__init__.py`.

## Next steps / ideas

* Use Postgres instead of `bots.json`.
* Add more Telegram commands (/positions, /close <ticket>, /history) and a daily P/L summary message.
* Allow per-bot trading sessions or news filters.
* Add walk-forward optimisation in the backtester.

**Trade on a demo account first.** This is a starter framework. It is not financial advice, and there is no guarantee of profit.
