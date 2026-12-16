"""Economic calendar helpers: no network (the MQL5 country index is stubbed)."""
import pandas as pd

from app.news import News, classify, outlook, reaction


def test_classify_uses_forecast_then_previous_and_direction():
    assert classify({"actual": 0.4, "forecast": 0.3, "previous": 0.1}, False) == ("better", "forecast")
    assert classify({"actual": 0.2, "forecast": 0.3, "previous": 0.1}, False) == ("worse", "forecast")
    assert classify({"actual": 0.3, "forecast": 0.3, "previous": 0.1}, False) == ("inline", "forecast")
    assert classify({"actual": 4.0, "forecast": None, "previous": 4.25}, False) == ("worse", "previous")
    # unemployment / jobless claims: lower is better for the currency
    assert classify({"actual": 210, "forecast": 225, "previous": 220}, True) == ("better", "forecast")
    assert classify({"actual": None, "forecast": 1, "previous": 1}, False) == (None, None)


def _bars(start, n, step=1.0):
    idx = pd.date_range(start, periods=n, freq="15min", tz="UTC")
    close = [100 + i * step for i in range(n)]
    return pd.DataFrame({"open": close, "high": [c + .5 for c in close], "low": [c - .5 for c in close],
                         "close": close, "volume": 1}, index=idx)


def test_reaction_measures_from_the_candle_before_the_release():
    df = _bars("2026-01-01 10:00", 200)                       # +1 per candle
    t = pd.Timestamp("2026-01-01 13:30", tz="UTC")              # candle 13:15 closes at 13:30 -> 113
    r = reaction(df, t)
    assert r["p0"] == 113
    assert r["15m"] == round(1 / 113 * 100, 3)
    assert r["1h"] == round(4 / 113 * 100, 3)
    assert r["4h"] == round(16 / 113 * 100, 3)
    assert r["range1h"] is not None
    # no candles near the release (market closed) -> None
    assert reaction(df, pd.Timestamp("2025-12-01 13:30", tz="UTC")) is None


def test_outlook_counts_ups_per_outcome():
    rel = [{"result": "better", "moves": {"X": {"15m": .1, "1h": .2, "4h": -.1, "1d": .3, "range1h": .4}}},
           {"result": "better", "moves": {"X": {"15m": -.1, "1h": .4, "4h": -.3, "1d": None, "range1h": .2}}},
           {"result": "worse", "moves": {"X": None}}]
    o = {g["result"]: g for g in outlook(rel, ["X"], True)}
    b = o["better"]["symbols"]["X"]
    assert o["better"]["n"] == 2 and b["1h"]["p_up"] == 100 and b["4h"]["p_up"] == 0
    assert b["1h"]["avg"] == 0.3 and b["1d"]["n"] == 1 and b["range1h"] == 0.3
    assert o["worse"]["symbols"]["X"]["range1h"] is None and "1h" not in o["worse"]["symbols"]["X"]


def test_match_aliases_prefixes_and_policy_fallback(tmp_path, monkeypatch):
    index = {"nonfarm payrolls": "nonfarm-payrolls", "initial jobless claims": "initial-jobless-claims",
             "michigan consumer sentiment": "michigan-consumer-sentiment", "gdp q/q": "gross-domestic-product-qq",
             "fed interest rate decision": "fed-interest-rate-decision", "cpi m/m": "consumer-price-index-mm"}
    n = News(tmp_path, broker=None)
    monkeypatch.setattr(n, "_country_index", lambda slug: index if slug == "united-states" else {})
    assert n.match("Non-Farm Employment Change", "USD")[1] == "nonfarm-payrolls"
    assert n.match("Unemployment Claims", "USD")[1] == "initial-jobless-claims"
    assert n.match("Prelim UoM Consumer Sentiment", "USD")[1] == "michigan-consumer-sentiment"
    assert n.match("Advance GDP q/q", "USD")[1] == "gross-domestic-product-qq"
    assert n.match("CPI m/m", "USD") == ("united-states", "consumer-price-index-mm", "America/New_York")
    assert n.match("FOMC Press Conference", "USD")[1] == "fed-interest-rate-decision"   # same meetings
    assert n.match("Treasury Sec Bessent Speaks", "USD") is None                           # not a rate decision
    assert n.match("CPI m/m", "XYZ") is None


def test_impact_ranking_maths():
    from app.news import hourly_baseline, impact_score, impact_stats
    idx = pd.date_range("2026-01-05", periods=4 * 24 * 10, freq="15min", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "close": 100.0, "high": 100.1, "low": 99.9, "volume": 1}, index=idx)
    base = hourly_baseline(df)
    assert set(base) == set(range(24)) and abs(base[13] - 0.2) < 1e-9         # 0.2 % normal hourly range
    times = [pd.Timestamp(f"2026-01-0{d} 13:30", tz="UTC") for d in (5, 6, 7, 8)]
    moves = [{"range1h": .6, "1h": .3}, {"range1h": .2, "1h": -.1}, {"range1h": .4, "1h": .2}, None]
    st = impact_stats(moves, times, base)
    assert st["n"] == 3 and st["intensity"] == 2.0 and st["big_pct"] == 67 and st["avg_abs_1h"] == 0.2
    assert impact_stats(moves[:2], times[:2], base) is None                     # fewer than 3 releases
    assert impact_score({"A": st, "B": None}) == round(2.0 * (0.5 + .67), 2)
