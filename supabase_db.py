"""
Supabase PostgreSQL Connectivity Module
========================================

Reusable database connection layer for Supabase PostgreSQL.
Used by the Stock Analysis app (app.py and gpt_notes.py).

Connection string format:
    postgresql://USER:PASSWORD@HOST:PORT/DBNAME
"""

import os
import time
import psycopg2
from psycopg2.extras import RealDictCursor
import streamlit as st

# ---------------------------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------------------------
# Read from the Replit secret / environment variable if available; otherwise
# fall back to the hardcoded DSN. In production the secret is preferred.
# Never fall back to DATABASE_URL — that points to the Replit internal DB.
# Use the dedicated secret SUPABASE_DATABASE_URL if set, otherwise the
# hardcoded Supabase connection string.
SUPABASE_DSN = (
    os.environ.get("SUPABASE_DATABASE_URL")
    or (
        "postgresql://postgres.yvkjsrqiozoxfjjqkrsf:MarketTrace%401999"
        "@aws-1-ap-northeast-1.pooler.supabase.com:6543/postgres"
    )
)
_SUPABASE_DSN = SUPABASE_DSN  # backward-compat alias

# ---------------------------------------------------------------------------
# CONNECTION
# ---------------------------------------------------------------------------
_pool_conn = None


def _get_connection_string():
    """Return the active connection string."""
    return _SUPABASE_DSN


def get_connection():
    """Return a fresh psycopg2 connection."""
    return psycopg2.connect(_SUPABASE_DSN, connect_timeout=10)


def get_db_connection():
    """Cached live connection with reconnect logic."""
    global _pool_conn
    try:
        if _pool_conn is None or _pool_conn.closed:
            _pool_conn = get_connection()
            return _pool_conn
        with _pool_conn.cursor() as cur:
            cur.execute("SELECT 1")
        return _pool_conn
    except Exception:
        try:
            if _pool_conn is not None:
                _pool_conn.close()
        except Exception:
            pass
        _pool_conn = get_connection()
        return _pool_conn


def ensure_columns():
    """Ensure StockHistory has the columns the app needs."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                ALTER TABLE stockhistory
                ADD COLUMN IF NOT EXISTS price NUMERIC,
                ADD COLUMN IF NOT EXISTS pe NUMERIC,
                ADD COLUMN IF NOT EXISTS market_cap NUMERIC;
            """)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"Ensure columns error: {e}")


# ---------------------------------------------------------------------------
# GENERIC HELPERS
# ---------------------------------------------------------------------------

def execute_query(sql, params=None, fetch=False, dict_cursor=False):
    """Run any SQL statement safely with parameterised values."""
    conn = get_db_connection()
    try:
        cur_factory = RealDictCursor if dict_cursor else None
        with conn.cursor(cursor_factory=cur_factory) as cur:
            cur.execute(sql, params or ())
            if fetch:
                return cur.fetchall()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return None
