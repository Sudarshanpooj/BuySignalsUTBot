import os
import re
import threading
import time
from datetime import datetime

import psycopg2
import psycopg2.extras
import streamlit as st
import yfinance as yf

# ══════════════════════════════════════════════════════════════════
#  PRICE CACHE  —  lives in st.session_state, filled by a background
#  thread so it NEVER blocks the page from rendering.
# ══════════════════════════════════════════════════════════════════

_PRICE_KEY = "gn_price_store"  # {sym: (price, chg, ts)}
_PRICE_LOCK = threading.Lock()


@st.cache_data(ttl=300, show_spinner=False)
def _fetch_stock_price(sym: str):
    """Fetch current stock price and % change (cached for 5 minutes)."""
    try:
        for suffix in [".NS", ".BO"]:
            try:
                hist = yf.Ticker(sym + suffix).history(period="5d")
                if not hist.empty and len(hist) >= 2:
                    p = round(float(hist["Close"].iloc[-1]), 2)
                    p0 = round(float(hist["Close"].iloc[-2]), 2)
                    pct = round(((p - p0) / p0) * 100, 2)
                    return p, pct
            except Exception:
                pass
    except Exception:
        pass
    return None, None


def _background_fetch(syms: list[str]):
    """Runs in a daemon thread. Writes results into session_state price store."""
    results = {}
    for sym in syms:
        try:
            for suffix in [".NS", ".BO"]:
                try:
                    hist = yf.Ticker(sym + suffix).history(period="5d")
                    if not hist.empty and len(hist) >= 2:
                        p = round(float(hist["Close"].iloc[-1]), 2)
                        p0 = round(float(hist["Close"].iloc[-2]), 2)
                        results[sym] = (p, round(((p - p0) / p0) * 100, 2))
                        break
                except Exception:
                    pass
        except Exception:
            pass
        if sym not in results:
            results[sym] = (None, None)

    with _PRICE_LOCK:
        store = st.session_state.get(_PRICE_KEY, {})
        store.update(results)
        store["__done__"] = True
        st.session_state[_PRICE_KEY] = store


def _ensure_prices_loading(syms: tuple):
    """
    If prices aren't cached yet, kick off a background thread and return
    whatever is already in the store (may be empty on first load — that's fine).
    Page renders instantly either way.
    """
    store = st.session_state.get(_PRICE_KEY, {})
    missing = [s for s in syms if s not in store]
    if missing and not store.get("__fetching__"):
        store["__fetching__"] = True
        st.session_state[_PRICE_KEY] = store
        t = threading.Thread(target=_background_fetch, args=(missing,), daemon=True)
        t.start()
    return st.session_state.get(_PRICE_KEY, {})


# ══════════════════════════════════════════════════════════════════
#  DATABASE  (PostgreSQL via psycopg2)
# ══════════════════════════════════════════════════════════════════


class GPTNotesDB:
    def __init__(self):
        self._db_url = os.environ.get("DATABASE_URL")
        self._conn = None
        self._connect_with_retry()
        self._migrate()

    def _connect(self):
        self._conn = psycopg2.connect(self._db_url, connect_timeout=10)
        self._conn.autocommit = False

    def _connect_with_retry(self, retries: int = 5, delay: float = 2.0):
        """Retry initial connect to ride out transient DNS/network blips."""
        last_err = None
        for attempt in range(retries):
            try:
                self._connect()
                return
            except Exception as e:
                last_err = e
                if attempt < retries - 1:
                    time.sleep(delay)
        raise RuntimeError(
            f"Failed to connect to PostgreSQL after {retries} attempts: {last_err}"
        )

    def _ensure(self):
        """Return a live connection, reconnecting (with retry) if necessary."""
        try:
            if self._conn is None or self._conn.closed:
                self._connect_with_retry()
            else:
                with self._conn.cursor() as cur:
                    cur.execute("SELECT 1")
        except Exception:
            self._connect_with_retry()
        return self._conn

    def _migrate(self):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS gpt_notes (
                        id           SERIAL PRIMARY KEY,
                        stock_symbol TEXT NOT NULL,
                        note         TEXT NOT NULL,
                        watchlist    BOOLEAN DEFAULT FALSE,
                        archived     BOOLEAN DEFAULT FALSE,
                        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                for col_sql in [
                    "ALTER TABLE gpt_notes ADD COLUMN IF NOT EXISTS watchlist BOOLEAN DEFAULT FALSE",
                    "ALTER TABLE gpt_notes ADD COLUMN IF NOT EXISTS archived BOOLEAN DEFAULT FALSE",
                ]:
                    try:
                        cur.execute(col_sql)
                    except Exception:
                        conn.rollback()
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise RuntimeError(f"Migration failed: {e}")

    # ── read ──────────────────────────────────────────────────────
    @st.cache_data(ttl=60, show_spinner=False)
    def _query(_self, search, sort_by, asc, show_archived, watchlist_only):
        """Cached DB query — re-runs at most once per minute unless cache busted."""
        conds, params = [], []
        if not show_archived:
            conds.append("(archived IS NULL OR archived = FALSE)")
        if watchlist_only:
            conds.append("watchlist = TRUE")
        if search and search.strip():
            conds.append("(stock_symbol ILIKE %s OR note ILIKE %s)")
            params += [f"%{search}%", f"%{search}%"]
        where = ("WHERE " + " AND ".join(conds)) if conds else ""

        conn = _self._ensure()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(f"SELECT * FROM gpt_notes {where}", params or None)
                rows = [dict(r) for r in cur.fetchall()]
        except Exception:
            conn.rollback()
            raise

        for r in rows:
            m = re.search(r"([\d.]+)/10", r["stock_symbol"])
            r["score"] = float(m.group(1)) if m else None

        rows.sort(
            key=lambda x: (x["score"] is not None, x["score"] or 0)
            if sort_by == "score"
            else (True, x[sort_by]),
            reverse=not asc,
        )
        return rows

    def get_all_notes(
        self,
        search=None,
        sort_by="updated_at",
        asc=False,
        show_archived=False,
        watchlist_only=False,
    ):
        return self._query(search or "", sort_by, asc, show_archived, watchlist_only)

    # ── write ─────────────────────────────────────────────────────
    def _tag(self, symbol, note):
        m = re.search(r"Overall:\s*([\d.]+/10)", note)
        return f"{symbol} {m.group(1)}" if m else symbol

    def add_note(self, symbol, note):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO gpt_notes (stock_symbol, note) VALUES (%s, %s)",
                    (self._tag(symbol, note), note),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self._query.clear()

    def update_note(self, nid, note, symbol):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE gpt_notes SET note=%s, stock_symbol=%s, updated_at=%s WHERE id=%s",
                    (note, self._tag(symbol, note), datetime.now(), nid),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self._query.clear()

    def delete_note(self, nid):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM gpt_notes WHERE id=%s", (nid,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self._query.clear()

    def toggle_watchlist(self, nid, cur_val):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE gpt_notes SET watchlist=%s WHERE id=%s",
                    (not cur_val, nid),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self._query.clear()

    def toggle_archive(self, nid, cur_val):
        conn = self._ensure()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE gpt_notes SET archived=%s WHERE id=%s",
                    (not cur_val, nid),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        self._query.clear()


# ══════════════════════════════════════════════════════════════════
#  UI
# ══════════════════════════════════════════════════════════════════


class GPTNotesUI:
    def __init__(self, db: GPTNotesDB):
        self.db = db

    @staticmethod
    def _meta(score):
        if score >= 8:
            return dict(
                color="#1d4ed8",
                bg="rgba(29,78,216,0.12)",
                border="rgba(29,78,216,0.35)",
                label="Strong Institutional",
                icon="🔵",
                bar="#3b82f6",
            )
        if score >= 6:
            return dict(
                color="#16a34a",
                bg="rgba(22,163,74,0.12)",
                border="rgba(22,163,74,0.35)",
                label="Good",
                icon="🟢",
                bar="#22c55e",
            )
        if score >= 4:
            return dict(
                color="#ca8a04",
                bg="rgba(202,138,4,0.12)",
                border="rgba(202,138,4,0.35)",
                label="Weak",
                icon="🟡",
                bar="#eab308",
            )
        return dict(
            color="#dc2626",
            bg="rgba(220,38,38,0.12)",
            border="rgba(220,38,38,0.35)",
            label="Avoid",
            icon="🔴",
            bar="#ef4444",
        )

    @staticmethod
    def _inject_styles():
        st.markdown(
            """
<style>
@import url('https://fonts.googleapis.com/css2?family=Mulish:wght@400;500;600;700;800&display=swap');
html,body,[class*="css"]{font-family:'Mulish',sans-serif!important}
.gn-card{border-radius:8px;padding:16px;margin-bottom:8px;border:1px solid rgba(229,231,235,0.5);background:rgba(249,250,251,0.7)}
.gn-card:hover{background:rgba(243,244,246,0.8)}
.gn-bar-wrap{width:100%;height:3px;background:rgba(229,231,235,0.4);border-radius:2px;margin-top:6px}
.gn-bar{height:3px;border-radius:2px}
.gn-sym{font-size:0.95em;font-weight:700;color:#1f2937}
.gn-prev{font-size:0.85em;color:#6b7280;line-height:1.4;margin-top:6px}
.gn-note{font-size:0.7em;line-height:1.8;color:#374151;padding:14px;border-radius:6px;
    background:#ffffff;border:1px solid rgba(229,231,235,0.5);margin-top:8px;white-space:pre-wrap;
    word-wrap:break-word;font-family:'Segoe UI',sans-serif;font-weight:700}
.gn-ts{font-size:0.75em;color:#9ca3af;margin-top:6px}
.price-up{color:#10b981;font-weight:600}
.price-down{color:#ef4444;font-weight:600}
.price-pending{color:#9ca3af;font-size:0.75em}
.gn-heat{border-radius:6px;padding:12px;margin-bottom:6px;text-align:center;background:rgba(243,244,246,0.5);
    border:1px solid rgba(229,231,235,0.5);cursor:pointer}
.gn-heat:hover{background:rgba(229,231,235,0.5)}
.gn-header{font-size:1.4em;font-weight:800;color:#1f2937;margin:8px 0;text-shadow:0 1px 2px rgba(0,0,0,0.1)}
.gn-sub{font-size:0.7em;color:#9ca3af;font-weight:600;letter-spacing:.05em;text-transform:uppercase}
.gn-chip{display:inline-block;background:rgba(243,244,246,0.7);border:1px solid rgba(209,213,219,0.6);
    border-radius:16px;padding:4px 10px;font-size:0.75em;color:#4b5563;margin-right:6px;font-weight:500}
.stButton>button{background:rgba(243,244,246,0.5);border:1px solid rgba(209,213,219,0.5);color:#1f2937;padding:6px 12px;
    border-radius:6px;font-weight:600;transition:all 0.2s;cursor:pointer}
.stButton>button:hover{background:rgba(229,231,235,0.5);border-color:#9ca3af}
.stButton>button:active{background:rgba(209,213,219,0.5)}
@media(prefers-color-scheme:dark){
.gn-sym{color:#f3f4f6}
.gn-prev{color:#d1d5db}
.gn-note{color:#e5e7eb;background:rgba(31,41,55,0.4)}
.gn-ts{color:#9ca3af}
.gn-header{color:#f3f4f6}
.gn-sub{color:#9ca3af}
.gn-chip{background:rgba(31,41,55,0.5);border-color:rgba(75,85,99,0.4);color:#f3f4f6}
.stButton>button{background:rgba(31,41,55,0.5);border-color:rgba(75,85,99,0.4);color:#f3f4f6}
}
</style>""",
            unsafe_allow_html=True,
        )

    @staticmethod
    def _price_html(price, chg):
        if price is None:
            return "<span class='price-pending'>loading</span>"
        cls = "price-up" if chg >= 0 else "price-down"
        sign = "+" if chg >= 0 else ""
        return f"<span class='{cls}'>₹{price:,.0f} ({sign}{chg:.1f}%)</span>"

    def _card_html(self, n, m, price, chg):
        sym = n["stock_symbol"].split()[0]
        score = n.get("score")
        wl = "⭐" if n.get("watchlist") else "☆"
        note_text = n["note"].replace("<", "&lt;").replace(">", "&gt;")
        ts = (
            n["updated_at"].strftime("%d %b")
            if hasattr(n["updated_at"], "strftime")
            else str(n["updated_at"])
        )
        score_html = (
            f"<div style='font-weight:600;color:{m['color']};margin-top:4px;'>{m['icon']} {score:.1f}/10</div>"
            if score is not None else ""
        )
        bar_width = int(score * 10) if score is not None else 0
        return (
            f"<div class='gn-card'>"
            f"<div style='display:flex;justify-content:space-between;'>"
            f"<div><div class='gn-sym'>{sym} {wl}</div>"
            f"{score_html}</div>"
            f"</div>"
            f"<div class='gn-bar-wrap'><div class='gn-bar' style='width:{bar_width}%;background:{m['bar']};'></div></div>"
            f"<div class='gn-prev'>{note_text}</div>"
            f"<div class='gn-ts'>{ts}</div></div>"
        )

    # ── main ──────────────────────────────────────────────────────
    def page(self, symbol: str = ""):
        self._inject_styles()

        st.markdown(
            "<div class='gn-header'>🧠 GPT Analysis Notes</div>", unsafe_allow_html=True
        )

        # ── Stats — use cached notes, never blocks ────────────────
        all_notes = self.db.get_all_notes()
        total = len(all_notes)
        strong = sum(1 for n in all_notes if n.get("score") is not None and n["score"] >= 8)
        good   = sum(1 for n in all_notes if n.get("score") is not None and 6 <= n["score"] < 8)
        weak   = sum(1 for n in all_notes if n.get("score") is not None and 4 <= n["score"] < 6)
        avoid  = sum(1 for n in all_notes if n.get("score") is not None and n["score"] < 4)

        st.markdown(
            f"<div style='margin-bottom:14px;'>"
            f"<span class='gn-chip'>📊 {total} Total</span>"
            f"<span class='gn-chip' style='color:#3b82f6;border-color:#1d4ed855;'>🔵 {strong} Strong</span>"
            f"<span class='gn-chip' style='color:#22c55e;border-color:#16a34a55;'>🟢 {good} Good</span>"
            f"<span class='gn-chip' style='color:#eab308;border-color:#ca8a0455;'>🟡 {weak} Weak</span>"
            f"<span class='gn-chip' style='color:#ef4444;border-color:#dc262655;'>🔴 {avoid} Avoid</span>"
            f"</div>",
            unsafe_allow_html=True,
        )

        # ── Controls ──────────────────────────────────────────────
        c1, c2, c3 = st.columns([3, 1.5, 1.5])
        with c1:
            search = st.text_input(
                "",
                placeholder="🔍  Search symbol or content…",
                key="gn_search",
                label_visibility="collapsed",
            )
        with c2:
            sort_opt = st.selectbox(
                "",
                ["Latest", "Score ↓", "Score ↑"],
                key="gn_sort",
                label_visibility="collapsed",
            )
        with c3:
            filt = st.selectbox(
                "",
                ["All", "Watchlist ⭐", "Archived 📦"],
                key="gn_filt",
                label_visibility="collapsed",
            )

        sort_by = "score" if "Score" in sort_opt else "updated_at"
        asc = sort_opt == "Score ↑"

        tab_view, tab_edit = st.tabs(["📄  View Notes", "✍  Add / Edit"])

        # ══════════════════════════════════
        # VIEW TAB
        # ══════════════════════════════════
        with tab_view:
            notes = self.db.get_all_notes(
                search=search,
                sort_by=sort_by,
                asc=asc,
                show_archived=(filt == "Archived 📦"),
                watchlist_only=(filt == "Watchlist ⭐"),
            )

            if not notes:
                st.info(
                    "📭 No notes found. Try a different search or add new analysis."
                )
            else:
                for n in notes:
                    score = n.get("score")
                    m = self._meta(score if score is not None else 0)
                    sym = n["stock_symbol"].split()[0]
                    wl = "⭐" if n.get("watchlist") else "☆"
                    ts = (
                        n["updated_at"].strftime("%d %b")
                        if hasattr(n["updated_at"], "strftime")
                        else str(n["updated_at"])
                    )

                    # Fetch price
                    price, pct = _fetch_stock_price(sym)
                    price_str = ""
                    if price is not None:
                        pct_color = "🟢" if pct >= 0 else "🔴"
                        price_str = f" • ₹{price:,.0f} {pct_color} {pct:+.1f}%"

                    score_str = f" • {score:.1f}/10" if score is not None else ""

                    with st.expander(
                        f"**{sym}** {wl}{price_str}{score_str} • {ts}",
                        expanded=False,
                    ):
                        st.markdown(
                            f"<div class='gn-note'>{n['note'].replace('<', '&lt;').replace('>', '&gt;')}</div>",
                            unsafe_allow_html=True,
                        )
                        b1, b2, b3 = st.columns(3)
                        if b1.button(
                            "✍️ Edit", key=f"ge{n['id']}", use_container_width=True
                        ):
                            st.session_state.gn_edit_id = n["id"]
                            st.session_state.gn_edit_sym = n["stock_symbol"].split()[0]
                            st.session_state.gn_edit_txt = n["note"]
                            st.rerun()
                        if b2.button(
                            "⭐" if n.get("watchlist") else "☆",
                            key=f"gw{n['id']}",
                            use_container_width=True,
                        ):
                            self.db.toggle_watchlist(n["id"], n.get("watchlist", False))
                            st.rerun()
                        if b3.button(
                            "🗑 Delete", key=f"gd{n['id']}", use_container_width=True
                        ):
                            self.db.delete_note(n["id"])
                            st.rerun()

        # ══════════════════════════════════
        # EDIT TAB
        # ══════════════════════════════════
        with tab_edit:
            edit_id = st.session_state.get("gn_edit_id")
            lbl = "✏️ Edit Note" if edit_id else "➕ New Note"
            st.markdown(
                f"<h4 style='margin-top:0;color:#1f2937;'>{lbl}</h4>",
                unsafe_allow_html=True,
            )

            # Save/Clear buttons at top
            btn_col1, btn_col2, btn_col3 = st.columns(3)
            save_clicked = False
            if not edit_id:
                if btn_col1.button("💾 Save", key="gn_save", use_container_width=True):
                    save_clicked = True
                if btn_col2.button("🧹 Clear", key="gn_clr", use_container_width=True):
                    st.session_state.gn_edit_txt = ""
                    st.session_state.gn_sym_input = ""
                    st.session_state.gn_note_input = ""
                    st.rerun()
            else:
                if btn_col1.button("✅ Update", key="gn_upd", use_container_width=True):
                    save_clicked = True
                if btn_col2.button("🧹 Clear", key="gn_clr2", use_container_width=True):
                    st.session_state.gn_edit_txt = ""
                    st.session_state.gn_edit_sym = ""
                    st.session_state.gn_sym_input = ""
                    st.session_state.gn_note_input = ""
                    st.rerun()
                if btn_col3.button("✖ Cancel", key="gn_can", use_container_width=True):
                    st.session_state.gn_edit_id = None
                    st.session_state.gn_edit_txt = ""
                    st.session_state.gn_edit_sym = ""
                    st.rerun()

            sym_val = st.session_state.get("gn_edit_sym", symbol or "")
            txt_val = st.session_state.get("gn_edit_txt", "")

            target = (
                st.text_input(
                    "Stock Symbol",
                    value=sym_val,
                    key=f"gn_sym_input_{edit_id or 'new'}",
                    placeholder="e.g. STOCK CODE",
                )
                .upper()
                .strip()
            )

            note_text = st.text_area(
                "Analysis Note",
                value=txt_val,
                height=420,
                key=f"gn_note_input_{edit_id or 'new'}",
                placeholder="Paste GPT analysis here…\nTip: Include 'Overall: X/10' to auto-score.",
            )

            # ── Normalize toggle ───────────────────────────────────
            if "gn_normalize" not in st.session_state:
                st.session_state["gn_normalize"] = False
            normalize = st.toggle(
                "✂️ Normalize whitespace on Save",
                key="gn_normalize",
                help="When ON: removes extra spaces & collapses excessive blank lines while keeping meaningful structure. When OFF: saves text exactly as typed.",
            )

            wc = len(note_text.split()) if note_text.strip() else 0
            st.caption(f"📝 {wc} words · {len(note_text)} characters")

            # Handle save action
            if save_clicked:
                if note_text.strip() and target:
                    final_text = self._normalize_whitespace(note_text) if normalize else note_text
                    if edit_id:
                        self.db.update_note(edit_id, final_text, target)
                        self._clear_edit()
                    else:
                        self.db.add_note(target, final_text)
                        st.session_state.pop(_PRICE_KEY, None)
                        st.session_state.gn_edit_txt = ""
                    st.success("Saved!")
                    st.rerun()
                else:
                    st.warning("Enter a symbol and note.")

    @staticmethod
    def _normalize_whitespace(text: str) -> str:
        """
        Normalize whitespace in note text:
        - Strip trailing spaces from each line
        - Collapse runs of 3+ blank lines down to 2 blank lines
        - Collapse multiple spaces within a line to a single space
          (but preserve leading indentation structure)
        - Strip overall leading/trailing blank lines
        """
        lines = text.splitlines()
        cleaned = []
        blank_run = 0
        for line in lines:
            stripped = line.rstrip()
            leading = len(stripped) - len(stripped.lstrip())
            indent = stripped[:leading]
            body = re.sub(r" {2,}", " ", stripped[leading:])
            stripped = indent + body

            if stripped == "":
                blank_run += 1
                if blank_run <= 1:
                    cleaned.append("")
            else:
                blank_run = 0
                cleaned.append(stripped)

        while cleaned and cleaned[0] == "":
            cleaned.pop(0)
        while cleaned and cleaned[-1] == "":
            cleaned.pop()

        return "\n".join(cleaned)

    def _set_edit(self, n):
        st.session_state.gn_edit_id = n["id"]
        st.session_state.gn_edit_txt = n["note"]
        st.session_state.gn_edit_sym = n["stock_symbol"].split()[0]

    def _clear_edit(self):
        st.session_state.gn_edit_id = None
        st.session_state.gn_edit_txt = ""
        st.session_state.gn_edit_sym = ""
