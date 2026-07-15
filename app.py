import streamlit as st
import pandas as pd
import yfinance as yf
import matplotlib.pyplot as plt
import numpy as np

if not hasattr(np, "NaN"):
    np.NaN = np.nan
import mplfinance as mpf
from bs4 import BeautifulSoup as bs
from datetime import date, datetime, timedelta
import time
import requests
import io

# import base64
# import streamlit.components.v1 as components
import psycopg2
import re
import os
from gpt_notes import GPTNotesDB, GPTNotesUI

# ... (rest of imports)

# Set page configuration
st.set_page_config(
    page_title="Stock Analysis",
    page_icon="💹",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Custom CSS for compact UI and alignment
st.markdown(
    """
    <style>
    .main .block-container {
        padding-top: 2rem;
        padding-bottom: 1rem;
        max-width: 95%;
    }
    .title-font {
        font-size: 22px !important;
        font-weight: bold;
        margin-bottom: 0.5rem;
    }
    [data-testid="stMetricValue"] {
        font-size: 22px !important;
    }
    .price-change-font {
        font-size: 22px !important;
        font-weight: bold;
    }
    [data-testid="stMetricLabel"] {
        font-size: 12px !important;
    }
    div[data-testid="stExpander"] div[role="button"] p {
        font-size: 14px;
        font-weight: bold;
    }
    /* Reduce vertical padding in columns */
    div[data-testid="column"] {
        padding: 0 5px;
    }
    /* Styling for the input-group look */
    div.stTextInput > label, div.stSelectbox > label {
        display: none;
    }
    .stButton > button {
        width: 100%;
        margin-top: 0px;
    }
    iframe {
        border-radius: 10px;
        border: none;
    }
    /* Auto-uppercase visual display for the Stock Code input */
    input[placeholder="Stock Code"] {
        text-transform: uppercase;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def save_watchlist(symbol, conn):
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS Watchlist (
                    symbol TEXT PRIMARY KEY,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute(
                "INSERT INTO Watchlist (symbol) VALUES (%s) ON CONFLICT (symbol) DO NOTHING",
                (symbol.upper(),),
            )
            conn.commit()
    except Exception as e:
        conn.rollback()
        print("Watchlist Error:", e)


def get_watchlist(conn):
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT symbol FROM Watchlist ORDER BY symbol ASC")
            return [row[0] for row in cur.fetchall()]
    except Exception:
        return []


def delete_from_watchlist(symbol, conn):
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM Watchlist WHERE symbol = %s", (symbol.upper(),))
            conn.commit()
    except Exception as e:
        conn.rollback()
        print("Delete Watchlist Error:", e)


_DB_CONN = None


def _open_db_connection():
    """Open a fresh PostgreSQL connection with retry, run startup setup."""
    global _DB_CONN
    last_err = None
    for attempt in range(5):
        try:
            _DB_CONN = psycopg2.connect(
                os.environ.get("DATABASE_URL"), connect_timeout=10
            )
            with _DB_CONN.cursor() as cur:
                cur.execute("SET TIME ZONE 'Asia/Kolkata';")
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS StockHistory (
                        symbol TEXT PRIMARY KEY,
                        latest_signal TEXT,
                        price NUMERIC,
                        pe NUMERIC,
                        market_cap NUMERIC,
                        date_checked TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_date_checked
                    ON StockHistory(date_checked DESC);
                """)
                cur.execute("""
                    ALTER TABLE StockHistory
                    ADD COLUMN IF NOT EXISTS price NUMERIC,
                    ADD COLUMN IF NOT EXISTS pe NUMERIC,
                    ADD COLUMN IF NOT EXISTS market_cap NUMERIC;
                """)
            _DB_CONN.commit()
            return _DB_CONN
        except Exception as e:
            last_err = e
            if attempt < 4:
                time.sleep(2)
    raise RuntimeError(f"Failed to connect to PostgreSQL: {last_err}")


def get_db_connection():
    """
    Return a live PostgreSQL connection. Re-opens if the cached one
    is closed or unhealthy. This protects against `connection already closed`
    errors that happen when a long-lived connection is dropped server-side.
    """
    global _DB_CONN
    try:
        if _DB_CONN is None or _DB_CONN.closed:
            return _open_db_connection()
        with _DB_CONN.cursor() as cur:
            cur.execute("SELECT 1")
        return _DB_CONN
    except Exception:
        try:
            if _DB_CONN is not None:
                _DB_CONN.close()
        except Exception:
            pass
        return _open_db_connection()


def save_stock_history(symbol, signal, price=None, conn=None, pe=None, market_cap=None):
    """
    Insert or update stock history record. Reconnects automatically if the
    cached connection is closed. Stores the latest closing price, PE and
    market cap so the Position Matches table can show them without re-fetching.
    """

    # Normalize symbol by removing common suffixes
    clean_symbol = symbol.upper()
    for suffix in [".NS", ".BO"]:
        if clean_symbol.endswith(suffix):
            clean_symbol = clean_symbol[: -len(suffix)]

    # Always grab a guaranteed-live connection
    conn = get_db_connection()

    try:
        with conn.cursor() as cur:
            # 1️⃣ Ensure table exists
            cur.execute("""
                CREATE TABLE IF NOT EXISTS StockHistory (
                    symbol TEXT PRIMARY KEY,
                    latest_signal TEXT,
                    price NUMERIC,
                    date_checked TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # 2️⃣ Ensure index exists (for fast ordering/cleanup)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_date_checked
                ON StockHistory(date_checked DESC);
            """)

            # 3️⃣ Ensure columns exist for older tables
            cur.execute("""
                ALTER TABLE StockHistory
                ADD COLUMN IF NOT EXISTS price NUMERIC,
                ADD COLUMN IF NOT EXISTS pe NUMERIC,
                ADD COLUMN IF NOT EXISTS market_cap NUMERIC;
            """)

            # 4️⃣ Insert or Update (UPSERT)
            cur.execute(
                """
                INSERT INTO StockHistory (symbol, latest_signal, price, pe, market_cap, date_checked)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (symbol)
                DO UPDATE SET
                    latest_signal = EXCLUDED.latest_signal,
                    price = EXCLUDED.price,
                    pe = EXCLUDED.pe,
                    market_cap = EXCLUDED.market_cap,
                    date_checked = EXCLUDED.date_checked;
            """,
                (
                    clean_symbol,
                    signal.upper(),
                    float(price) if price is not None else None,
                    float(pe) if pe is not None else None,
                    float(market_cap) if market_cap is not None else None,
                ),
            )

            # 4️⃣ Keep only latest 100 records
            cur.execute("""
                DELETE FROM StockHistory
                WHERE symbol NOT IN (
                    SELECT symbol FROM StockHistory
                    ORDER BY date_checked DESC
                    LIMIT 400
                );
            """)

        conn.commit()

    except Exception as e:
        conn.rollback()
        print("Database Error:", e)


@st.cache_data(ttl=60, show_spinner=False)
def get_stock_history():
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT symbol, latest_signal, price, date_checked FROM StockHistory ORDER BY date_checked DESC;"
            )
            return cur.fetchall()
    except Exception as e:
        print(f"Fetch History Error: {e}")
        return []


@st.cache_data(ttl=300, show_spinner=False)
def get_matching_stocks():
    """
    Returns stocks that appear in both Notes and Search History with BUY/LONG
    signals. PE and Market Cap are read from the DB (written during Analyze),
    so no yfinance calls are made here.
    """
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    n.stock_symbol,
                    h.latest_signal,
                    h.price,
                    h.pe,
                    h.market_cap,
                    h.date_checked
                FROM gpt_notes n
                JOIN StockHistory h
                    ON SPLIT_PART(UPPER(n.stock_symbol), ' ', 1) = UPPER(h.symbol)
                WHERE h.latest_signal IN ('BUY', 'LONG')
                  AND (n.archived IS NULL OR n.archived = FALSE)
                ORDER BY h.date_checked DESC
                LIMIT 20;
            """)
            rows = cur.fetchall()

        result = []
        for row in rows:
            stock_symbol, signal, price, pe, market_cap, date_checked = row
            symbol = stock_symbol.split()[0].upper()

            # Skip entries that don't look like real stock tickers
            if not re.match(r"^[A-Z][A-Z0-9.]*$", symbol) or len(symbol) > 20:
                continue

            score = None
            m = re.search(r"([\d.]+)/10", stock_symbol)
            if m:
                score = float(m.group(1))

            price_str = f"₹{float(price):,.0f}" if price is not None else ""
            pe_str = f"{float(pe):.1f}" if pe is not None else ""
            market_cap_str = f"₹{float(market_cap):,.0f} Cr" if market_cap is not None else ""

            result.append(
                {
                    "Symbol": symbol,
                    "Score": score if score is not None else "",
                    "Signal": signal,
                    "Price": price_str,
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
                        time.sleep(backoff * (2 ** attempt))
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
                    response = s.post(process_url, headers=headers, data=condition, timeout=15)
                    response.raise_for_status()
                    break
                except requests.exceptions.RequestException as e:
                    last_err = e
                    if attempt < max_retries - 1:
                        time.sleep(backoff * (2 ** attempt))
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


def render_screener_tab():
    st.sidebar.title("⚙️ Screener Filters")
    min_change = st.sidebar.slider(
        "Minimum Change (%)",
        min_value=0.0,
        max_value=10.0,
        value=0.3,
        step=0.1,
        key="min_change_filter",
        help="Filter stocks by minimum percentage change",
    )

    show_count = st.sidebar.number_input(
        "Show Top N Stocks",
        min_value=5,
        max_value=100,
        value=30,
        step=5,
        help="Number of stocks to display",
    )

    st.sidebar.markdown("---")
    st.sidebar.markdown("### 🪙   About Screener")
    st.sidebar.info(
        "Find stocks showing strong long-term momentum and liquidity. It "
        "selects shares with high monthly RSI, positive MACD, sufficient"
        " price, volume, and market value. It also checks if recent MACD "
        " values are breaking above their highest level from the past 35 "
        "months, signaling potential bullish strength."
        " \n\n\n"
        " ~Sudarshan Poojary"
    )

    with st.spinner("🔍 Scanning stocks..."):
        stock_data = get_screener_data_cached()

    if not stock_data.empty:
        try:
            required_cols = ["nsecode", "per_chg", "close"]
            if all(col in stock_data.columns for col in required_cols):
                filtered_stocks = stock_data[stock_data["per_chg"] >= min_change][
                    required_cols
                ].copy()

                if not filtered_stocks.empty:
                    filtered_stocks = filtered_stocks.sort_values(
                        "per_chg", ascending=False
                    ).head(show_count)

                    st.success(
                        f"✅ Found {len(filtered_stocks)} stocks matching our criteria"
                    )

                    col1, col2, col3, col4 = st.columns(4)

                    with col1:
                        st.metric(" 📊 Total Stocks", len(filtered_stocks), delta=None)

                    with col2:
                        avg_change = filtered_stocks["per_chg"].mean()
                        st.metric(
                            " 📈 Avg Change",
                            f"{avg_change:.2f}%",
                            delta=f"+{avg_change:.2f}%",
                        )

                    with col3:
                        max_change = filtered_stocks["per_chg"].max()
                        st.metric(
                            " 🔝 Top Gainer",
                            f"{max_change:.2f}%",
                            delta=f"+{max_change:.2f}%",
                        )

                    with col4:
                        min_price = filtered_stocks["close"].min()
                        max_price = filtered_stocks["close"].max()
                        st.metric(
                            "💰 Price Range",
                            f"₹{min_price:.0f} - ₹{max_price:.0f}",
                            delta=None,
                        )

                    display_df = filtered_stocks.copy()
                    display_df.columns = ["Stock Code", "Change (%)", "Close Price (₹)"]
                    display_df["Change (%)"] = display_df["Change (%)"].round(2)
                    display_df["Close Price (₹)"] = display_df["Close Price (₹)"].round(
                        2
                    )
                    display_df.insert(0, "Rank", range(1, len(display_df) + 1))

                    def color_change(val):
                        if val > 4.5:
                            color = "#28a745"
                        elif val > 2.95:
                            color = "#17a2b8"
                        else:
                            color = "#6c757d"
                        return f"color: {color}; font-weight: bold"

                    styled_df = display_df.style.map(
                        color_change, subset=["Change (%)"]
                    ).format({"Change (%)": "{:.2f}%", "Close Price (₹)": "₹{:.2f}"})

                    st.dataframe(
                        styled_df, use_container_width=True, hide_index=True, height=400
                    )

                    col1, col2 = st.columns([1, 4])

                    with col1:
                        csv = filtered_stocks.to_csv(index=False)
                        st.download_button(
                            label="📥 Download CSV",
                            data=csv,
                            file_name=f"stock_screener_{date.today()}.csv",
                            mime="text/csv",
                            use_container_width=True,
                        )

                    with col2:
                        st.caption("💡 Data refreshes every 5 minutes.")

                else:
                    st.warning(
                        f"⚠️ No stocks found with change > {min_change}%. Try lowering the filter."
                    )
            else:
                st.error("❌ Data format error. Please refresh and try again.")

        except Exception as e:
            st.error(f"❌ Error processing data: {str(e)}")
    else:
        st.error("❌ Unable to fetch stock data. Please check your connection.")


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
                threads=True,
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
            return data
        except requests.exceptions.RequestException as e:
            last_err = e
            st.warning(f"Network attempt {attempt + 1} failed for {symbol}: {e}")
        except Exception as e:
            last_err = e
            st.warning(f"Fetch attempt {attempt + 1} failed for {symbol}: {e}")
        if attempt < retries - 1:
            time.sleep(delay * (2 ** attempt))
    raise Exception(f"Failed to fetch data for {symbol} after {retries} attempts: {last_err}")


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


def create_mplfinance_chart(data, symbol, key_value, atr_period):
    """
    Cleaner UT-Bot candlestick chart:
      - Full-width candles (no future-date padding)
      - Right-side price annotation (no axis distortion)
      - Faded SuperTrend line + grouped trend background bands
      - Volume with spike highlighting + 20-bar MA
      - Only the last 5 Buy/Sell signals shown
      - Dashed last-price line, light grid, clean spines
      - Compact informative header
    """
    chart_data = data.copy()
    chart_data.index = pd.to_datetime(chart_data["Date"])
    chart_data = chart_data.drop(columns=["Date"])
    n = len(chart_data)

    # ── Limit signal markers to last 5 of each kind ────────────
    buy_recent = chart_data["Buy_Signal"].dropna().tail(5)
    sell_recent = chart_data["Sell_Signal"].dropna().tail(5)
    buy_plot = pd.Series(np.nan, index=chart_data.index)
    sell_plot = pd.Series(np.nan, index=chart_data.index)
    buy_plot.loc[buy_recent.index] = buy_recent
    sell_plot.loc[sell_recent.index] = sell_recent

    # ── Build addplots ─────────────────────────────────────────
    aps = [
        mpf.make_addplot(
            chart_data["xATRTrailingStop"],
            color="black",
            width=0.8,
            alpha=0.5,
        ),
    ]
    if buy_plot.notna().any():
        aps.append(
            mpf.make_addplot(
                buy_plot,
                type="scatter",
                markersize=55,
                marker="^",
                color="green",
            )
        )
    if sell_plot.notna().any():
        aps.append(
            mpf.make_addplot(
                sell_plot,
                type="scatter",
                markersize=55,
                marker="v",
                color="red",
            )
        )

    # ── Style: strong up/down candle colours ──────────────────
    mc = mpf.make_marketcolors(
        up="green",
        down="red",
        edge={"up": "green", "down": "red"},
        wick={"up": "green", "down": "red"},
        volume="in",
    )
    my_style = mpf.make_mpf_style(
        base_mpf_style="charles",
        marketcolors=mc,
        rc={"font.size": 10, "axes.titlesize": 12},
        gridstyle=":",
        gridcolor="lightgray",
    )

    fig, axes = mpf.plot(
        chart_data,
        type="candle",
        style=my_style,
        addplot=aps,
        ylabel="Price",
        figsize=(13, 7),
        volume=True,
        returnfig=True,
        warn_too_much_data=10000,
        update_width_config=dict(candle_width=0.8),
        tight_layout=True,
    )

    ax_price = axes[0]
    ax_vol = axes[2] if len(axes) > 2 else axes[1]

    # ── Trend background bands (grouped, no per-candle stripes)
    trend = (chart_data["Close"] > chart_data["xATRTrailingStop"]).astype(int)
    seg_id = (trend != trend.shift()).cumsum()
    for _, seg in chart_data.groupby(seg_id):
        is_up = trend.loc[seg.index].iloc[0] == 1
        color = "green" if is_up else "red"
        start = chart_data.index.get_loc(seg.index[0])
        end = chart_data.index.get_loc(seg.index[-1])
        ax_price.axvspan(start - 0.5, end + 0.5, color=color, alpha=0.03, zorder=0)

    # ── Tight x-axis (no future padding) ──────────────────────
    ax_price.set_xlim(-0.5, n - 0.5)
    ax_vol.set_xlim(-0.5, n - 0.5)
    ax_price.autoscale(enable=True, axis="y", tight=False)

    # ── Last price line + right-side annotation ───────────────
    last_price = float(chart_data["Close"].iloc[-1])
    ax_price.axhline(
        last_price, linestyle="--", alpha=0.3, color="dimgray", linewidth=1
    )
    ax_price.annotate(
        f"₹{last_price:,.2f}",
        xy=(n - 1, last_price),
        xytext=(8, 0),
        textcoords="offset points",
        va="center",
        fontsize=9,
        color="dimgray",
        bbox=dict(
            boxstyle="round,pad=0.2", fc="white", ec="dimgray", lw=0.5, alpha=0.8
        ),
    )

    # ── Cleaner spines, grid, ticks ───────────────────────────
    for ax in (ax_price, ax_vol):
        ax.grid(True, alpha=0.2)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.tick_params(labelsize=10)

    # ── Header: SYMBOL — ₹PRICE  |  Trend / Volatility / Last Signal
    trend_label = "Bullish" if trend.iloc[-1] == 1 else "Bearish"
    returns = chart_data["Close"].pct_change().dropna()
    if len(returns) >= 20:
        ratio = returns.tail(20).std() / (returns.std() or 1e-9)
        vol_label = "High" if ratio > 1.3 else ("Low" if ratio < 0.7 else "Normal")
    else:
        vol_label = "Normal"

    last_buy = chart_data["Buy_Signal"].dropna()
    last_sell = chart_data["Sell_Signal"].dropna()
    last_buy_idx = last_buy.index[-1] if len(last_buy) else None
    last_sell_idx = last_sell.index[-1] if len(last_sell) else None
    if last_buy_idx is not None and (
        last_sell_idx is None or last_buy_idx > last_sell_idx
    ):
        last_sig = f"Buy @ ₹{last_buy.iloc[-1]:,.2f}"
    elif last_sell_idx is not None:
        last_sig = f"Sell @ ₹{last_sell.iloc[-1]:,.2f}"
    else:
        last_sig = "—"

    display_sym = symbol[:-3] if symbol.endswith((".NS", ".BO")) else symbol
    PE = get_company_info(symbol)

    fig.text(
        0.5,
        0.965,
        f"{display_sym} — ₹{last_price:,.2f}",
        ha="center",
        fontsize=16,
        fontweight="bold",
    )
    fig.text(
        0.5,
        0.935,
        f"Trend: {trend_label}  |  Volatility: {vol_label}  |  Last Signal: {last_sig}",
        ha="center",
        fontsize=11,
        color="gray",
    )
    fig.text(
        0.5,
        0.910,
        f"PE {PE}   ·   Key {key_value}   ·   ATR {atr_period}",
        ha="center",
        fontsize=9.5,
        color="lightslategray",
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


@st.cache_resource
def _get_notes_ui():
    """Cached once per session — avoids reconnecting and re-migrating on every render."""
    db = GPTNotesDB()
    return GPTNotesUI(db)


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

    # Initialize session state for symbol if not exists
    if "symbol_to_analyze" not in st.session_state:
        st.session_state["symbol_to_analyze"] = ""
    if "suffix_to_use" not in st.session_state:
        st.session_state["suffix_to_use"] = ".NS"

    st.markdown(
        '<p class="title-font">📈 UT Bot Stock Analysis & Screener</p>',
        unsafe_allow_html=True,
    )

    # Main Tabs for the Application
    main_tab1, main_tab2, main_tab3, main_tab4 = st.tabs(
        ["Stock Analysis", "Multi-Year BO Stocks", "Notes", "History"]
    )

    with main_tab1:
        # Top Filter Bar
        filter_col1, filter_col2, filter_col3, filter_col4, filter_col5 = st.columns(
            [2.5, 1, 1.5, 1.5, 1]
        )

        with filter_col1:
            # Stock symbol input and suffix selector side-by-side
            sub_col1, sub_col2 = st.columns([2, 1])
            with sub_col1:
                # Fetch screened stocks for drop-down
                screened_stocks_data = []
                try:
                    stock_data = get_screener_data_cached()
                    if (
                        not stock_data.empty
                        and "nsecode" in stock_data.columns
                        and "per_chg" in stock_data.columns
                    ):
                        m_chg = st.session_state.get("min_change_filter", 0.9)
                        # Filter by minimum change and sort by per_chg descending
                        df_filtered = stock_data[
                            stock_data["per_chg"] >= m_chg
                        ].sort_values("per_chg", ascending=False)
                        # Create labels with percentage for clarity
                        screened_stocks_data = [
                            (
                                row["nsecode"],
                                f"{row['nsecode']} ({row['per_chg']:.2f}%)",
                            )
                            for _, row in df_filtered.iterrows()
                        ]
                except Exception:
                    pass

                current_sym = st.session_state.get("symbol_to_analyze", "PRECWIRE")

                # Update text input when dropdown selection changes
                def on_select_change():
                    if st.session_state.quick_select != "-- Screened Stocks --":
                        # Extract the symbol from the selection (it's the first word)
                        selected_sym = st.session_state.quick_select.split(" ")[0]
                        st.session_state.symbol_input_key = selected_sym

                symbol_input = (
                    st.text_input(
                        "Sym",
                        value=current_sym,
                        placeholder="Stock Code",
                        key="symbol_input_key",
                    )
                    .upper()
                    .strip()
                )

                if screened_stocks_data:
                    options = ["-- Screened Stocks --"] + [
                        item[1] for item in screened_stocks_data
                    ]
                    st.selectbox(
                        "Quick Select",
                        options,
                        key="quick_select",
                        label_visibility="collapsed",
                        on_change=on_select_change,
                    )

            with sub_col2:
                extension = st.selectbox(
                    "Ext",
                    options=["None", ".NS", ".BO"],
                    index=[
                        "None",
                        ".NS",
                        ".BO",
                    ].index(st.session_state["suffix_to_use"]),
                    key="suffix_select",
                )

        # Update session state from widgets
        st.session_state["symbol_to_analyze"] = symbol_input
        st.session_state["suffix_to_use"] = extension

        symbol = st.session_state["symbol_to_analyze"]

        screener_url = f"https://www.screener.in/company/{symbol.upper()}/"
        st.sidebar.link_button("🔍 Open Screener", screener_url)

        # NSE_url = f"https://www.nseindia.com/get-quote/equity/{symbol.upper()}/Ksolves-India-Limited/"
        # st.sidebar.link_button("🔍 Open NSE", NSE_url)

        full_symbol = symbol_input
        if extension != "None" and not symbol_input.endswith(extension):
            full_symbol = f"{symbol_input}{extension}"

        with filter_col2:
            st.write("")
            st.write("")

        with filter_col3:
            start_date = st.date_input(
                "Start", value=datetime(2025, 10, 15), max_value=datetime.now()
            )
        with filter_col4:
            end_date = st.date_input(
                "End",
                value=datetime.now() + timedelta(days=1),
                max_value=datetime.now() + timedelta(days=1),
            )

        with filter_col5:
            st.write("")
            st.write("")
            run_btn = st.button(" Analyze ", type="primary")

        # Update session state from widgets
        with st.expander("Advanced Settings"):
            adv_col1, adv_col2 = st.columns(2)
            with adv_col1:
                key_value = st.slider("Key Value", 1.0, 10.0, 4.0, 0.5)
            with adv_col2:
                atr_period = st.slider("ATR Period", 5, 50, 21)

        if run_btn:
            if symbol_input:
                try:
                    with st.spinner("Loading..."):
                        data = fetch_stock_data(
                            full_symbol,
                            start_date.strftime("%Y-%m-%d"),
                            end_date.strftime("%Y-%m-%d"),
                        )
                        validate_stock_data(data, full_symbol)
                        analyzed_data = ut_bot(data, key_value, atr_period)

                    # Metrics Row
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
                        price_change = 0.0
                        price_change_pct = 0.0

                    # Fetch company info once per Analyze click
                    try:
                        stock_info_obj = yf.Ticker(full_symbol)
                        info = stock_info_obj.info
                        company_name = info.get("longName", "N/A")
                        pe_val = info.get("trailingPE")
                        market_cap_val = info.get("marketCap")
                        PE = (
                            round(pe_val, 1)
                            if pe_val is not None and isinstance(pe_val, (int, float)) and pe_val > 0
                            else "N/A"
                        )
                        market_cap_crores = market_cap_val / 1e7 if market_cap_val else None
                    except Exception:
                        company_name = "N/A"
                        PE = "N/A"
                        pe_val = None
                        market_cap_crores = None

                    st.markdown(f"### {company_name}")

                    latest_position = analyzed_data["Position"].iloc[-1]
                    position_text = (
                        "Long"
                        if latest_position == 1
                        else "Short"
                        if latest_position == -1
                        else "Neutral"
                    )
                    trailing_stop = round(analyzed_data["xATRTrailingStop"].iloc[-1], 2)

                    m_col1, m_col2, m_col3, m_col4 = st.columns(4)
                    m_col1.metric(
                        "Price",
                        f"₹{current_price}",
                        f"{price_change} ({price_change_pct}%)",
                    )
                    m_col2.metric("PE", PE)
                    m_col3.metric("Pos", position_text)
                    m_col4.metric("Stop", f"₹{trailing_stop}")

                    # Tabs for analysis content
                    tab1, tab2 = st.tabs(["UT Bot", "EMA 50/200"])

                    with tab1:
                        st.pyplot(
                            create_mplfinance_chart(
                                analyzed_data, full_symbol, key_value, atr_period
                            )
                        )
                    with tab2:
                        st.pyplot(create_ema_chart(analyzed_data, full_symbol))

                    # Export & Signals
                    sig_col1, sig_col2 = st.columns([2, 1])
                    with sig_col1:
                        recent_data = analyzed_data.tail(13)
                        buy_sig = recent_data[recent_data["Buy"] == True]
                        sell_sig = recent_data[recent_data["Sell"] == True]

                        latest_signal = "NEUTRAL"
                        if not buy_sig.empty:
                            latest_signal = "BUY"
                            for _, r in buy_sig.iterrows():
                                st.write(
                                    f"🟢 Buy: {r['Date'].strftime('%b-%d')} @ {round(r['Close'], 2)}"
                                )
                        elif not sell_sig.empty:
                            latest_signal = "SELL"
                            for _, r in sell_sig.iterrows():
                                st.write(
                                    f"🔴 Sell: {r['Date'].strftime('%b-%d')} @ {round(r['Close'], 2)}"
                                )

                        # Save to history
                        try:
                            conn = get_db_connection()
                            # Logic: If it's a new Buy/Sell signal, save that.
                            # If it's just a continuing position (Long/Short), save the Position.
                            # "Neutral" is avoided as requested.

                            # Determine what to save
                            if latest_signal in ["BUY", "SELL"]:
                                save_stock_history(
                                    symbol=full_symbol,
                                    signal=latest_signal,
                                    price=current_price,
                                    pe=pe_val,
                                    market_cap=market_cap_crores,
                                )
                            elif position_text in ["Long", "Short"]:
                                save_stock_history(
                                    symbol=full_symbol,
                                    signal=position_text,
                                    price=current_price,
                                    pe=pe_val,
                                    market_cap=market_cap_crores,
                                )
                        except Exception as db_err:
                            st.sidebar.error(f"History log failed: {db_err}")

                    with sig_col2:
                        pass

                except Exception as e:
                    st.error(f"Error: {e}")
            else:
                st.warning("Enter symbol.")

    with main_tab2:
        render_screener_tab()

    with main_tab3:
        try:
            notes_ui = _get_notes_ui()
        except Exception as e:
            st.error(f"Failed to initialize GPT Notes: {e}")
            notes_ui = None

        if notes_ui:
            notes_ui.page(st.session_state.get("symbol_to_analyze", ""))

    with main_tab4:
        st.subheader("📜 Search History")
        try:
            history = get_stock_history()
            if history:
                h_df = pd.DataFrame(
                    history, columns=["Symbol", "Signal", "Price", "Date Checked"]
                )

                # Ensure we have data
                if not h_df.empty:
                    # Filter out NEUTRAL if it exists
                    # h_df = h_df[h_df["Signal"] != "NEUTRAL"]

                    # Format price and timestamp
                    h_df["Price"] = h_df["Price"].apply(
                        lambda x: f"₹{float(x):,.2f}" if pd.notna(x) and x != "" else "—"
                    )

                    h_df["Date Checked"] = pd.to_datetime(
                        h_df["Date Checked"]
                    ).dt.strftime("%d %b %I:%M %p")

                    st.dataframe(
                        h_df.style.map(_color_signal, subset=["Signal"]),
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("No history records found.")
            else:
                st.info("No history yet. Analyze some stocks to see them here!")
        except Exception as e:
            st.error(f"Could not load history: {e}")

        # --- New Matching Table ---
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

    # Move links into specific tabs
    with main_tab1:
        st.divider()
        st.link_button(
            "🚀 Stocky Mind Screener",
            "https://chartink.com/screener/stocks-trading-within-25-of-their-52-week-high-omkar-banne",
        )
        st.link_button(
            "🚀 Open Chartink on Browser",
            "https://chartink.com/screener/multi-year-breakout",
        )

    with main_tab2:
        st.divider()
        st.link_button(
            "🚀 Stocky Mind Screener",
            "https://chartink.com/screener/stocks-trading-within-25-of-their-52-week-high-omkar-banne",
        )
        st.link_button(
            "🚀 Open Chartink on Browser",
            "https://chartink.com/screener/multi-year-breakout",
        )


if __name__ == "__main__":
    main()
