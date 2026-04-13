# UT Bot Stock Analysis

## Overview

This is a Streamlit-based stock analysis application that implements the UT Bot trading indicator for technical analysis. The application allows users to analyze stock price movements using Advanced True Range (ATR) calculations and visualize trading signals through interactive charts. It fetches real-time stock data from Yahoo Finance and provides comprehensive technical analysis capabilities with customizable parameters for different trading strategies.

## User Preferences

Preferred communication style: Simple, everyday language.

## System Architecture

### Frontend Architecture
- **Framework**: Streamlit for web-based UI
- **Layout**: Wide layout with expandable sidebar for controls
- **Visualization**: Matplotlib and mplfinance for stock charts and technical indicators
- **Caching**: Streamlit's built-in caching with 5-minute TTL for performance optimization

### Data Processing Pipeline
- **Data Source**: Yahoo Finance API via yfinance library
- **Technical Analysis**: pandas_ta library for calculating technical indicators
- **Data Structure**: Pandas DataFrames for efficient data manipulation
- **Retry Logic**: Built-in retry mechanism with configurable attempts and delays for robust data fetching

### Core Components
- **UT Bot Algorithm**: Custom implementation of the UT Bot trading indicator using ATR calculations
- **ATR Calculation**: Average True Range computation for volatility measurement
- **Signal Generation**: Buy/sell signal detection based on price movements and ATR thresholds
- **Chart Rendering**: Real-time chart updates with technical overlays

### Error Handling
- **Network Resilience**: Multiple retry attempts for data fetching with exponential backoff
- **Data Validation**: Empty dataset checks and error messaging
- **Exception Management**: Comprehensive error catching for both network and calculation errors

## External Dependencies

### Data Sources
- **Yahoo Finance API**: Primary data source for stock prices and market data via yfinance library
- **Real-time Data**: Fetches OHLCV (Open, High, Low, Close, Volume) data with configurable date ranges

### Third-party Libraries
- **yfinance**: Yahoo Finance data retrieval
- **pandas**: Data manipulation and analysis
- **numpy**: Numerical computations
- **pandas_ta**: Technical analysis indicators
- **matplotlib**: Basic plotting capabilities
- **mplfinance**: Specialized financial charting
- **streamlit**: Web application framework
- **requests**: HTTP client for API calls
- **duckdb**: Embedded file-based database for GPT Notes storage (no server required)
- **psycopg2**: PostgreSQL client used for the main app stock history tables

### Infrastructure Dependencies
- **Python Runtime**: Core application runtime
- **Web Browser**: Client-side rendering of Streamlit interface
- **Internet Connection**: Required for real-time data fetching from Yahoo Finance

## GPT Notes Storage

GPT Notes uses a local **DuckDB** file at `data/gpt_notes.duckdb`. This is an embedded database — no external server or connection string required — making it resilient to cloud connectivity issues.

- The `data/` directory and database file are created automatically on first use.
- Connection uses a 5-attempt retry loop with 2-second delays between retries.
- All write operations (add, update, delete, watchlist, archive) explicitly commit and clear the Streamlit query cache so the view refreshes immediately.