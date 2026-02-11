import streamlit as st
import pandas as pd
import requests
from bs4 import BeautifulSoup as bs


@st.cache_data(ttl=300)
def fetch_stock_data():
    """Fetch stock data from Chartink with caching (5 min)"""
    base_url = "https://chartink.com/screener"
    process_url = "https://chartink.com/screener/process"

    condition = {
        "scan_clause":
        "( {cash} ( monthly macd line( 26,12,9 ) > 0 and monthly rsi( 14 ) > 69 "
        "and latest close > 20 and latest volume > 50000 and market cap > 250 "
        "and( {cash} ( monthly macd line( 5,8,3 ) > 1 month ago max( 35 , monthly macd line( 5,8,3 ) ) "
        "or monthly macd line( 13,21,8 ) > 1 month ago max( 35 , monthly macd line( 13,21,8 ) ) "
        "or monthly macd line( 26,12,9 ) > 1 month ago max( 35 , monthly macd line( 26,12,9 ) ) ) ) ) )"
    }

    try:
        with requests.session() as s:
            r = s.get(base_url, timeout=10)
            soup = bs(r.text, "html.parser")
            meta = soup.find("meta", {"name": "csrf-token"})
            if meta is None:
                return pd.DataFrame()

            headers = {
                "x-csrf-token": meta["content"],
                "referer": base_url,
                "user-agent": "Mozilla/5.0"
            }

            response = s.post(process_url, headers=headers, data=condition, timeout=15)

            if response.status_code == 200:
                data = response.json()
                if "data" in data and data["data"]:
                    return pd.DataFrame(data["data"])

        return pd.DataFrame()

    except Exception:
        return pd.DataFrame()


def stock_screener_component(
    min_change: float = 1.0,
    top_n: int = 20,
    show_refresh: bool = False
):
    """
    Reusable Stock Screener Component

    Parameters:
    - min_change (float): Minimum % change filter
    - top_n (int): Number of stocks to display
    - show_refresh (bool): Show refresh button or not
    """

    if show_refresh:
        if st.button("🔄 Refresh Data"):
            st.cache_data.clear()
            st.rerun()

    with st.spinner("Scanning stocks..."):
        stock_data = fetch_stock_data()

    if stock_data.empty:
        st.error("Unable to fetch stock data.")
        return None

    required_cols = ['nsecode', 'per_chg', 'close']
    if not all(col in stock_data.columns for col in required_cols):
        st.error("Unexpected data format.")
        return None

    filtered = (
        stock_data[stock_data['per_chg'] >= min_change][required_cols]
        .sort_values("per_chg", ascending=False)
        .head(top_n)
        .copy()
    )

    if filtered.empty:
        st.warning(f"No stocks found with change ≥ {min_change}%.")
        return None

    # Format for display
    filtered.columns = ['Stock Code', 'Change (%)', 'Close Price (₹)']
    filtered['Change (%)'] = filtered['Change (%)'].round(2)
    filtered['Close Price (₹)'] = filtered['Close Price (₹)'].round(2)
    filtered.insert(0, "Rank", range(1, len(filtered) + 1))

    st.dataframe(
        filtered,
        use_container_width=True,
        hide_index=True
    )

    return filtered
