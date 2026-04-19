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
- **psycopg2**: PostgreSQL client for all database operations (StockHistory, Watchlist, GPT Notes)

### Infrastructure Dependencies
- **Python Runtime**: Core application runtime
- **Web Browser**: Client-side rendering of Streamlit interface
- **Internet Connection**: Required for real-time data fetching from Yahoo Finance

## GPT Notes Storage

GPT Notes uses the same **PostgreSQL** database (`DATABASE_URL` env var) as the rest of the app. The `gpt_notes` table stores all notes, watchlist flags, and archive flags.

- `GPTNotesDB` in `gpt_notes.py` manages its own psycopg2 connection with auto-reconnect.
- `_migrate()` runs on startup to ensure the table and columns exist.
- All write operations (add, update, delete, watchlist, archive) explicitly commit and clear the Streamlit query cache so the view refreshes immediately.
- DuckDB has been fully removed from the project.