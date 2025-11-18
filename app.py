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
st.set_page_config(page_title="UT Bot Stock Analysis",
                   page_icon="📈",
                   layout="wide",
                   initial_sidebar_state="expanded")


@st.cache_data(ttl=600)  # Cache for 5 minutes

# def fetch_stock_data(symbol, start_date, end_date, retries=3, delay=5):
#     """
#     Fetch stock data from Yahoo Finance with retry logic
#     """
#     for attempt in range(retries):
#         try:
#             data = yf.download(symbol, start=start_date, end=end_date, interval='1d', auto_adjust=False, threads=True)
#             if not data.empty:
#                 data.reset_index(inplace=True)
#                 # Handle MultiIndex columns for single stock downloads
#                 if isinstance(data.columns, pd.MultiIndex):
#                     data.columns = data.columns.droplevel(1)
#                 return data
#         except requests.exceptions.RequestException as e:
#             st.warning(f"Attempt {attempt+1} failed: {e}")
#         except Exception as e:
#             st.warning(f"Attempt {attempt+1} failed: {e}")
#         time.sleep(delay)

#     raise Exception(f"Failed to fetch data for {symbol} after {retries} attempts")
def fetch_stock_data(symbol, start_date, end_date, retries=3, delay=5):
    """
    Fetch stock data from Yahoo Finance with retry logic
    """
    for attempt in range(retries):
        try:
            data = yf.download(symbol,
                               start=start_date,
                               end=end_date,
                               interval='1d',
                               auto_adjust=False,
                               threads=True)
            if not data.empty:
                data.reset_index(inplace=True)
                # Handle MultiIndex columns for single stock downloads
                if isinstance(data.columns, pd.MultiIndex):
                    data.columns = data.columns.droplevel(1)
                return data
        except requests.exceptions.RequestException as e:
            st.warning(f"Attempt {attempt+1} failed: {e}")
        except Exception as e:
            st.warning(f"Attempt {attempt+1} failed: {e}")
        time.sleep(delay)

    raise Exception(
        f"Failed to fetch data for {symbol} after {retries} attempts")


def calculate_atr(data, atr_period):
    """
    Calculate Average True Range (ATR) manually
    """
    # Calculate True Range
    data['prev_close'] = data['Close'].shift(1)
    data['tr1'] = data['High'] - data['Low']
    data['tr2'] = abs(data['High'] - data['prev_close'])
    data['tr3'] = abs(data['Low'] - data['prev_close'])
    data['TR'] = data[['tr1', 'tr2', 'tr3']].max(axis=1)

    # Calculate ATR using Simple Moving Average
    atr = data['TR'].rolling(window=atr_period, min_periods=1).mean()

    # Clean up temporary columns
    data.drop(['prev_close', 'tr1', 'tr2', 'tr3', 'TR'], axis=1, inplace=True)

    return atr


def ut_bot(data, key_value=4, atr_period=21):
    """
    Calculate UT Bot indicator with trailing stop
    """
    # Create a copy to avoid modifying the original data
    data = data.copy()

    # Calculate ATR
    data['ATR'] = calculate_atr(data, atr_period)
    data['nLoss'] = key_value * data['ATR']
    data['xATRTrailingStop'] = np.nan

    # Calculate trailing stop
    for i in range(1, len(data)):
        if data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[
                i - 1] and data['Close'].iloc[
                    i - 1] > data['xATRTrailingStop'].iloc[i - 1]:
            data.at[data.index[i], 'xATRTrailingStop'] = max(
                data['xATRTrailingStop'].iloc[i - 1],
                data['Close'].iloc[i] - data['nLoss'].iloc[i])
        elif data['Close'].iloc[i] < data['xATRTrailingStop'].iloc[
                i - 1] and data['Close'].iloc[
                    i - 1] < data['xATRTrailingStop'].iloc[i - 1]:
            data.at[data.index[i], 'xATRTrailingStop'] = min(
                data['xATRTrailingStop'].iloc[i - 1],
                data['Close'].iloc[i] + data['nLoss'].iloc[i])
        elif data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[i - 1]:
            data.at[data.index[i], 'xATRTrailingStop'] = data['Close'].iloc[
                i] - data['nLoss'].iloc[i]
        else:
            data.at[data.index[i], 'xATRTrailingStop'] = data['Close'].iloc[
                i] + data['nLoss'].iloc[i]

    # Calculate position signals
    data['Position'] = 0
    for i in range(1, len(data)):
        if data['Close'].iloc[i - 1] < data['xATRTrailingStop'].iloc[
                i -
                1] and data['Close'].iloc[i] > data['xATRTrailingStop'].iloc[
                    i - 1]:
            data.at[data.index[i], 'Position'] = 1
        elif data['Close'].iloc[i - 1] > data['xATRTrailingStop'].iloc[
                i -
                1] and data['Close'].iloc[i] < data['xATRTrailingStop'].iloc[
                    i - 1]:
            data.at[data.index[i], 'Position'] = -1
        else:
            data.at[data.index[i], 'Position'] = data['Position'].iloc[i - 1]

    # Generate buy/sell signals
    data['xcolor'] = np.where(data['Position'] == -1, 'red',
                              np.where(data['Position'] == 1, 'green', 'blue'))
    data['Buy'] = (data['Close'] > data['xATRTrailingStop']) & (
        data['Close'].shift(1) <= data['xATRTrailingStop'].shift(1))
    data['Sell'] = (data['Close'] < data['xATRTrailingStop']) & (
        data['Close'].shift(1) >= data['xATRTrailingStop'].shift(1))

    data['Buy_Signal'] = np.where(data['Buy'], data['Close'], np.nan)
    data['Sell_Signal'] = np.where(data['Sell'], data['Close'], np.nan)

    return data


@st.cache_data(ttl=600)
def get_company_info(symbol):
    """
    Get company information including PE ratio
    """
    try:
        st_ticker = yf.Ticker(symbol)
        company_info = st_ticker.get_info()
        PE = company_info.get("trailingPE")

        if PE is not None and isinstance(PE, (int, float)) and PE > 0:
            return round(PE, 2)
        else:
            return "N/A"
    except:
        return "N/A"


def create_mplfinance_chart(data, symbol, key_value, atr_period):
    """
    Create mplfinance chart and return as image
    """
    # Prepare data for mplfinance
    chart_data = data.copy()
    chart_data['Date'] = pd.to_datetime(chart_data['Date'])
    chart_data.set_index('Date', inplace=True)

    # Create additional plots
    ap0 = [
        mpf.make_addplot(chart_data['xATRTrailingStop'],
                         color='black',
                         width=0.65)
    ]
    ap0.append(
        mpf.make_addplot(chart_data['Buy_Signal'],
                         type='scatter',
                         markersize=100,
                         marker='^',
                         color='green'))
    ap0.append(
        mpf.make_addplot(chart_data['Sell_Signal'],
                         type='scatter',
                         markersize=100,
                         marker='v',
                         color='red'))

    # Get current price and PE ratio
    current_price = round(chart_data["Close"].iloc[-1], 2)
    PE = get_company_info(symbol)

    # Create custom style
    my_style = mpf.make_mpf_style(base_mpf_style='charles',
                                  rc={
                                      'font.size': 12,
                                      'axes.titlesize': 14
                                  })

    # Create the plot
    fig, axes = mpf.plot(
        chart_data,
        type='candle',
        style=my_style,
        addplot=ap0,
        title=
        f'UT Bot Analysis: {symbol} @{current_price} | PE: {round(float(PE), 1) if PE != "N/A" else "N/A"} | Key: {key_value} | ATR: {atr_period}',
        ylabel='Price',
        figsize=(15, 10),
        volume=True,
        returnfig=True,
        warn_too_much_data=10000)

    return fig, current_price, PE


def main():
    """
    Main Streamlit application
    """
    st.markdown("""
    <style>
    .main-title {
        font-size: 3rem;
        font-weight: bold;
        color: #1f77b4;
        text-align: center;
        margin-bottom: 0.5rem;
    }
    .subtitle {
        text-align: center;
        color: #666;
        margin-bottom: 2rem;
    }
    </style>
    <div class="main-title">📈 UT Bot Stock Analysis</div>
    <div class="subtitle">Real-time stock analysis with dynamic trailing stops</div>
    """,
                unsafe_allow_html=True)

    # Sidebar for parameters
    st.sidebar.header("Configuration")

    # Stock symbol input
    symbol = st.sidebar.text_input(
        "Stock Symbol",
        value="CUB",
        help=
        "Enter stock symbol (e.g., MSFT, TSLA for US stocks or RELIANCE.NS for Indian stocks)"
    ).upper().strip()

    # Date range selection
    col1, col2 = st.sidebar.columns(2)
    with col1:
        start_date = st.date_input("Start Date",
                                   value=datetime(2024, 6, 1),
                                   max_value=datetime.now())

    with col2:
        end_date = st.date_input("End Date",
                                 value=datetime.now() + timedelta(days=1),
                                 max_value=datetime.now() + timedelta(days=1))

    # UT Bot parameters
    st.sidebar.subheader("UT Bot Parameters")
    key_value = st.sidebar.slider(
        "Key Value (Sensitivity)",
        min_value=1.0,
        max_value=10.0,
        value=4.0,
        step=0.5,
        help="Higher values = less sensitive signals")

    atr_period = st.sidebar.slider(
        "ATR Period",
        min_value=5,
        max_value=50,
        value=21,
        help="Period for Average True Range calculation")

    # Analysis button
    if st.sidebar.button("Run Analysis", type="primary"):
        if symbol:
            try:
                with st.spinner(f"Fetching data for {symbol}..."):
                    # Fetch stock data
                    data = fetch_stock_data(symbol,
                                            start_date.strftime('%Y-%m-%d'),
                                            end_date.strftime('%Y-%m-%d'))

                    if data.empty:
                        st.error(f"No data found for symbol: {symbol}")
                        return

                with st.spinner("Calculating UT Bot indicators..."):
                    # Apply UT Bot analysis
                    analyzed_data = ut_bot(data, key_value, atr_period)

                # Display results
                st.success(f"Analysis completed for {symbol}")

                # Key metrics
                current_price = round(analyzed_data["Close"].iloc[-1], 2)
                price_change = round(
                    analyzed_data["Close"].iloc[-1] -
                    analyzed_data["Close"].iloc[-2], 2)
                price_change_pct = round(
                    (price_change / analyzed_data["Close"].iloc[-2]) * 100, 2)
                PE = get_company_info(symbol)

                # Display metrics in columns
                col1, col2, col3, col4 = st.columns(4)

                with col1:
                    st.metric("Current Price",
                              f"₹{current_price}",
                              delta=f"{price_change} ({price_change_pct}%)")

                with col2:
                    st.metric("PE Ratio", PE if PE != "N/A" else "N/A")

                with col3:
                    latest_position = analyzed_data["Position"].iloc[-1]
                    position_text = "Long" if latest_position == 1 else "Short" if latest_position == -1 else "Neutral"
                    st.metric("Current Position", position_text)

                with col4:
                    trailing_stop = round(
                        analyzed_data["xATRTrailingStop"].iloc[-1], 2)
                    st.metric("Trailing Stop", f"₹{trailing_stop}")

                # Generate and display chart
                with st.spinner("Generating chart..."):
                    fig, current_price, PE = create_mplfinance_chart(
                        analyzed_data, symbol, key_value, atr_period)
                    st.pyplot(fig)

                # Trading signals summary
                st.subheader("Recent Trading Signals")

                # Get recent signals (last 10 days)
                recent_data = analyzed_data.tail(16)
                buy_signals = recent_data[recent_data['Buy'] == True]
                sell_signals = recent_data[recent_data['Sell'] == True]

                col1, col2 = st.columns(2)

                with col1:
                    st.write("**Recent Buy Signals:**")
                    if not buy_signals.empty:
                        for idx, row in buy_signals.iterrows():
                            st.write(
                                f"🟢 {row['Date'].strftime('%Y-%m-%d')}: ₹{round(row['Close'], 2)}"
                            )
                    else:
                        st.write("No recent buy signals")

                with col2:
                    st.write("**Recent Sell Signals:**")
                    if not sell_signals.empty:
                        for idx, row in sell_signals.iterrows():
                            st.write(
                                f"🔴 {row['Date'].strftime('%Y-%m-%d')}: ₹{round(row['Close'], 2)}"
                            )
                    else:
                        st.write("No recent sell signals")

                # Download option for chart
                st.subheader("Export Options")

                # Save chart as bytes
                img_buffer = io.BytesIO()
                fig.savefig(img_buffer,
                            format='png',
                            dpi=150,
                            bbox_inches='tight')
                img_buffer.seek(0)

                st.download_button(label="📥 Download Chart",
                                   data=img_buffer.getvalue(),
                                   file_name=f"{symbol[:-3]}_ut_bot.png",
                                   mime="image/png")

                # Data table (optional)
                with st.expander("View Raw Data"):
                    st.dataframe(analyzed_data[[
                        'Date', 'Open', 'High', 'Low', 'Close', 'Volume',
                        'xATRTrailingStop', 'Position', 'Buy', 'Sell'
                    ]].tail(20),
                                 width='stretch')

            except Exception as e:
                st.error(f"Error during analysis: {str(e)}")
                st.error("Please check the stock symbol and try again.")
        else:
            st.warning("Please enter a valid stock symbol.")


if __name__ == "__main__":
    main()
