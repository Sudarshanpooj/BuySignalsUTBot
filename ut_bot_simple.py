#!/usr/bin/env python3
"""
Simple UT Bot implementation that you can run whenever you want
"""

import pandas as pd
import matplotlib.pyplot as plt
import yfinance as yf
import numpy as np
import mplfinance as mpf
from datetime import datetime, timedelta
import time
import requests

def fetch_stock_data(symbol, retries=3, delay=5):
    """Fetch stock data with retry logic"""
    Start = "2024-01-01"
    current_day = datetime.now()
    nextday = current_day + timedelta(days=1)
    End = nextday.strftime('%Y-%m-%d')
    
    for attempt in range(retries):
        try:
            data = yf.download(symbol, start=Start, end=End, interval='1d', auto_adjust=False, threads=True)
            if not data.empty:
                data.reset_index(inplace=True)
                # Handle MultiIndex columns for single stock downloads
                if isinstance(data.columns, pd.MultiIndex):
                    data.columns = data.columns.droplevel(1)
                return data
        except requests.exceptions.RequestException as e:
            print(f"Attempt {attempt+1} failed: {e}")
        time.sleep(delay)
    raise Exception(f"Failed to fetch data for {symbol}")

def calculate_atr(data, atr_period):
    """Calculate ATR manually"""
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
    """Calculate UT Bot indicator with trailing stop"""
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

def main():
    """Main function - change the symbol below to analyze different stocks"""
    
    # CHANGE THIS SYMBOL TO ANALYZE DIFFERENT STOCKS
    symbol = "ABDL.NS"
    
    print(f"Starting UT Bot analysis for {symbol}...")
    
    try:
        # Fetch stock data
        print("Fetching stock data...")
        data = fetch_stock_data(symbol)
        
        # Get company info
        st = yf.Ticker(symbol)
        try:
            # Use get_info() directly since fast_info doesn't have PE data
            company_info = st.get_info()
            PE = company_info.get("trailingPE")
            
            # Format PE or use N/A if not available
            if PE is not None and isinstance(PE, (int, float)) and PE > 0:
                PE = round(PE, 2)
            else:
                PE = "N/A"
        except Exception:
            PE = "N/A"

        # Apply UT Bot analysis
        print("Calculating UT Bot indicators...")
        data = ut_bot(data)

        # Prepare data for mplfinance
        data['Date'] = pd.to_datetime(data['Date'])
        data.set_index('Date', inplace=True)

        # Create chart components
        ap0 = [mpf.make_addplot(data['xATRTrailingStop'], color='black', width=0.65)]
        ap0.append(mpf.make_addplot(data['Buy_Signal'], type='scatter', markersize=100, marker='^', color='green', label='Buy'))
        ap0.append(mpf.make_addplot(data['Sell_Signal'], type='scatter', markersize=100, marker='v', color='red', label='Sell'))

        # Generate chart filename
        image = f'{symbol[:-3]}_ut_bot.jpg'
        current_price = round(data["Close"].iloc[-1], 1)

        # Create chart style
        my_style = mpf.make_mpf_style(base_mpf_style='charles', rc={'font.size': 17.8, 'axes.titlesize': 6.5})

        # Generate and save chart
        print("Generating chart...")
        mpf.plot(data, 
                 type='candle', 
                 style=my_style, 
                 addplot=ap0, 
                 title=f'UT Bot with Trailing Stop: {symbol[:-3]} @{current_price} _PE {round(float(PE),1) if PE!="N/A" else ""}',
                 ylabel='Price', 
                 figsize=(27, 13.5), 
                 volume=True, 
                 savefig=dict(fname=image, dpi=170, bbox_inches='tight', pad_inches=0.1),
                 warn_too_much_data=10000)

        print(f"✅ Analysis complete! Chart saved as: {image}")
        print(f"📊 Current Price: ${current_price}")
        print(f"📈 PE Ratio: {PE}")
        
        # Show recent signals
        recent_data = data.tail(10)
        buy_signals = recent_data[recent_data['Buy'] == True]
        sell_signals = recent_data[recent_data['Sell'] == True]
        
        print("\n🟢 Recent Buy Signals:")
        if not buy_signals.empty:
            for idx, row in buy_signals.iterrows():
                print(f"   {idx.strftime('%Y-%m-%d')}: ${round(row['Close'], 2)}")
        else:
            print("   None found in last 10 days")
            
        print("\n🔴 Recent Sell Signals:")
        if not sell_signals.empty:
            for idx, row in sell_signals.iterrows():
                print(f"   {idx.strftime('%Y-%m-%d')}: ${round(row['Close'], 2)}")
        else:
            print("   None found in last 10 days")
            
        print(f"\n💡 To analyze a different stock, change the 'symbol' variable in this script and run again!")
        
    except Exception as e:
        print(f"❌ Error during analysis: {str(e)}")

if __name__ == "__main__":
    main()