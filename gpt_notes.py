import re
import threading
from datetime import datetime

import psycopg2
import streamlit as st
import yfinance as yf
from psycopg2.extras import RealDictCursor

# ══════════════════════════════════════════════════════════════════
#  PRICE CACHE  —  lives in st.session_state, filled by a background
#  thread so it NEVER blocks the page from rendering.
# ══════════════════════════════════════════════════════════════════

_PRICE_KEY  = "gn_price_store"   # {sym: (price, chg, ts)}
_PRICE_LOCK = threading.Lock()


def _background_fetch(syms: list[str]):
    """Runs in a daemon thread. Writes results into session_state price store."""
    results = {}
    for sym in syms:
        try:
            for suffix in [".NS", ".BO"]:
                hist = yf.Ticker(sym + suffix).history(period="5d")
                if not hist.empty and len(hist) >= 2:
                    p  = round(float(hist["Close"].iloc[-1]), 2)
                    p0 = round(float(hist["Close"].iloc[-2]), 2)
                    results[sym] = (p, round(((p - p0) / p0) * 100, 2))
                    break
        except Exception:
            pass
        if sym not in results:
            results[sym] = (None, None)

    with _PRICE_LOCK:
        store = st.session_state.get(_PRICE_KEY, {})
        store.update(results)
        # Mark fetch complete for this set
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
#  DATABASE
# ══════════════════════════════════════════════════════════════════

class GPTNotesDB:
    def __init__(self, db_config: dict):
        self._cfg = db_config
        self._connect()
        self._migrate()

    def _connect(self):
        c = self._cfg
        self.conn = psycopg2.connect(c["dsn"]) if "dsn" in c else psycopg2.connect(**c)

    def _ensure(self):
        try:
            if self.conn.closed:
                self._connect()
            else:
                with self.conn.cursor() as cur:
                    cur.execute("SELECT 1")
        except Exception:
            self._connect()
        return self.conn

    def _migrate(self):
        with self._ensure().cursor() as cur:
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
            for col, dtype in [("watchlist", "BOOLEAN DEFAULT FALSE"),
                                ("archived",  "BOOLEAN DEFAULT FALSE")]:
                cur.execute(f"""
                    DO $$ BEGIN
                        ALTER TABLE gpt_notes ADD COLUMN IF NOT EXISTS {col} {dtype};
                    EXCEPTION WHEN duplicate_column THEN NULL; END $$
                """)
            self.conn.commit()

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

        with _self._ensure().cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(f"SELECT * FROM gpt_notes {where}", params)
            rows = [dict(r) for r in cur.fetchall()]

        for r in rows:
            m = re.search(r"([\d.]+)/10", r["stock_symbol"])
            r["score"] = float(m.group(1)) if m else 0.0

        rows.sort(
            key=lambda x: x["score"] if sort_by == "score" else x[sort_by],
            reverse=not asc
        )
        return rows

    def get_all_notes(self, search=None, sort_by="updated_at", asc=False,
                      show_archived=False, watchlist_only=False):
        return self._query(search or "", sort_by, asc, show_archived, watchlist_only)

    # ── write ─────────────────────────────────────────────────────
    def _tag(self, symbol, note):
        m = re.search(r"Overall:\s*([\d.]+/10)", note)
        return f"{symbol} {m.group(1)}" if m else symbol

    def add_note(self, symbol, note):
        with self._ensure().cursor() as cur:
            cur.execute("INSERT INTO gpt_notes (stock_symbol,note) VALUES (%s,%s)",
                        (self._tag(symbol, note), note))
            self.conn.commit()
        self._query.clear()

    def update_note(self, nid, note, symbol):
        with self._ensure().cursor() as cur:
            cur.execute("UPDATE gpt_notes SET note=%s,stock_symbol=%s,updated_at=%s WHERE id=%s",
                        (note, self._tag(symbol, note), datetime.now(), nid))
            self.conn.commit()
        self._query.clear()

    def delete_note(self, nid):
        with self._ensure().cursor() as cur:
            cur.execute("DELETE FROM gpt_notes WHERE id=%s", (nid,))
            self.conn.commit()
        self._query.clear()

    def toggle_watchlist(self, nid, cur_val):
        with self._ensure().cursor() as cur:
            cur.execute("UPDATE gpt_notes SET watchlist=%s WHERE id=%s", (not cur_val, nid))
            self.conn.commit()
        self._query.clear()

    def toggle_archive(self, nid, cur_val):
        with self._ensure().cursor() as cur:
            cur.execute("UPDATE gpt_notes SET archived=%s WHERE id=%s", (not cur_val, nid))
            self.conn.commit()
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
            return dict(color="#1d4ed8", bg="rgba(29,78,216,0.12)",
                        border="rgba(29,78,216,0.35)", label="Strong Institutional",
                        icon="🔵", bar="#3b82f6")
        if score >= 6:
            return dict(color="#16a34a", bg="rgba(22,163,74,0.12)",
                        border="rgba(22,163,74,0.35)", label="Good",
                        icon="🟢", bar="#22c55e")
        if score >= 4:
            return dict(color="#ca8a04", bg="rgba(202,138,4,0.12)",
                        border="rgba(202,138,4,0.35)", label="Weak",
                        icon="🟡", bar="#eab308")
        return dict(color="#dc2626", bg="rgba(220,38,38,0.12)",
                    border="rgba(220,38,38,0.35)", label="Avoid",
                    icon="🔴", bar="#ef4444")

    @staticmethod
    def _inject_styles():
        st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Syne:wght@400;600;700;800&display=swap');
html,body,[class*="css"]{font-family:'Syne',sans-serif!important}
.stApp{background-color:#080c14}
.gn-card{border-radius:14px;padding:18px 20px;margin-bottom:4px;position:relative;
    overflow:hidden;transition:transform .15s,box-shadow .15s}
.gn-card:hover{transform:translateY(-2px);box-shadow:0 8px 28px rgba(0,0,0,.5)!important}
.gn-card::before{content:'';position:absolute;top:0;left:0;right:0;height:1px;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.07),transparent)}
.gn-bar-wrap{width:100%;height:4px;background:#1c2333;border-radius:2px;margin-top:8px}
.gn-bar{height:4px;border-radius:2px}
.gn-pill{display:inline-block;padding:3px 9px;border-radius:20px;font-size:.7em;
    font-weight:700;letter-spacing:.05em;text-transform:uppercase;
    font-family:'JetBrains Mono',monospace}
.gn-sym{font-size:1.05em;font-weight:800;letter-spacing:.06em;text-transform:uppercase;
    font-family:'Syne',sans-serif;color:#f0f4ff}
.gn-prev{font-size:.8em;color:#8b97b0;line-height:1.55;font-family:'JetBrains Mono',monospace;
    margin-top:8px;display:-webkit-box;-webkit-line-clamp:3;
    -webkit-box-orient:vertical;overflow:hidden}
.gn-note{font-family:'JetBrains Mono',monospace;font-size:.82em;line-height:1.7;
    color:#c8d4e8;white-space:pre-wrap;padding:14px 16px;border-radius:8px;
    background:rgba(255,255,255,.03);border:1px solid rgba(255,255,255,.06);margin-top:10px}
.gn-ts{font-size:.72em;color:#374151;font-family:'JetBrains Mono',monospace;margin-top:8px}
.price-up{color:#22c55e;font-weight:700}
.price-down{color:#f87171;font-weight:700}
.price-pending{color:#374151;font-size:.78em;font-family:'JetBrains Mono',monospace}
.gn-heat{border-radius:10px;padding:14px 16px;margin-bottom:10px;text-align:center;
    cursor:pointer;transition:transform .15s,filter .15s}
.gn-heat:hover{transform:scale(1.04);filter:brightness(1.15)}
.gn-header{font-family:'Syne',sans-serif;font-size:1.5em;font-weight:800;
    letter-spacing:-.02em;color:#f0f4ff}
.gn-sub{font-size:.78em;color:#475569;font-family:'JetBrains Mono',monospace;
    letter-spacing:.07em;text-transform:uppercase}
.gn-chip{display:inline-block;background:#0d1220;border:1px solid #1e2d45;
    border-radius:20px;padding:4px 12px;font-size:.74em;
    font-family:'JetBrains Mono',monospace;color:#64748b;margin-right:5px}
.stTextInput input,.stTextArea textarea{background:#0d1220!important;
    border:1px solid #1e2d45!important;border-radius:10px!important;
    color:#e2e8f0!important;font-family:'JetBrains Mono',monospace!important;font-size:.88em!important}
.stTextInput input:focus,.stTextArea textarea:focus{border-color:#3b5bdb!important;
    box-shadow:0 0 0 2px rgba(59,91,219,.2)!important}
.stButton>button{background:#111827;border:1px solid #1e2d45;color:#94a3b8;
    border-radius:8px;font-family:'Syne',sans-serif;font-size:.82em;
    font-weight:600;letter-spacing:.03em;transition:all .18s}
.stButton>button:hover{background:#1e293b;border-color:#3b5bdb;color:#e2e8f0}
.stTabs [data-baseweb="tab"]{font-family:'Syne',sans-serif!important;font-weight:700!important;
    letter-spacing:.04em!important;font-size:.88em!important;color:#4b5563!important}
.stTabs [aria-selected="true"]{color:#e2e8f0!important}
.stTabs [data-baseweb="tab-highlight"]{background-color:#3b5bdb!important}
[data-testid="stSidebar"]{background:#090d16!important}
</style>""", unsafe_allow_html=True)

    @staticmethod
    def _price_html(price, chg):
        if price is None:
            return "<span class='price-pending'>loading…</span>"
        cls  = "price-up" if chg >= 0 else "price-down"
        sign = "+" if chg >= 0 else ""
        return (f"<span class='{cls}' style='font-size:.88em;"
                f"font-family:JetBrains Mono,monospace;'>"
                f"₹{price:,.2f}"
                f"<span style='opacity:.8'> ({sign}{chg:.1f}%)</span></span>")

    def _card_html(self, n, m, price, chg):
        sym   = n["stock_symbol"].split()[0]
        score = n.get("score", 0.0)
        wl    = "⭐" if n.get("watchlist") else "☆"
        prev  = n["note"][:180].replace("<","&lt;").replace(">","&gt;")
        dots  = "…" if len(n["note"]) > 180 else ""
        ts    = (n["updated_at"].strftime("%d %b · %I:%M %p")
                 if hasattr(n["updated_at"], "strftime") else str(n["updated_at"]))
        return (
            f"<div class='gn-card' style='background:{m['bg']};"
            f"border:1px solid {m['border']};box-shadow:0 4px 18px rgba(0,0,0,.3);'>"
            f"<div style='display:flex;justify-content:space-between;align-items:flex-start;'>"
            f"<div><div class='gn-sym'>{sym} <span style='cursor:pointer'>{wl}</span></div>"
            f"<div style='margin-top:5px;display:flex;gap:7px;align-items:center;'>"
            f"<span class='gn-pill' style='background:{m['color']}1a;color:{m['color']};"
            f"border:1px solid {m['color']}44;'>{m['icon']} {score:.1f}/10</span>"
            f"<span class='gn-pill' style='background:#1e293b;color:#64748b;"
            f"border:1px solid #1e2d45;'>{m['label']}</span></div></div>"
            f"<div style='text-align:right;padding-top:2px;'>{self._price_html(price,chg)}</div>"
            f"</div>"
            f"<div class='gn-bar-wrap'><div class='gn-bar' "
            f"style='width:{int(score*10)}%;background:{m['bar']};'></div></div>"
            f"<div class='gn-prev'>{prev}{dots}</div>"
            f"<div class='gn-ts'>Updated {ts}</div></div>"
        )

    # ── main ──────────────────────────────────────────────────────
    def page(self, symbol: str = ""):
        self._inject_styles()

        st.markdown(
            "<div style='margin-bottom:18px;'>"
            "<div class='gn-sub'>PORTFOLIO INTELLIGENCE</div>"
            "<div class='gn-header'>🧠 GPT Analysis Notes</div></div>",
            unsafe_allow_html=True
        )

        # ── Stats — use cached notes, never blocks ────────────────
        all_notes = self.db.get_all_notes()
        total  = len(all_notes)
        strong = sum(1 for n in all_notes if n.get("score",0) >= 8)
        good   = sum(1 for n in all_notes if 6 <= n.get("score",0) < 8)
        weak   = sum(1 for n in all_notes if 4 <= n.get("score",0) < 6)
        avoid  = sum(1 for n in all_notes if n.get("score",0) < 4)

        st.markdown(
            f"<div style='margin-bottom:14px;'>"
            f"<span class='gn-chip'>📊 {total} Total</span>"
            f"<span class='gn-chip' style='color:#3b82f6;border-color:#1d4ed855;'>🔵 {strong} Strong</span>"
            f"<span class='gn-chip' style='color:#22c55e;border-color:#16a34a55;'>🟢 {good} Good</span>"
            f"<span class='gn-chip' style='color:#eab308;border-color:#ca8a0455;'>🟡 {weak} Weak</span>"
            f"<span class='gn-chip' style='color:#ef4444;border-color:#dc262655;'>🔴 {avoid} Avoid</span>"
            f"</div>",
            unsafe_allow_html=True
        )

        # ── Controls ──────────────────────────────────────────────
        c1, c2, c3, c4 = st.columns([3, 1.5, 1, 1])
        with c1:
            search = st.text_input("", placeholder="🔍  Search symbol or content…",
                                   key="gn_search", label_visibility="collapsed")
        with c2:
            sort_opt = st.selectbox("", ["Latest","Score ↓","Score ↑"],
                                    key="gn_sort", label_visibility="collapsed")
        with c3:
            view_mode = st.selectbox("", ["Grid","Heatmap"],
                                     key="gn_view", label_visibility="collapsed")
        with c4:
            filt = st.selectbox("", ["All","Watchlist ⭐","Archived 📦"],
                                key="gn_filt", label_visibility="collapsed")

        sort_by = "score" if "Score" in sort_opt else "updated_at"
        asc     = sort_opt == "Score ↑"

        tab_view, tab_edit = st.tabs(["📄  View Notes", "✍  Add / Edit"])

        # ══════════════════════════════════
        # VIEW TAB
        # ══════════════════════════════════
        with tab_view:
            notes = self.db.get_all_notes(
                search=search, sort_by=sort_by, asc=asc,
                show_archived=(filt=="Archived 📦"),
                watchlist_only=(filt=="Watchlist ⭐"),
            )

            if not notes:
                st.markdown(
                    "<div style='text-align:center;padding:60px 0;color:#374151;'>"
                    "<div style='font-size:2.5em;margin-bottom:10px;'>📭</div>"
                    "<div style='font-family:Syne,sans-serif;font-weight:700;'>No notes found</div>"
                    "<div style='font-size:.8em;margin-top:4px;font-family:JetBrains Mono,monospace;'>"
                    "Try a different search or add new analysis</div></div>",
                    unsafe_allow_html=True
                )
            else:
                # ── Kick off background price fetch — NON-BLOCKING ──
                # Page renders immediately; prices fill in on next interaction
                # or when user manually refreshes prices.
                syms       = tuple(sorted({n["stock_symbol"].split()[0] for n in notes}))
                price_store = _ensure_prices_loading(syms)
                prices_done = price_store.get("__done__", False)

                if not prices_done:
                    st.caption("⏳ Live prices loading in background…")

                # ── HEATMAP ──────────────────────────────────────
                if view_mode == "Heatmap":
                    st.markdown(
                        "<div style='margin-bottom:8px;color:#374151;font-size:.76em;"
                        "font-family:JetBrains Mono,monospace;letter-spacing:.07em;'>"
                        "CLICK A TILE TO EXPAND NOTE</div>",
                        unsafe_allow_html=True
                    )
                    cols = st.columns(4)
                    for i, n in enumerate(notes):
                        m     = self._meta(n.get("score",0))
                        score = n.get("score", 0.0)
                        sym   = n["stock_symbol"].split()[0]
                        opac  = min(0.45 + (score/10)*0.52, 1.0)
                        with cols[i % 4]:
                            st.markdown(
                                f"<div class='gn-heat' style='background:{m['color']};"
                                f"opacity:{opac:.2f};'>"
                                f"<div style='font-size:.85em;font-weight:800;color:#fff;"
                                f"font-family:Syne,sans-serif;letter-spacing:.06em;'>{sym}</div>"
                                f"<div style='font-size:1.4em;font-weight:800;color:#fff;"
                                f"font-family:JetBrains Mono,monospace;'>{score:.1f}</div>"
                                f"<div style='font-size:.68em;color:rgba(255,255,255,.75);"
                                f"font-family:JetBrains Mono,monospace;'>{m['label']}</div></div>",
                                unsafe_allow_html=True
                            )
                            with st.expander("▸ view note", expanded=False):
                                st.markdown(
                                    f"<div class='gn-note'>{n['note']}</div>",
                                    unsafe_allow_html=True
                                )
                                e1, e2, e3 = st.columns(3)
                                if e1.button("✏ Edit", key=f"hme{n['id']}"):
                                    self._set_edit(n); st.rerun()
                                if e2.button("⭐" if not n.get("watchlist") else "★ WL",
                                             key=f"hmw{n['id']}"):
                                    self.db.toggle_watchlist(n["id"], n.get("watchlist",False))
                                    st.rerun()
                                if e3.button("🗑 Del", key=f"hmd{n['id']}"):
                                    self.db.delete_note(n["id"]); st.rerun()

                # ── GRID ─────────────────────────────────────────
                else:
                    cols = st.columns(2)
                    for i, n in enumerate(notes):
                        m          = self._meta(n.get("score",0))
                        sym        = n["stock_symbol"].split()[0]
                        price, chg = price_store.get(sym, (None, None))
                        with cols[i % 2]:
                            st.markdown(
                                self._card_html(n, m, price, chg),
                                unsafe_allow_html=True
                            )
                            b1, b2, b3, b4 = st.columns(4)
                            if b1.button("✏ Edit", key=f"ge{n['id']}"):
                                self._set_edit(n); st.rerun()
                            if b2.button("★ WL" if n.get("watchlist") else "☆ WL",
                                         key=f"gw{n['id']}"):
                                self.db.toggle_watchlist(n["id"], n.get("watchlist",False))
                                st.rerun()
                            if b3.button("📤 Restore" if n.get("archived") else "📦 Archive",
                                         key=f"ga{n['id']}"):
                                self.db.toggle_archive(n["id"], n.get("archived",False))
                                st.rerun()
                            if b4.button("🗑 Del", key=f"gd{n['id']}"):
                                self.db.delete_note(n["id"]); st.rerun()

                # ── Manual refresh button (doesn't block page) ────
                if st.button("🔄 Refresh Prices", key="gn_refresh"):
                    st.session_state.pop(_PRICE_KEY, None)
                    st.rerun()

        # ══════════════════════════════════
        # EDIT TAB
        # ══════════════════════════════════
        with tab_edit:
            edit_id = st.session_state.get("gn_edit_id")
            lbl = "✏️  Editing Note" if edit_id else "➕  New Analysis Note"
            st.markdown(
                f"<div style='font-family:Syne,sans-serif;font-weight:800;"
                f"font-size:1.05em;color:#94a3b8;margin-bottom:12px;'>{lbl}</div>",
                unsafe_allow_html=True
            )
            target = st.text_input(
                "Stock Symbol",
                value=st.session_state.get("gn_edit_sym", symbol or ""),
                key="gn_sym_input", placeholder="e.g. KRISHNADEF"
            ).upper().strip()

            note_text = st.text_area(
                "Analysis Note",
                value=st.session_state.get("gn_edit_txt", ""),
                height=420, key="gn_note_input",
                placeholder="Paste GPT analysis here…\nTip: Include 'Overall: X/10' to auto-score."
            )
            wc = len(note_text.split()) if note_text.strip() else 0
            st.markdown(
                f"<div style='font-size:.74em;color:#374151;"
                f"font-family:JetBrains Mono,monospace;"
                f"margin-top:-6px;margin-bottom:12px;'>"
                f"{wc} words · {len(note_text)} chars</div>",
                unsafe_allow_html=True
            )
            c1, c2, c3 = st.columns(3)
            if not edit_id:
                if c1.button("💾  Save Note", key="gn_save", use_container_width=True):
                    if note_text.strip() and target:
                        self.db.add_note(target, note_text)
                        st.session_state.pop(_PRICE_KEY, None)
                        st.session_state.gn_edit_txt = ""
                        st.success("✅ Saved!"); st.rerun()
                    else:
                        st.warning("Enter a symbol and note.")
                if c2.button("🧹  Clear", key="gn_clr", use_container_width=True):
                    st.session_state.gn_edit_txt = ""; st.rerun()
            else:
                if c1.button("✅  Update", key="gn_upd", use_container_width=True):
                    if note_text.strip() and target:
                        self.db.update_note(edit_id, note_text, target)
                        self._clear_edit(); st.success("✅ Updated!"); st.rerun()
                    else:
                        st.warning("Symbol and note cannot be empty.")
                if c2.button("🧹  Clear",  key="gn_clr2", use_container_width=True):
                    st.session_state.gn_edit_txt = ""; st.rerun()
                if c3.button("✖  Cancel", key="gn_can",  use_container_width=True):
                    self._clear_edit(); st.rerun()

    def _set_edit(self, n):
        st.session_state.gn_edit_id  = n["id"]
        st.session_state.gn_edit_txt = n["note"]
        st.session_state.gn_edit_sym = n["stock_symbol"].split()[0]

    def _clear_edit(self):
        st.session_state.gn_edit_id  = None
        st.session_state.gn_edit_txt = ""
        st.session_state.gn_edit_sym = ""