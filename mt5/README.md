# MT5 indicators (Forex Bot)

Native MQL5 indicators that run inside MetaTrader 5 alongside the Forex Bot app. The source lives here; the
compiled `.ex5` goes in the terminal's `MQL5\Indicators` folder.

| Indicator | What it shows |
|---|---|
| `Indicators/ForexBot/IST_TimeZone.mq5` | India Standard Time (UTC+05:30) on any chart: a live IST clock panel (IST time only; set "Also show date, server time…" to add the date, broker server time, UTC, PC time and next-session countdown); IST time labels along the bottom of the chart; the IST time of the candle under the mouse; dotted IST-midnight day separators; and IST session markers with range and entry-window boxes (default 05:30 / 12:30 / 17:30 IST, the `session_fib_breakout` sessions). |

## Install / update

The indicator is already installed and compiled in this PC's MT5 (`E:\Program Files\MetaTrader 5`, data folder
`%APPDATA%\MetaQuotes\Terminal\00C5B588590D4A2C89EFC1E0C5301ECA`). To update it after editing the source:

```powershell
$dst = "$env:APPDATA\MetaQuotes\Terminal\00C5B588590D4A2C89EFC1E0C5301ECA\MQL5\Indicators\ForexBot"
Copy-Item "mt5\Indicators\ForexBot\IST_TimeZone.mq5" $dst -Force
& "E:\Program Files\MetaTrader 5\metaeditor64.exe" /compile:"$dst\IST_TimeZone.mq5" /log:"$env:TEMP\ist.log"
Get-Content "$env:TEMP\ist.log" -Encoding Unicode | Select-Object -Last 1   # expect "0 errors, 0 warnings"
```

Or open the `.mq5` in MetaEditor (F4 in MT5) and press **Compile** (F7).

### MT4

The same source compiles in MT4 (`#ifdef __MQL5__` blocks cover the differences: no `input group`, no
`TimeTradeServer()`, series-ordered arrays). A copy is kept as `mt4/Indicators/ForexBot/IST_TimeZone.mq4` and is
installed and compiled in the Vantage, Tickmill and MetaTrader 4 terminals on this PC
(`%APPDATA%\MetaQuotes\Terminal\<id>\MQL4\Indicators\ForexBot`). Compile the `.mq5` with MT5's MetaEditor and the
`.mq4` with MT4's MetaEditor. Opening the `.mq5` in MT4's MetaEditor compiles it as MQL5 syntax and fails.
After editing, copy the `.mq5` over the `.mq4` and recompile:

```powershell
Copy-Item "mt5\Indicators\ForexBot\IST_TimeZone.mq5" "mt4\Indicators\ForexBot\IST_TimeZone.mq4" -Force
$dst = "$env:APPDATA\MetaQuotes\Terminal\FF802C12BCB960860DC148BA05851C3F\MQL4\Indicators\ForexBot"   # Vantage MT4
Copy-Item "mt4\Indicators\ForexBot\IST_TimeZone.mq4" $dst -Force
& "C:\Program Files (x86)\Vantage Markets MT4 Terminal\metaeditor.exe" /compile:"$dst\IST_TimeZone.mq4" /log:"$env:TEMP\ist4.log"
```

In MT4 the indicator works out the server clock from `TimeGMT()` and the chosen server-time mode.

## Use

In MT5: **Navigator** (Ctrl+N) → **Indicators** → **ForexBot** → drag **IST_TimeZone** onto a chart. If it
isn't listed, right-click **Indicators** → **Refresh**. Allow it to run when asked; it needs no DLLs or web access.

### Settings

| Group | Setting | Default | Notes |
|---|---|---|---|
| Broker server time | Server clock | NY+7 (DST-aware) | Vantage MT5 servers run on New York time + 7 h (UTC+2 in winter, UTC+3 during US daylight saving), so every historical candle converts correctly. *Current server offset* uses today's offset for all candles. *Manual* uses the hours you enter. |
| Clock panel | Position, margins, font size, colours | top right | Updates every second. |
| IST time axis | on, colour, min. spacing (px) | 90 px | Picks round IST steps (5 min … 1 day) to suit the zoom; midnight shows the date. |
| Mouse | IST under the mouse | on | Blue tag at the bottom showing the hovered candle's IST time and date. |
| IST day separators | on, colour | dotted grey | Hidden on D1 and above. |
| IST sessions | times, range / entry minutes, boxes, colours, days | 05:30,12:30,17:30 · 60 · 60 · 10 days | Range box = high/low of the first `range` minutes; yellow box = entry window. Boxes on M1–H1 only. The panel shows "S2 range forming…", "S2 entry window until…" or the next session countdown. |

IST has no daylight saving; only the broker's offset changes during the year.
