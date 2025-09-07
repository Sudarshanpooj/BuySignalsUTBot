#!/usr/bin/env python3

print("Testing imports...")

try:
    import streamlit as st
    print("✓ Streamlit imported successfully")
except ImportError as e:
    print(f"✗ Streamlit import failed: {e}")

try:
    import pandas as pd
    print("✓ Pandas imported successfully")
except ImportError as e:
    print(f"✗ Pandas import failed: {e}")

try:
    import matplotlib.pyplot as plt
    print("✓ Matplotlib imported successfully")
except ImportError as e:
    print(f"✗ Matplotlib import failed: {e}")

try:
    import yfinance as yf
    print("✓ YFinance imported successfully")
except ImportError as e:
    print(f"✗ YFinance import failed: {e}")

try:
    import numpy as np
    print("✓ Numpy imported successfully")
except ImportError as e:
    print(f"✗ Numpy import failed: {e}")

try:
    import mplfinance as mpf
    print("✓ mplfinance imported successfully")
except ImportError as e:
    print(f"✗ mplfinance import failed: {e}")

print("Import test completed.")