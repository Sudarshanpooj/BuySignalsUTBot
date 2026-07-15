"""
Supabase PostgreSQL Connectivity Module
========================================

Reusable database connection layer for Supabase PostgreSQL.
Can be imported into any Streamlit or Python project.

Usage:
    from supabase_db import get_connection, execute_query, init_tables

    conn = get_connection()
    results = execute_query("SELECT * FROM my_table")

Connection string format:
    postgresql://USER:PASSWORD@HOST:PORT/DBNAME

IMPORTANT: If your password contains '@', you MUST URL-encode it as '%40'.
Example password 'MarketTrace@1999' becomes 'MarketTrace%401999' in the URL.

For Supabase connection pooling (port 6543), use the Transaction pooler mode.
"""

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool
import os
from contextlib import contextmanager
from datetime import datetime

# ---------------------------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------------------------
# Option 1: Hardcode your Supabase connection string here (simplest for sharing)
SUPABASE_DSN = (
    "postgresql://postgres.yvkjsrqiozoxfjjqkrsf:MarketTrace%401999"
    "@aws-1-ap-northeast-1.pooler.supabase.com:6543/postgres"
)

# Option 2: Or read from an environment variable / secret
# SUPABASE_DSN = os.environ.get("SUPABASE_DATABASE_URL", "")

# ---------------------------------------------------------------------------
# CONNECTION POOL (reuses connections for performance)
# ---------------------------------------------------------------------------
_pool = None


def _get_pool():
    """Lazy-init a connection pool."""
    global _pool
    if _pool is None or _pool.closed:
        _pool = SimpleConnectionPool(
            minconn=1,
            maxconn=5,
            dsn=SUPABASE_DSN,
        )
    return _pool


def get_connection():
    """Return a fresh psycopg2 connection."""
    return psycopg2.connect(SUPABASE_DSN)


@contextmanager
def get_cursor(dict_cursor=False):
    """Context manager that yields a cursor and auto-commits / rolls back.

    Usage:
        with get_cursor() as cur:
            cur.execute("INSERT INTO ...")
    """
    conn = get_connection()
    try:
        if dict_cursor:
            cur = conn.cursor(cursor_factory=RealDictCursor)
        else:
            cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


# ---------------------------------------------------------------------------
# GENERIC HELPERS
# ---------------------------------------------------------------------------

def execute_query(sql, params=None, fetch=False, dict_cursor=False):
    """Run any SQL statement safely with parameterised values.

    Args:
        sql     : SQL string (use %s placeholders for parameters).
        params  : Tuple of values to substitute.
        fetch   : True to return rows, False for INSERT/UPDATE/DELETE.
        dict_cursor : True to get back RealDictRow objects.

    Returns:
        List of rows if fetch=True, else None.
    """
    with get_cursor(dict_cursor=dict_cursor) as cur:
        cur.execute(sql, params or ())
        if fetch:
            return cur.fetchall()
    return None


def init_tables():
    """Create the tables this project expects (idempotent)."""
    tables = [
        """
        CREATE TABLE IF NOT EXISTS Watchlist (
            symbol TEXT PRIMARY KEY,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS StockHistory (
            symbol TEXT PRIMARY KEY,
            latest_signal TEXT,
            date_checked TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_date_checked
            ON StockHistory(date_checked DESC);
        """,
        """
        CREATE TABLE IF NOT EXISTS gpt_notes (
            id SERIAL PRIMARY KEY,
            stock_symbol TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
    ]
    for sql in tables:
        execute_query(sql)


# ---------------------------------------------------------------------------
# PROJECT-SPECIFIC HELPERS (feel free to copy / extend)
# ---------------------------------------------------------------------------

# ---- WATCHLIST ----

def save_watchlist(symbol):
    """Add a symbol to the Watchlist (upsert - ignores duplicates)."""
    execute_query(
        "INSERT INTO Watchlist (symbol) VALUES (%s) ON CONFLICT (symbol) DO NOTHING;",
        (symbol.upper(),),
    )


def get_watchlist():
    """Return all watchlist symbols as a list."""
    rows = execute_query(
        "SELECT symbol FROM Watchlist ORDER BY symbol ASC;",
        fetch=True,
    )
    return [row[0] for row in (rows or [])]


def delete_watchlist(symbol):
    """Remove a symbol from the Watchlist."""
    execute_query(
        "DELETE FROM Watchlist WHERE symbol = %s;",
        (symbol.upper(),),
    )


# ---- STOCK HISTORY ----

def save_stock_history(symbol, signal):
    """Upsert a stock-analysis result into StockHistory."""
    # Normalize symbol by removing common suffixes
    clean_symbol = symbol.upper()
    for suffix in ['.NS', '.BO']:
        if clean_symbol.endswith(suffix):
            clean_symbol = clean_symbol[:-len(suffix)]

    execute_query(
        """
        INSERT INTO StockHistory (symbol, latest_signal, date_checked)
        VALUES (%s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (symbol)
        DO UPDATE SET
            latest_signal = EXCLUDED.latest_signal,
            date_checked  = CURRENT_TIMESTAMP;
        """,
        (clean_symbol, signal.upper()),
    )

    # Keep only latest 60 records
    execute_query(
        """
        DELETE FROM StockHistory
        WHERE symbol NOT IN (
            SELECT symbol FROM StockHistory
            ORDER BY date_checked DESC
            LIMIT 60
        );
        """
    )


def get_stock_history(limit=100):
    """Return recent stock history rows."""
    return execute_query(
        """
        SELECT symbol, latest_signal, date_checked
        FROM StockHistory
        ORDER BY date_checked DESC
        LIMIT %s;
        """,
        (limit,),
        fetch=True,
    )


# ---- GPT NOTES ----

def add_gpt_note(symbol, note):
    """Insert a new GPT analysis note."""
    execute_query(
        "INSERT INTO gpt_notes (stock_symbol, note) VALUES (%s, %s);",
        (symbol, note),
    )


def get_gpt_notes(symbol=None, search=None):
    """Fetch GPT notes. Optionally filter by symbol or text search."""
    if symbol:
        sql = "SELECT * FROM gpt_notes WHERE stock_symbol = %s ORDER BY updated_at DESC;"
        return execute_query(sql, (symbol,), fetch=True, dict_cursor=True)
    elif search:
        sql = """
            SELECT * FROM gpt_notes
            WHERE stock_symbol ILIKE %s OR note ILIKE %s
            ORDER BY updated_at DESC;
        """
        pattern = f"%{search}%"
        return execute_query(sql, (pattern, pattern), fetch=True, dict_cursor=True)
    else:
        sql = "SELECT * FROM gpt_notes ORDER BY updated_at DESC;"
        return execute_query(sql, fetch=True, dict_cursor=True)


def update_gpt_note(note_id, note):
    """Update an existing note by id."""
    execute_query(
        "UPDATE gpt_notes SET note=%s, updated_at=%s WHERE id=%s;",
        (note, datetime.now(), note_id),
    )


def delete_gpt_note(note_id):
    """Delete a note by id."""
    execute_query("DELETE FROM gpt_notes WHERE id=%s;", (note_id,))


# ---------------------------------------------------------------------------
# Stand-alone test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("Testing Supabase connection ...")
    init_tables()
    print("Tables ensured.")

    # Quick connectivity check
    rows = execute_query("SELECT version();", fetch=True)
    print("PostgreSQL version:", rows[0][0])
    print("Connection OK.")
