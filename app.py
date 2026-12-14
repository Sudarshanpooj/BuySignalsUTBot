import streamlit as st
import pandas as pd
import yfinance as yf
import numpy as np

if not hasattr(np, "NaN"):
    np.NaN = np.nan
import mplfinance as mpf
from matplotlib.patches import Rectangle
import matplotlib.pyplot as plt
from bs4 import BeautifulSoup as bs
from datetime import date, datetime, timedelta
import time


def _trading_days_before(end_date: datetime, sessions: int) -> datetime:
    """Return a date that is `sessions` trading days before end_date (weekends excluded)."""
    current = end_date
    count = 0
    while count < sessions:
        current = current - timedelta(days=1)
        if current.weekday() < 5:  # Monday=0 ... Friday=4
            count += 1
    return current


import requests
import io
import re
from gpt_notes import GPTNotesDB, GPTNotesUI
from supabase_db import (
    SUPABASE_DSN,
    init_tables,
    save_stock_history,
    get_stock_history,
    save_snap_image,
    get_snap_images,
    execute_query,
)

st.set_page_config(
    page_title="Stock Analysis",
    page_icon="💹",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── DB init once per session, not on every rerun ──────────────────────────
# init_tables() opens a connection and runs DDL; running it every rerun costs
# 50-100 ms.  Guard it with a session-state flag so it only runs once.

# ── DB initialization ─────────────────────────────────────────────
if "db_ready" not in st.session_state:
    try:
        init_tables()
        st.session_state["db_ready"] = True
        st.session_state["db_error"] = None

    except Exception as e:
        st.session_state["db_ready"] = False
        st.session_state["db_error"] = str(e)
        print(f"Database initialization failed: {e}", flush=True)

if not st.session_state["db_ready"]:
    st.warning(
        "Database connection is unavailable. "
        "Stock analysis may work, but database features may be unavailable.")

st.markdown(
    """
    <style>
    .main .block-container {
        padding-top: 1.2rem;
        padding-bottom: 1rem;
        max-width: 96%;
    }
    .title-font {
        font-size: 22px !important;
        font-weight: bold;
        margin-bottom: 0.3rem;
    }
    [data-testid="stMetricValue"] {
        font-size: 22px !important;
    }
    [data-testid="stMetricLabel"] {
        font-size: 12px !important;
    }
    div[data-testid="stExpander"] div[role="button"] p {
        font-size: 13px;
        font-weight: bold;
    }
    /* Tighten column gutters */
    div[data-testid="column"] {
        padding: 0 4px;
    }
    /* Hide all widget labels in the toolbar row via a wrapper class */
    .toolbar-row div.stTextInput > label,
    .toolbar-row div.stSelectbox > label,
    .toolbar-row div.stDateInput > label {
        display: none;
    }
    /* Run button fills its column and aligns with inputs */
    .toolbar-row .stButton > button {
        width: 100%;
        height: 2.55rem;
        margin-top: 0;
        font-weight: 700;
        font-size: 15px;
    }
    /* Quick-select screener row compact */
    .quickselect-row div.stSelectbox > label {
        display: none;
    }
    iframe { border-radius: 10px; border: none; }
    /* Auto-uppercase Stock Code input */
    input[placeholder="STOCK CODE"] { text-transform: uppercase; }
    /* Metric delta colours */
    [data-testid="stMetricDelta"] svg { display: none; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=60, show_spinner=False)
def get_stock_history_cached(limit=100):
    """Cached thin wrapper around supabase_db.get_stock_history."""
    from supabase_db import get_stock_history as _gsh

    return _gsh(limit=limit)


@st.cache_data(ttl=120, show_spinner=False)
def get_snap_images_cached(limit=10):
    """Cached binary image fetch — avoids DB round-trip on every rerun."""
    rows = get_snap_images(limit)
    # Convert memoryview/bytes to plain bytes so the result is serialisable
    return [(sym, bytes(img)) for sym, img in rows]


# ── Fragment-wrapped heavy tabs ─────────────────────────────────────────────
# @st.fragment means these sections only re-execute when a widget *inside*
# them changes — not when Tab 1 widgets (dropdown, Run) trigger a full rerun.
# On a full-app rerun they still execute, but most work is short-circuited
# by the caches above.


@st.fragment
def _render_notes_tab():
    if "notes_ui" not in st.session_state:
        try:
            _ndb = GPTNotesDB({"dsn": SUPABASE_DSN})
            st.session_state.notes_ui = GPTNotesUI(_ndb)
        except Exception as _e:
            st.session_state.notes_ui = None
            st.error(f"Failed to initialise GPT Notes: {_e}")
    _nui = st.session_state.get("notes_ui")
    if _nui:
        _nui.page(st.session_state.get("symbol_to_analyze", ""))


@st.fragment
def _render_history_tab():
    st.subheader("📜 Search History")
    # Refresh button lets the user pull fresh data without waiting for TTL
    if st.button("🔄 Refresh", key="hist_refresh"):
        get_stock_history_cached.clear()
        get_matching_stocks.clear()
    try:
        history = get_stock_history_cached()
        if history:
            h_df = pd.DataFrame(
                history, columns=["Symbol", "Signal", "Price", "Date Checked"]
            )
            h_df["Price"] = h_df["Price"].apply(
                lambda x: f"₹{float(x):,.2f}" if pd.notna(x) and x != "" else "—"
            )
            h_df["Date Checked"] = (
                pd.to_datetime(h_df["Date Checked"])
                .dt.tz_localize("UTC")
                .dt.tz_convert("Asia/Kolkata")
                .dt.strftime("%d %b %I:%M %p")
            )

            _BADGES = {
                "BUY": ("#34d399", "#064e3b"),
                "SELL": ("#f87171", "#7f1d1d"),
                "LONG": ("#60a5fa", "#1e3a8a"),
                "SHORT": ("#fbbf24", "#78350f"),
            }

            def _sig_badge(val):
                txt, bg = _BADGES.get(val, ("#d1d5db", "#374151"))
                return (
                    f"background-color:{bg};color:{txt};font-weight:700;"
                    "border-radius:6px;padding:2px 10px;text-align:center;"
                )

            st.dataframe(
                h_df.style.map(_sig_badge, subset=["Signal"]),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No history records found.")
    except Exception as e:
        st.error(f"Could not load history: {e}")

    st.markdown("---")
    st.subheader("🎯 Position Matches (Notes & History)")
    try:
        matching_stocks = get_matching_stocks()
        if matching_stocks:
            match_df = pd.DataFrame(matching_stocks)
            if "Score" in match_df.columns:
                match_df["Score"] = match_df["Score"].apply(
                    lambda x: f"{x:.1f}" if isinstance(x, (int, float)) else x
                )
            st.dataframe(
                match_df.style.map(_color_match_signal, subset=["Signal"]),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No matching symbols with BUY signals in both Notes & History.")
    except Exception as e:
        st.error(f"Could not load matching stocks: {e}")


@st.fragment
def _render_snaps_tab():
    st.subheader("📸 Chart Snaps")
    if st.button("🔄 Refresh snaps", key="snaps_refresh"):
        get_snap_images_cached.clear()
    try:
        snaps = get_snap_images_cached(limit=10)
        if snaps:
            cols = st.columns(2)
            for i, (sym, img_bytes) in enumerate(snaps):
                with cols[i % 2]:
                    st.image(img_bytes, use_container_width=True)
                    st.caption(sym)
        else:
            st.info("No saved chart snaps yet. Analyse a stock to capture one.")
    except Exception as e:
        st.error(f"Could not load snaps: {e}")


@st.cache_data(ttl=300, show_spinner=False)
def get_matching_stocks():
    """
    Returns stocks that appear in both Notes and Search History with BUY/LONG
    signals. PE and Market Cap are read from the Supabase DB (written during
    Analyze), so no yfinance calls are made here.
    """
    try:
        rows = execute_query(
            """
            SELECT
                n.stock_symbol,
                h.latest_signal,
                h.pe,
                h.market_cap,
                h.date_checked
            FROM gpt_notes n
            JOIN stockhistory h
                ON UPPER(SPLIT_PART(n.stock_symbol, ' ', 1)) = UPPER(h.symbol)
            WHERE h.latest_signal IN ('BUY', 'LONG')
            ORDER BY h.date_checked DESC
            LIMIT 20;
            """,
            fetch=True,
        )

        result = []
        for row in rows:
            stock_symbol, signal, pe, market_cap, date_checked = row
            symbol = stock_symbol.split()[0].upper()

            # Skip entries that don't look like real stock tickers
            if not re.match(r"^[A-Z][A-Z0-9.]*$", symbol) or len(symbol) > 20:
                continue

            score = None
            m = re.search(r"([\d.]+)/10", stock_symbol)
            if m:
                score = float(m.group(1))

            pe_str = f"{float(pe):.1f}" if pe is not None else ""
            market_cap_str = (
                f"₹{float(market_cap):,.0f} Cr" if market_cap is not None else ""
            )

            result.append(
                {
                    "Symbol": symbol,
                    "Score": score if score is not None else "",
                    "Signal": signal,
                    "PE": pe_str,
                    "Market Cap": market_cap_str,
                }
            )

        # Sort by Score highest to lowest
        if result:
            result_df = pd.DataFrame(result)
            result_df["Score_numeric"] = pd.to_numeric(
                result_df["Score"], errors="coerce"
            )
            result_df = result_df.sort_values(
                "Score_numeric", ascending=False, na_position="last"
            )
            result_df = result_df.drop("Score_numeric", axis=1)
            result = result_df.to_dict("records")

        return result
    except Exception as e:
        print(f"Get Matching Stocks Error: {e}")
        return []


@st.cache_data(ttl=180)
def fetch_screener_data():
    """Fetch stock data from Chartink with caching and exponential-backoff retries."""
    base_url = "https://chartink.com/screener"
    process_url = "https://chartink.com/screener/process"

    condition = {
        "scan_clause": "( {cash} ( monthly macd line( 26,12,9 ) > 0 and monthly rsi( 14 ) > 69 "
        "and latest close > 20 and latest volume > 50000 and market cap > 250 "
        "and( {cash} ( monthly macd line( 5,8,3 ) > 1 month ago max( 35 , monthly macd line( 5,8,3 ) ) "
        "or monthly macd line( 13,21,8 ) > 1 month ago max( 35 , monthly macd line( 13,21,8 ) ) "
        "or monthly macd line( 26,12,9 ) > 1 month ago max( 35 , monthly macd line( 26,12,9 ) ) ) ) ) )"
    }

    max_retries = 3
    backoff = 2

    try:
        with requests.session() as s:
            # Fetch base page with exponential-backoff retries
            r_data = None
            last_err = None
            for attempt in range(max_retries):
                try:
                    r_data = s.get(base_url, timeout=10)
                    r_data.raise_for_status()
                    break
                except requests.exceptions.RequestException as e:
                    last_err = e
                    if attempt < max_retries - 1:
                        time.sleep(backoff * (2**attempt))
            if r_data is None:
                raise requests.exceptions.RequestException(
                    f"Failed to load Chartink page after {max_retries} attempts: {last_err}"
                )

            soup = bs(r_data.text, "html.parser")
            meta = soup.find("meta", {"name": "csrf-token"})

            if meta is None:
                return pd.DataFrame()

            csrf_token = meta["content"]
            headers = {
                "x-csrf-token": csrf_token,
                "referer": base_url,
                "user-agent": "Mozilla/5.0",
            }

            # Post screener query with exponential-backoff retries
            response = None
            for attempt in range(max_retries):
                try:
                    response = s.post(
                        process_url, headers=headers, data=condition, timeout=15
                    )
                    response.raise_for_status()
                    break
                except requests.exceptions.RequestException as e:
                    last_err = e
                    if attempt < max_retries - 1:
                        time.sleep(backoff * (2**attempt))
            if response is None:
                raise requests.exceptions.RequestException(
                    f"Failed to post Chartink screener after {max_retries} attempts: {last_err}"
                )

            data = response.json()
            if "data" in data and isinstance(data["data"], list) and data["data"]:
                return pd.DataFrame(data["data"])

            return pd.DataFrame()

    except requests.exceptions.RequestException as e:
        st.warning(f"⚠️ Network error fetching screener data: {e}")
        return pd.DataFrame()
    except ValueError as e:
        st.warning(f"⚠️ Invalid response from screener: {e}")
        return pd.DataFrame()
    except Exception as e:
        st.warning(f"⚠️ Unexpected error fetching screener data: {e}")
        return pd.DataFrame()


def get_screener_data_cached(refresh=False):
    """
    Keep screener data in session state so it is fetched once per session.
    This stops every tab rerun from hitting the network again.
    Pass refresh=True to force a fresh fetch.
    """
    if refresh or "screener_data" not in st.session_state:
        st.session_state.screener_data = fetch_screener_data()
    return st.session_state.screener_data


@st.cache_data(show_spinner=False)
def _build_screener_display(
    min_change: float, show_count: int, nsecodes: tuple, per_chgs: tuple, closes: tuple
):
    """
    Filter + sort screener data and pre-compute summary stats.
    Returns only plain Python/pandas objects (no Styler — those aren't
    serialisable by st.cache_data).  Styling happens in the render function.
    """
    df = pd.DataFrame(
        {"nsecode": list(nsecodes), "per_chg": list(per_chgs), "close": list(closes)}
    )
    filtered = (
        df[df["per_chg"] >= min_change]
        .sort_values("per_chg", ascending=False)
        .head(show_count)
        .reset_index(drop=True)
    )
    if filtered.empty:
        return None, None, None, None, None, None

    display = filtered.copy()
    display.columns = ["Stock Code", "Change (%)", "Close Price (₹)"]
    display.insert(0, "Rank", range(1, len(display) + 1))
    csv = filtered.to_csv(index=False)
    n = len(filtered)
    avg = round(float(filtered["per_chg"].mean()), 2)
    top = round(float(filtered["per_chg"].max()), 2)
    lo = round(float(filtered["close"].min()), 0)
    hi = round(float(filtered["close"].max()), 0)
    return display, csv, n, avg, top, (lo, hi)


def _render_screener_sidebar():
    """
    Global sidebar filters for the screener.  Rendered once at app start so
    the controls are visible on every tab (especially Tab 1) and they also
    drive the Tab 1 screened-stocks dropdown.
    """
    st.sidebar.title("⚙️ Screener Filters")
    st.sidebar.slider(
        "Minimum Change (%)",
        min_value=0.0,
        max_value=10.0,
        value=0.3,
        step=0.1,
        key="min_change_filter",
        help="Filter stocks by minimum percentage change",
    )
    st.sidebar.number_input(
        "Show Top N Stocks",
        min_value=5,
        max_value=100,
        value=30,
        step=5,
        key="show_count_filter",
        help="Number of stocks to display",
    )
    st.sidebar.markdown("---")
    st.sidebar.markdown("### 🪙 About Screener")
    st.sidebar.info(
        "Find stocks showing strong long-term momentum and liquidity. It "
        "selects shares with high monthly RSI, positive MACD, sufficient "
        "price, volume, and market value. It also checks if recent MACD "
        "values are breaking above their highest level from the past 35 "
        "months, signaling potential bullish strength."
        "\n\n\n ~Sudarshan Poojary"
    )


@st.fragment
def render_screener_tab():
    """
    Screener tab content.  Sidebar filters are rendered globally.
    @st.fragment keeps interactions inside this tab from rerunning the full app.
    """
    min_change = st.session_state.get("min_change_filter", 0.3)
    show_count = st.session_state.get("show_count_filter", 30)

    stock_data = get_screener_data_cached()

    if stock_data.empty:
        st.error("❌ Unable to fetch stock data. Please check your connection.")
        return

    required = ["nsecode", "per_chg", "close"]
    if not all(c in stock_data.columns for c in required):
        st.error("❌ Data format error.")
        return

    src = stock_data[required]
    display_df, csv, n, avg, top, price_range = _build_screener_display(
        float(min_change),
        int(show_count),
        tuple(src["nsecode"]),
        tuple(src["per_chg"]),
        tuple(src["close"]),
    )

    if display_df is None:
        st.warning(f"⚠️ No stocks found with change > {min_change}%.")
        return

    st.success(f"✅ Found {n} stocks matching our criteria : Multi-Year Breakout Stocks"
    )
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("📊 Total Stocks", n)
    m2.metric("📈 Avg Change", f"{avg:.2f}%", delta=f"+{avg:.2f}%")
    m3.metric("🔝 Top Gainer", f"{top:.2f}%", delta=f"+{top:.2f}%")
    lo, hi = price_range
    m4.metric("💰 Price Range", f"₹{lo:.0f} – ₹{hi:.0f}")

    def _col(val):
        c = "#28a745" if val > 4.5 else "#17a2b8" if val > 2.95 else "#6c757d"
        return f"color:{c};font-weight:bold"

    styled = display_df.style.map(_col, subset=["Change (%)"]).format(
        {"Change (%)": "{:.2f}%", "Close Price (₹)": "₹{:.2f}"}
    )
    st.dataframe(styled, use_container_width=True, hide_index=True, height=400)

    dl_col, info_col = st.columns([1, 4])
    with dl_col:
        st.download_button(
            "📥 Download CSV",
            csv,
            file_name=f"stock_screener_{date.today()}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with info_col:
        st.caption("💡 Data refreshes every 5 minutes")


@st.cache_data(ttl=600)
def fetch_stock_data(symbol, start_date, end_date, retries=3, delay=2):
    """Fetch Yahoo Finance data with exponential backoff and validation."""
    last_err = None
    for attempt in range(retries):
        try:
            data = yf.download(
                symbol,
                start=start_date,
                end=end_date,
                interval="1d",
                auto_adjust=False,
                threads=False,
                progress=False,
            )
            if data is None:
                last_err = ValueError(f"No data returned for {symbol}")
                continue
            if data.empty:
                last_err = ValueError(f"Empty dataset returned for {symbol}")
                continue

            data.reset_index(inplace=True)
            if isinstance(data.columns, pd.MultiIndex):
                data.columns = data.columns.droplevel(1)

            # yfinance sometimes returns the current (incomplete) day with NaN
            # Close/Adj Close but valid Open/High/Low. Drop any row that is
            # missing any OHLC value so the chart/analysis never sees mismatched
            # missing data.
            ohlc_cols = ["Open", "High", "Low", "Close"]
            missing_ohlc = [c for c in ohlc_cols if c not in data.columns]
            if missing_ohlc:
                last_err = ValueError(
                    f"Missing OHLC columns {missing_ohlc} for {symbol}"
                )
                continue

            data = data.dropna(subset=ohlc_cols)

            if data.empty:
                last_err = ValueError(f"No valid OHLC rows for {symbol}")
                continue
            if len(data) < 2:
                last_err = ValueError(
                    f"Insufficient data for {symbol}: need at least 2 rows"
                )
                continue

            return data
        except requests.exceptions.RequestException as e:
            last_err = e
            st.warning(f"Network attempt {attempt + 1} failed for {symbol}: {e}")
        except Exception as e:
            last_err = e
            st.warning(f"Fetch attempt {attempt + 1} failed for {symbol}: {e}")
        if attempt < retries - 1:
            time.sleep(delay * (2**attempt))
    raise Exception(
        f"Failed to fetch data for {symbol} after {retries} attempts: {last_err}"
    )


def validate_stock_data(data, symbol):
    """Validate that fetched stock data has the required columns and rows."""
    if data is None:
        raise ValueError(f"No data returned for {symbol}")
    if data.empty:
        raise ValueError(f"Empty dataset returned for {symbol}")
    if len(data) < 2:
        raise ValueError(f"Insufficient data for {symbol}: need at least 2 rows")
    required_cols = {"Open", "High", "Low", "Close", "Volume"}
    missing = required_cols - set(data.columns)
    if missing:
        raise ValueError(f"Missing required columns {missing} for {symbol}")
    return True


def calculate_atr(data, atr_period):
    try:
        data["prev_close"] = data["Close"].shift(1)
        data["tr1"] = data["High"] - data["Low"]
        data["tr2"] = abs(data["High"] - data["prev_close"])
        data["tr3"] = abs(data["Low"] - data["prev_close"])
        data["TR"] = data[["tr1", "tr2", "tr3"]].max(axis=1)
        atr = data["TR"].rolling(window=atr_period, min_periods=1).mean()
        data.drop(["prev_close", "tr1", "tr2", "tr3", "TR"], axis=1, inplace=True)
        return atr
    except Exception as e:
        raise ValueError(f"ATR calculation failed: {e}")


def ut_bot(data, key_value=4, atr_period=21):
    try:
        data = data.copy()
        data["ATR"] = calculate_atr(data, atr_period)
        data["nLoss"] = key_value * data["ATR"]
        data["xATRTrailingStop"] = np.nan
        for i in range(1, len(data)):
            if (
                data["Close"].iloc[i] > data["xATRTrailingStop"].iloc[i - 1]
                and data["Close"].iloc[i - 1] > data["xATRTrailingStop"].iloc[i - 1]
            ):
                data.at[data.index[i], "xATRTrailingStop"] = max(
                    data["xATRTrailingStop"].iloc[i - 1],
                    data["Close"].iloc[i] - data["nLoss"].iloc[i],
                )
            elif (
                data["Close"].iloc[i] < data["xATRTrailingStop"].iloc[i - 1]
                and data["Close"].iloc[i - 1] < data["xATRTrailingStop"].iloc[i - 1]
            ):
                data.at[data.index[i], "xATRTrailingStop"] = min(
                    data["xATRTrailingStop"].iloc[i - 1],
                    data["Close"].iloc[i] + data["nLoss"].iloc[i],
                )
            elif data["Close"].iloc[i] > data["xATRTrailingStop"].iloc[i - 1]:
                data.at[data.index[i], "xATRTrailingStop"] = (
                    data["Close"].iloc[i] - data["nLoss"].iloc[i]
                )
            else:
                data.at[data.index[i], "xATRTrailingStop"] = (
                    data["Close"].iloc[i] + data["nLoss"].iloc[i]
                )
        data["Position"] = 0
        for i in range(1, len(data)):
            if (
                data["Close"].iloc[i - 1] < data["xATRTrailingStop"].iloc[i - 1]
                and data["Close"].iloc[i] > data["xATRTrailingStop"].iloc[i - 1]
            ):
                data.at[data.index[i], "Position"] = 1
            elif (
                data["Close"].iloc[i - 1] > data["xATRTrailingStop"].iloc[i - 1]
                and data["Close"].iloc[i] < data["xATRTrailingStop"].iloc[i - 1]
            ):
                data.at[data.index[i], "Position"] = -1
            else:
                data.at[data.index[i], "Position"] = data["Position"].iloc[i - 1]
        data["Buy"] = (data["Close"] > data["xATRTrailingStop"]) & (
            data["Close"].shift(1) <= data["xATRTrailingStop"].shift(1)
        )
        data["Sell"] = (data["Close"] < data["xATRTrailingStop"]) & (
            data["Close"].shift(1) >= data["xATRTrailingStop"].shift(1)
        )
        data["Buy_Signal"] = np.where(data["Buy"], data["Close"], np.nan)
        data["Sell_Signal"] = np.where(data["Sell"], data["Close"], np.nan)
        return data
    except Exception as e:
        raise ValueError(f"UT Bot calculation failed: {e}")


@st.cache_data
def get_company_info(symbol):
    try:
        st_ticker = yf.Ticker(symbol)
        company_info = st_ticker.get_info()
        PE = company_info.get("trailingPE")
        if PE is not None and isinstance(PE, (int, float)) and PE > 0:
            return round(PE, 1)
        return "N/A"
    except Exception:
        return "N/A"


def create_mplfinance_chart(data, symbol, key_value, atr_period, pe="N/A"):
    """
    Enhanced UT-Bot candlestick chart:
      - Swing high/low support & resistance levels
      - Volume-spike markers
      - Trend background bands
      - BUY/SELL labels and breakout-candle highlight
      - Informative header (PE, trend, volatility, last signal)
    """
    chart_data = data.copy()
    chart_data["Date"] = pd.to_datetime(chart_data["Date"])
    chart_data.set_index("Date", inplace=True)

    n = len(chart_data)
    price_range = chart_data["High"].max() - chart_data["Low"].min()
    offset = price_range * 0.012

    # Swing highs / lows (recent pivots)
    win = 7
    pivot_high = chart_data["High"].rolling(win * 2 + 1, center=True).max()
    pivot_low = chart_data["Low"].rolling(win * 2 + 1, center=True).min()
    is_swing_high = chart_data["High"] == pivot_high
    is_swing_low = chart_data["Low"] == pivot_low
    swing_highs = chart_data.loc[is_swing_high, "High"].dropna().tail(2).tolist()
    swing_lows = chart_data.loc[is_swing_low, "Low"].dropna().tail(2).tolist()

    # Volume spike detection
    vol_mean = chart_data["Volume"].rolling(20).mean()
    spike_mask = chart_data["Volume"] > 1.8 * vol_mean
    vol_spike = np.where(spike_mask, chart_data["Volume"], np.nan)

    # Offset signal markers
    buy_marker = chart_data["Buy_Signal"] - offset * 1.5
    sell_marker = chart_data["Sell_Signal"] + offset * 1.5

    ap0 = [
        mpf.make_addplot(
            chart_data["xATRTrailingStop"], color="#444444", width=0.7, alpha=0.55
        ),
        mpf.make_addplot(
            buy_marker, type="scatter", markersize=110, marker="^", color="#0a7d2c"
        ),
        mpf.make_addplot(
            sell_marker, type="scatter", markersize=110, marker="v", color="#b3001b"
        ),
        mpf.make_addplot(
            vol_spike,
            panel=1,
            type="scatter",
            marker="o",
            markersize=22,
            color="#ff8c00",
        ),
    ]

    current_price = round(chart_data["Close"].iloc[-1], 2)
    PE = pe

    # Trend, volatility, last signal
    last_pos = chart_data["Position"].iloc[-1]
    trend = "Bullish" if last_pos == 1 else "Bearish"
    atr_series = (
        chart_data["nLoss"] / float(key_value) if key_value else chart_data["nLoss"]
    )
    volatility = "High" if atr_series.iloc[-1] > atr_series.mean() else "Low"

    last_buy_idx = chart_data["Buy_Signal"].last_valid_index()
    last_sell_idx = chart_data["Sell_Signal"].last_valid_index()
    last_signal = "—"
    last_sig_pos = None
    last_sig_color = None
    if last_buy_idx is not None and (
        last_sell_idx is None or last_buy_idx > last_sell_idx
    ):
        last_signal = f"Buy @ ₹{chart_data.loc[last_buy_idx, 'Buy_Signal']:.2f}"
        last_sig_pos = chart_data.index.get_loc(last_buy_idx)
        last_sig_color = "#0a7d2c"
    elif last_sell_idx is not None:
        last_signal = f"Sell @ ₹{chart_data.loc[last_sell_idx, 'Sell_Signal']:.2f}"
        last_sig_pos = chart_data.index.get_loc(last_sell_idx)
        last_sig_color = "#b3001b"

    # Stronger candle colors
    mc = mpf.make_marketcolors(
        up="#0a7d2c",
        down="#b3001b",
        edge={"up": "#085c20", "down": "#7a0013"},
        wick={"up": "#0a7d2c", "down": "#b3001b"},
        volume={"up": "#0a7d2c", "down": "#b3001b"},
    )
    my_style = mpf.make_mpf_style(
        base_mpf_style="charles",
        marketcolors=mc,
        gridstyle=":",
        gridcolor="#cccccc",
        rc={"font.size": 10, "axes.titlesize": 12, "ytick.labelsize": 11},
    )

    fig, axes = mpf.plot(
        chart_data,
        type="candle",
        style=my_style,
        addplot=ap0,
        ylabel="Price",
        figsize=(12, 7.5),
        volume=True,
        returnfig=True,
        warn_too_much_data=10000,
        show_nontrading=False,
        update_width_config={
            "candle_linewidth": 0.9,
            "candle_width": 0.7,
            "volume_width": 0.55,
        },
    )

    ax_price = axes[0]
    ax_vol = axes[2] if len(axes) > 2 else None

    # Constrain x-axis to actual data range
    for ax in (ax_price, ax_vol):
        if ax is None:
            continue
        ax.set_xlim(-0.5, n - 0.5)
        ax.margins(x=0.02)
        ax.autoscale(enable=True, axis="x", tight=True)

    # Lighter grid + bigger price labels
    ax_price.grid(True, alpha=0.25, linewidth=0.5)
    ax_price.tick_params(axis="y", labelsize=11)
    if ax_vol is not None:
        ax_vol.grid(True, alpha=0.2, linewidth=0.5)
        for patch in ax_vol.patches:
            patch.set_alpha(0.32)

    # Trend zones (background shading by SuperTrend direction)
    pos = chart_data["Position"].fillna(0).values
    if len(pos) > 0:
        start = 0
        for i in range(1, len(pos)):
            if pos[i] != pos[start]:
                color = "#d4f5d4" if pos[start] == 1 else "#fbd6d6"
                ax_price.axvspan(
                    start - 0.5, i - 0.5, color=color, alpha=0.18, zorder=0
                )
                start = i
        color = "#d4f5d4" if pos[start] == 1 else "#fbd6d6"
        ax_price.axvspan(start - 0.5, len(pos) - 0.5, color=color, alpha=0.18, zorder=0)

    # Key price levels (recent swing highs/lows)
    seen = set()
    for lvl in swing_highs:
        key = round(lvl, 2)
        if key in seen:
            continue
        seen.add(key)
        ax_price.axhline(lvl, color="#1f6feb", linestyle="--", linewidth=0.8, alpha=0.7)
        ax_price.annotate(
            f"R {lvl:.2f}",
            xy=(n - 1, lvl),
            xytext=(6, 0),
            textcoords="offset points",
            fontsize=8,
            color="#1f6feb",
            va="center",
            ha="left",
            fontweight="bold",
            annotation_clip=False,
        )
    for lvl in swing_lows:
        key = round(lvl, 2)
        if key in seen:
            continue
        seen.add(key)
        ax_price.axhline(lvl, color="#d97706", linestyle="--", linewidth=0.8, alpha=0.7)
        ax_price.annotate(
            f"S {lvl:.2f}",
            xy=(n - 1, lvl),
            xytext=(6, 0),
            textcoords="offset points",
            fontsize=8,
            color="#d97706",
            va="center",
            ha="left",
            fontweight="bold",
            annotation_clip=False,
        )

    # BUY / SELL labels offset from candles
    buy_idx = np.where(chart_data["Buy"].values)[0]
    sell_idx = np.where(chart_data["Sell"].values)[0]
    for i in buy_idx:
        ax_price.annotate(
            "BUY",
            xy=(i, chart_data["Buy_Signal"].iloc[i] - offset * 3),
            ha="center",
            va="top",
            fontsize=7.5,
            fontweight="bold",
            color="#0a7d2c",
        )
    for i in sell_idx:
        ax_price.annotate(
            "SELL",
            xy=(i, chart_data["Sell_Signal"].iloc[i] + offset * 3),
            ha="center",
            va="bottom",
            fontsize=7.5,
            fontweight="bold",
            color="#b3001b",
        )

    # Highlight latest breakout candle
    if last_sig_pos is not None:
        row = chart_data.iloc[last_sig_pos]
        rect = Rectangle(
            (last_sig_pos - 0.5, row["Low"] - offset),
            1.0,
            (row["High"] - row["Low"]) + 2 * offset,
            linewidth=1.6,
            edgecolor=last_sig_color,
            facecolor="none",
            zorder=5,
        )
        ax_price.add_patch(rect)

    # Header text
    display_sym = symbol[:-3] if symbol.endswith((".NS", ".BO")) else symbol
    fig.text(
        0.5,
        0.965,
        f"{display_sym} — ₹{current_price}",
        ha="center",
        fontsize=17,
        fontweight="bold",
    )
    trend_color = "#0a7d2c" if trend == "Bullish" else "#b3001b"
    fig.text(
        0.5,
        0.932,
        f"Trend: {trend}   |   Volatility: {volatility}   |   Last Signal: {last_signal}",
        ha="center",
        fontsize=11,
        color=trend_color,
        fontweight="bold",
    )
    fig.text(
        0.5,
        0.908,
        f"PE {PE}   |   Key {key_value}   |   ATR {atr_period}",
        ha="center",
        fontsize=9,
        color="gray",
    )
    return fig


def create_ema_chart(data, symbol):
    chart_data = data.copy()
    chart_data["Date"] = pd.to_datetime(chart_data["Date"])
    chart_data.set_index("Date", inplace=True)
    chart_data["EMA50"] = chart_data["Close"].ewm(span=50, adjust=False).mean()
    chart_data["EMA200"] = chart_data["Close"].ewm(span=200, adjust=False).mean()
    ap_ema = [
        mpf.make_addplot(chart_data["EMA50"], color="blue", width=0.8),
        mpf.make_addplot(chart_data["EMA200"], color="red", width=0.8),
    ]
    my_style = mpf.make_mpf_style(
        base_mpf_style="charles", rc={"font.size": 10, "axes.titlesize": 12}
    )
    fig, axes = mpf.plot(
        chart_data,
        type="candle",
        style=my_style,
        addplot=ap_ema,
        title=f"{symbol[:-3]} (50 & 200 EMA)",
        ylabel="Price",
        figsize=(12, 7),
        volume=True,
        returnfig=True,
        warn_too_much_data=10000,
    )
    return fig


def _color_signal(val):
    if val == "BUY":
        return "color: green; font-weight: bold"
    elif val == "SELL":
        return "color: red; font-weight: bold"
    elif val == "LONG":
        return "color: #6fd06f;"
    elif val == "SHORT":
        return "color: #ff7f7f;"
    return "color: #6c757d;"


def _color_match_signal(val):
    if val in ["BUY", "LONG"]:
        return "color: #28a745; font-weight: bold"
    return ""


def main():
    if "page" not in st.session_state:
        st.session_state.page = "dashboard"
    if "symbol_to_analyze" not in st.session_state:
        st.session_state["symbol_to_analyze"] = "PRECWIRE"
    if "suffix_to_use" not in st.session_state:
        st.session_state["suffix_to_use"] = ".NS"

    st.markdown(
        '<p class="title-font">📈 UT Bot Stock Analysis & Screener</p>',
        unsafe_allow_html=True,
    )

    # Global screener sidebar (filters + About) — always visible
    _render_screener_sidebar()

    # Pre-load screener data so the Tab 1 dropdown is available immediately.
    # This is lazy: it only fetches once per session (cached in session_state).
    get_screener_data_cached()

    # Build screened_options without iterrows (vectorised)
    screened_options = []
    if "screener_data" in st.session_state:
        _sd = st.session_state.screener_data
        if not _sd.empty and {"nsecode", "per_chg"}.issubset(_sd.columns):
            _mchg = st.session_state.get("min_change_filter", 0.3)
            _df = _sd[_sd["per_chg"] >= _mchg].sort_values("per_chg", ascending=False)
            screened_options = (
                _df["nsecode"] + " (" + _df["per_chg"].round(1).astype(str) + "%)"
            ).tolist()

    # Main Tabs for the Application
    main_tab1, main_tab2, main_tab3, main_tab4, main_tab5 = st.tabs(
        ["📊 Stock Analysis", "🔍 Screener", "📝 Notes", "📜 History", "📸 Snaps"]
    )

    with main_tab1:
        # ── Toolbar row ──────────────────────────────────────────────────────
        st.markdown('<div class="toolbar-row">', unsafe_allow_html=True)
        # Columns: symbol, exchange, start, end, run
        tc1, tc2, tc3, tc4, tc5 = st.columns([2.5, 0.9, 1.5, 1.5, 0.8])

        with tc1:
            if "symbol_input_key" not in st.session_state:
                st.session_state["symbol_input_key"] = st.session_state.get(
                    "symbol_to_analyze", "PRECWIRE"
                )
            symbol_input = (
                st.text_input(
                    "Symbol",
                    placeholder="STOCK CODE",
                    key="symbol_input_key",
                    label_visibility="collapsed",
                )
                .upper()
                .strip()
            )

        with tc2:
            ext_idx = ["None", ".NS", ".BO"].index(st.session_state["suffix_to_use"])
            extension = st.selectbox(
                "Exchange",
                options=["None", ".NS", ".BO"],
                index=ext_idx,
                key="suffix_select",
                label_visibility="collapsed",
            )

        with tc3:
            start_date = st.date_input(
                "Start",
                value=_trading_days_before(datetime.now() + timedelta(days=1), 210),
                max_value=datetime.now(),
                label_visibility="collapsed",
            )

        with tc4:
            end_date = st.date_input(
                "End",
                value=datetime.now() + timedelta(days=1),
                max_value=datetime.now() + timedelta(days=1),
                label_visibility="collapsed",
            )

        with tc5:
            st.markdown("<div style='margin-top:1px'>", unsafe_allow_html=True)
            run_btn = st.button("▶ Run", type="primary", use_container_width=True)
            st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("</div>", unsafe_allow_html=True)

        # ── Screener quick-select (clearly visible below the toolbar) ───────────
        def _on_quick_select():
            sel = st.session_state.get("quick_select_box", "")
            if sel and sel != "— Pick a screened stock —":
                st.session_state.symbol_input_key = sel.split(" ")[0]

        _qs_options = ["— Pick a screened stock —"] + screened_options
        st.selectbox(
            "📋 Pick from screened stocks",
            _qs_options,
            key="quick_select_box",
            on_change=_on_quick_select,
        )

        # ── Advanced Settings ────────────────────────────────────────────────
        with st.expander("⚙️ Advanced Settings", expanded=False):
            adv_col1, adv_col2, adv_col3 = st.columns([1, 1, 2])
            with adv_col1:
                key_value = st.slider("Key Value", 1.0, 10.0, 4.0, 0.5)
            with adv_col2:
                atr_period = st.slider("ATR Period", 5, 50, 21)

        # ── Persist state ────────────────────────────────────────────────────
        st.session_state["symbol_to_analyze"] = symbol_input
        st.session_state["suffix_to_use"] = extension

        full_symbol = symbol_input
        if extension != "None" and not symbol_input.endswith(extension):
            full_symbol = f"{symbol_input}{extension}"

        # Screener.in sidebar shortcut
        if symbol_input:
            st.sidebar.link_button(
                "🔍 Screener.in", f"https://www.screener.in/company/{symbol_input}/"
            )

        # ── Analysis on Run ─────────────────────────────────────────────────
        if run_btn:
            if not symbol_input:
                st.warning("⚠️ Please enter a stock symbol.")
            else:
                try:
                    with st.spinner(f"Fetching data for **{full_symbol}**…"):
                        data = fetch_stock_data(
                            full_symbol,
                            start_date.strftime("%Y-%m-%d"),
                            end_date.strftime("%Y-%m-%d"),
                        )
                        validate_stock_data(data, full_symbol)
                        analyzed_data = ut_bot(data, key_value, atr_period)

                    # Company info (one yfinance call per Run click)
                    with st.spinner("Loading company info…"):
                        try:
                            info = yf.Ticker(full_symbol).info
                            company_name = info.get("longName") or full_symbol
                            pe_val = info.get("trailingPE")
                            market_cap_val = info.get("marketCap")
                            PE = (
                                round(pe_val, 1)
                                if pe_val
                                and isinstance(pe_val, (int, float))
                                and pe_val > 0
                                else "N/A"
                            )
                            market_cap_crores = (
                                market_cap_val / 1e7 if market_cap_val else None
                            )
                        except Exception:
                            company_name = full_symbol
                            PE = "N/A"
                            pe_val = None
                            market_cap_crores = None

                    # ── Metrics ──────────────────────────────────────────────
                    current_price = round(analyzed_data["Close"].iloc[-1], 2)
                    if len(analyzed_data) >= 2:
                        price_change = round(
                            analyzed_data["Close"].iloc[-1]
                            - analyzed_data["Close"].iloc[-2],
                            2,
                        )
                        price_change_pct = round(
                            (price_change / analyzed_data["Close"].iloc[-2]) * 100, 2
                        )
                    else:
                        price_change = price_change_pct = 0.0

                    latest_position = analyzed_data["Position"].iloc[-1]
                    position_text = (
                        "Long"
                        if latest_position == 1
                        else "Short"
                        if latest_position == -1
                        else "Neutral"
                    )
                    trailing_stop = round(analyzed_data["xATRTrailingStop"].iloc[-1], 2)

                    # Determine signal before displaying
                    recent_data = analyzed_data.tail(13)
                    buy_sig = recent_data[recent_data["Buy"]]
                    sell_sig = recent_data[recent_data["Sell"]]
                    if not buy_sig.empty:
                        latest_signal = "BUY"
                    elif not sell_sig.empty:
                        latest_signal = "SELL"
                    elif position_text in ("Long", "Short"):
                        latest_signal = position_text.upper()
                    else:
                        latest_signal = "NEUTRAL"

                    # Header band
                    sig_color = {
                        "BUY": "#34d399",
                        "LONG": "#60a5fa",
                        "SELL": "#f87171",
                        "SHORT": "#fbbf24",
                    }.get(latest_signal, "#9ca3af")
                    st.markdown(
                        f"""
                        <div style="display:flex; align-items:center; gap:12px;
                                    padding:10px 14px; border-radius:10px;
                                    background:#1e2130; margin-bottom:8px;">
                          <span style="font-size:18px; font-weight:700;">{company_name}</span>
                          <span style="font-size:22px; font-weight:800; color:#e2e8f0;">
                              ₹{current_price:,}
                          </span>
                          <span style="font-size:13px; color:{"#34d399" if price_change >= 0 else "#f87171"};">
                              {"▲" if price_change >= 0 else "▼"} {abs(price_change)} ({abs(price_change_pct)}%)
                          </span>
                          <span style="margin-left:auto; background:{sig_color}22;
                                       color:{sig_color}; border:1px solid {sig_color}55;
                                       border-radius:8px; padding:3px 14px;
                                       font-weight:700; font-size:14px;">
                              {latest_signal}
                          </span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    m_col1, m_col2, m_col3, m_col4, m_col5 = st.columns(5)
                    m_col1.metric("PE Ratio", PE)
                    m_col2.metric("Position", position_text)
                    m_col3.metric("Trail Stop", f"₹{trailing_stop}")
                    m_col4.metric("Key Value", key_value)
                    m_col5.metric("ATR Period", atr_period)

                    # ── Charts ───────────────────────────────────────────────
                    tab1, tab2 = st.tabs(["📈 UT Bot", "📉 EMA 50/200"])

                    with tab1:
                        fig = create_mplfinance_chart(
                            analyzed_data, full_symbol, key_value, atr_period, pe=PE
                        )
                        st.pyplot(fig, use_container_width=True)
                        # Save snap silently
                        try:
                            _buf = io.BytesIO()
                            fig.savefig(
                                _buf, format="png", bbox_inches="tight", dpi=100
                            )
                            _buf.seek(0)
                            save_snap_image(full_symbol, _buf.read())
                            _buf.close()
                        except Exception as _snap_err:
                            print(f"Snap save error: {_snap_err}")
                        plt.close(fig)

                    with tab2:
                        ema_fig = create_ema_chart(analyzed_data, full_symbol)
                        st.pyplot(ema_fig, use_container_width=True)
                        plt.close(ema_fig)

                    # ── Recent signals ───────────────────────────────────────
                    if not buy_sig.empty or not sell_sig.empty:
                        st.markdown("**Recent signals (last 13 bars)**")
                        sig_rows = []
                        for _, r in buy_sig.iterrows():
                            sig_rows.append(
                                f"🟢 **Buy** — {r['Date'].strftime('%d %b')} @ ₹{round(r['Close'], 2):,}"
                            )
                        for _, r in sell_sig.iterrows():
                            sig_rows.append(
                                f"🔴 **Sell** — {r['Date'].strftime('%d %b')} @ ₹{round(r['Close'], 2):,}"
                            )
                        for row_txt in sig_rows:
                            st.markdown(row_txt)

                    # ── Save to history ──────────────────────────────────────
                    if latest_signal != "NEUTRAL":
                        try:
                            save_stock_history(
                                symbol=full_symbol,
                                signal=latest_signal,
                                price=current_price,
                                pe=pe_val,
                                market_cap=market_cap_crores,
                            )
                        except Exception as db_err:
                            st.sidebar.error(f"History log failed: {db_err}")

                except Exception as e:
                    st.error(f"❌ {e}")

    with main_tab2:
        render_screener_tab()

    with main_tab3:
        _render_notes_tab()

    with main_tab4:
        _render_history_tab()

    with main_tab5:
        _render_snaps_tab()

    # Quick-access links at bottom of each relevant tab
    _links = [
        (
            "🚀 Stocky Mind Screener",
            "https://chartink.com/screener/stocks-trading-within-25-of-their-52-week-high-omkar-banne",
        ),
        ("📊 Multi-Year Breakout", "https://chartink.com/screener/multi-year-breakout"),
    ]
    for _tab in (main_tab1, main_tab2):
        with _tab:
            st.divider()
            _lc = st.columns(len(_links))
            for _col, (_lbl, _url) in zip(_lc, _links):
                _col.link_button(_lbl, _url, use_container_width=True)


if __name__ == "__main__":
    main()
