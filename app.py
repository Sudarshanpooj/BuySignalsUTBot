import streamlit as st
import pandas as pd
import matplotlib.pyplot as plt
import yfinance as yf
import numpy as np
if not hasattr(np, "NaN"):
    np.NaN = np.nan
import mplfinance as mpf
from datetime import datetime, timedelta
import time
import requests
import io
import base64

# Set page configuration
st.set_page_config(
    page_title="UT Bot Stock Analysis",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for font sizes
st.markdown("""
    <style>
    .title-font {
        font-size: 24px !important;
        font-weight: bold;
    }
    [data-testid="stMetricValue"] {
        font-size: 18px !important;
    }
    [data-testid="stMetricLabel"] {
        font-size: 14px !important;
    }
    </style>
    """, unsafe_allow_html=True)

@st.cache_data(ttl=600)
def fetch_stock_data(symbol, start_date, end_date, retries=3, delay=5):
    for attempt in range(retries):
        try:
            data = yf.download(symbol, start=start_date, end=end_date, interval='1d', auto_adjust=False, threads=True)
            if not data.empty:
                data.reset_index(inplace=True)
                if isinstance(data.columns, pd.MultiIndex):
                    data.columns = data.columns.droplevel(1)
                return data
        except requests.exceptions.RequestException as e:
            st.warning(f"Attempt {attempt+1} failed: {e}")
        except Exception as e:
            st.warning(f"Attempt {attempt+1} failed: {e}")
        time.sleep(delay)
    raise Exception(f"Failed to fetch data for {symbol} after {retries} attempts")

def calculate_atr(data, atr_period):
    data['prev_close'] = data['Close'].shift(1)
    data['tr1'] = data['High'] - data['Low']
    data['tr2'] = abs(data['High'] - data['prev_close'])
    data['tr3'] = abs(data['Low'] - data['prev_close'])
    data['TR'] = data[['tr1', 'tr2', 'tr3']].max(axis=1)
    atr = data['TR'].rolling(window=atr_period, min_periods=1).mean()
    data.drop(['prev_close', 'tr1', 'tr2', 'tr3', 'TR'], axis=1, inplace=True)
    return atr

def ut_bot(data, key_value=4, atr_period=21):
    data = data.copy()
    data['ATR'] = calculate_atr(data, atr_period)
    data['nLoss'] = key_value * data['ATR']
    data['xATRTrailingStop'] = np.nan
    for i in range(1, len(data)):
        if data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[i-1] and data['Close'].iloc[i-1] > data['xATRTrailingStop'].iloc[i-1]:
            data.at[data.index[i], 'xATRTrailingStop'] = max(data['xATRTrailingStop'].iloc[i-1], data['Close'].iloc[i] - data['nLoss'].iloc[i])
        elif data['Close'].iloc[i] < data['xATRTrailingStop'].iloc[i-1] and data['Close'].iloc[i-1] < data['xATRTrailingStop'].iloc[i-1]:
            data.at[data.index[i], 'xATRTrailingStop'] = min(data['xATRTrailingStop'].iloc[i-1], data['Close'].iloc[i] + data['nLoss'].iloc[i])
        elif data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[i-1]:
            data.at[data.index[i], 'xATRTrailingStop'] = data['Close'].iloc[i] - data['nLoss'].iloc[i]
        else:
            data.at[data.index[i], 'xATRTrailingStop'] = data['Close'].iloc[i] + data['nLoss'].iloc[i]
    data['Position'] = 0
    for i in range(1, len(data)):
        if data['Close'].iloc[i-1] < data['xATRTrailingStop'].iloc[i-1] and data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[i-1]:
            data.at[data.index[i], 'Position'] = 1
        elif data['Close'].iloc[i-1] > data['xATRTrailingStop'].iloc[i-1] and data['Close'].iloc[i] < data['xATRTrailingStop'].iloc[i-1]:
            data.at[data.index[i], 'Position'] = -1
        else:
            data.at[data.index[i], 'Position'] = data['Position'].iloc[i-1]
    data['xcolor'] = np.where(data['Position'] == -1, 'red', np.where(data['Position'] == 1, 'green', 'blue'))
    data['Buy'] = (data['Close'] > data['xATRTrailingStop']) & (data['Close'].shift(1) <= data['xATRTrailingStop'].shift(1))
    data['Sell'] = (data['Close'] < data['xATRTrailingStop']) & (data['Close'].shift(1) >= data['xATRTrailingStop'].shift(1))
    data['Buy_Signal'] = np.where(data['Buy'], data['Close'], np.nan)
    data['Sell_Signal'] = np.where(data['Sell'], data['Close'], np.nan)
    return data

@st.cache_data
def get_company_info(symbol):
    try:
        st_ticker = yf.Ticker(symbol)
        company_info = st_ticker.get_info()
        PE = company_info.get("trailingPE")
        if PE is not None and isinstance(PE, (int, float)) and PE > 0:
            return round(PE, 2)
        else:
            return "N/A"
    except Exception:
        return "N/A"

def create_mplfinance_chart(data, symbol, key_value, atr_period):
    chart_data = data.copy()
    chart_data['Date'] = pd.to_datetime(chart_data['Date'])
    chart_data.set_index('Date', inplace=True)
    ap0 = [mpf.make_addplot(chart_data['xATRTrailingStop'], color='black', width=0.65)]
    ap0.append(mpf.make_addplot(chart_data['Buy_Signal'], type='scatter', markersize=100, marker='^', color='green'))
    ap0.append(mpf.make_addplot(chart_data['Sell_Signal'], type='scatter', markersize=100, marker='v', color='red'))
    current_price = round(chart_data["Close"].iloc[-1], 2)
    PE = get_company_info(symbol)
    my_style = mpf.make_mpf_style(base_mpf_style='charles', rc={'font.size': 12, 'axes.titlesize': 14})
    fig, axes = mpf.plot(chart_data, type='candle', style=my_style, addplot=ap0, 
                        title=f'UT Bot Analysis: {symbol} @{current_price} | PE: {round(float(PE), 1) if PE != "N/A" else "N/A"} | Key: {key_value} | ATR: {atr_period}',
                        ylabel='Price', figsize=(15, 10), volume=True, returnfig=True, warn_too_much_data=10000)
    return fig, current_price, PE

def create_ema_chart(data, symbol):
    chart_data = data.copy()
    chart_data['Date'] = pd.to_datetime(chart_data['Date'])
    chart_data.set_index('Date', inplace=True)
    chart_data['EMA50'] = chart_data['Close'].ewm(span=50, adjust=False).mean()
    chart_data['EMA200'] = chart_data['Close'].ewm(span=200, adjust=False).mean()
    ap_ema = [mpf.make_addplot(chart_data['EMA50'], color='blue', width=1.0), mpf.make_addplot(chart_data['EMA200'], color='red', width=1.0)]
    my_style = mpf.make_mpf_style(base_mpf_style='charles', rc={'font.size': 12, 'axes.titlesize': 14})
    fig, axes = mpf.plot(chart_data, type='candle', style=my_style, addplot=ap_ema, title=f'EMA Analysis: {symbol} (50 & 200 EMA)',
                        ylabel='Price', figsize=(15, 10), volume=True, returnfig=True, warn_too_much_data=10000)
    return fig

def main():
    st.markdown('<p class="title-font">📈 UT Bot Stock Analysis</p>', unsafe_allow_html=True)
    st.markdown("Interactive stock analysis using UT Bot indicator with ATR trailing stop")

    st.sidebar.header("Configuration")
    
    col_sym, col_ext = st.sidebar.columns([2, 1])
    with col_sym:
        symbol_input = st.text_input("Stock Symbol", value="AAPL", help="Enter symbol").upper().strip()
    with col_ext:
        extension = st.selectbox("Suffix", options=["None", ".NS", ".BO"], index=0)
    
    full_symbol = symbol_input
    if extension != "None" and not symbol_input.endswith(extension):
        full_symbol = f"{symbol_input}{extension}"

    col1, col2 = st.sidebar.columns(2)
    with col1:
        start_date = st.date_input("Start Date", value=datetime(2024, 7, 1), max_value=datetime.now())
    with col2:
        end_date = st.date_input("End Date", value=datetime.now() + timedelta(days=1), max_value=datetime.now() + timedelta(days=1))

    st.sidebar.subheader("UT Bot Parameters")
    key_value = st.sidebar.slider("Key Value", min_value=1.0, max_value=10.0, value=4.0, step=0.5)
    atr_period = st.sidebar.slider("ATR Period", min_value=5, max_value=50, value=21)

    if st.sidebar.button("Run Analysis", type="primary"):
        if symbol_input:
            try:
                with st.spinner(f"Fetching data for {full_symbol}..."):
                    data = fetch_stock_data(full_symbol, start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%d'))
                    if data.empty:
                        st.error(f"No data found for: {full_symbol}")
                        return
                
                with st.spinner("Calculating indicators..."):
                    analyzed_data = ut_bot(data, key_value, atr_period)
                
                st.success(f"Analysis completed for {full_symbol}")
                current_price = round(analyzed_data["Close"].iloc[-1], 2)
                price_change = round(analyzed_data["Close"].iloc[-1] - analyzed_data["Close"].iloc[-2], 2)
                price_change_pct = round((price_change / analyzed_data["Close"].iloc[-2]) * 100, 2)
                PE = get_company_info(full_symbol)
                
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.metric("Current Price", f"₹{current_price}", delta=f"{price_change} ({price_change_pct}%)")
                with col2:
                    st.metric("PE Ratio", PE)
                with col3:
                    latest_position = analyzed_data["Position"].iloc[-1]
                    position_text = "Long" if latest_position == 1 else "Short" if latest_position == -1 else "Neutral"
                    st.metric("Current Position", position_text)
                with col4:
                    trailing_stop = round(analyzed_data["xATRTrailingStop"].iloc[-1], 2)
                    st.metric("Trailing Stop", f"₹{trailing_stop}")

                with st.spinner("Generating charts..."):
                    fig, _, _ = create_mplfinance_chart(analyzed_data, full_symbol, key_value, atr_period)
                    st.pyplot(fig)
                    st.subheader("EMA Analysis (50 & 200)")
                    st.pyplot(create_ema_chart(analyzed_data, full_symbol))

                st.subheader("Recent Trading Signals")
                recent_data = analyzed_data.tail(10)
                buy_signals = recent_data[recent_data['Buy'] == True]
                sell_signals = recent_data[recent_data['Sell'] == True]
                c1, c2 = st.columns(2)
                with c1:
                    st.write("**Recent Buy:**")
                    if not buy_signals.empty:
                        for _, r in buy_signals.iterrows(): st.write(f"🟢 {r['Date'].strftime('%Y-%m-%d')}: ${round(r['Close'], 2)}")
                    else: st.write("None")
                with c2:
                    st.write("**Recent Sell:**")
                    if not sell_signals.empty:
                        for _, r in sell_signals.iterrows(): st.write(f"🔴 {r['Date'].strftime('%Y-%m-%d')}: ${round(r['Close'], 2)}")
                    else: st.write("None")

                st.subheader("Export")
                img_buffer = io.BytesIO()
                fig.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
                img_buffer.seek(0)
                st.download_button(label="📥 Download UT Bot Chart", data=img_buffer.getvalue(), file_name=f"{full_symbol}_analysis.png", mime="image/png")

            except Exception as e:
                st.error(f"Error: {str(e)}")
        else:
            st.warning("Enter a symbol.")

if __name__ == "__main__":
    main()
