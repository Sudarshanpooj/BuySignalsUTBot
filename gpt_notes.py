import streamlit as st
import psycopg2
import re
import pandas as pd
import yfinance as yf
from psycopg2.extras import RealDictCursor
from datetime import datetime

class GPTNotesDB:

    def __init__(self, db_config: dict):
        if "dsn" in db_config:
            self.conn = psycopg2.connect(db_config["dsn"])
        else:
            self.conn = psycopg2.connect(**db_config)
        self.create_table()

    def create_table(self):
        with self.conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS gpt_notes (
                    id SERIAL PRIMARY KEY,
                    stock_symbol TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            self.conn.commit()

    def get_all_notes(self, search_query=None, sort_by="updated_at", ascending=False):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            base_query = "SELECT * FROM gpt_notes"
            params = []
            if search_query:
                base_query += " WHERE stock_symbol ILIKE %s OR note ILIKE %s"
                params = [f"%{search_query}%", f"%{search_query}%"]
            
            cur.execute(base_query, params)
            rows = cur.fetchall()
            
            # Post-process for sorting by Score if needed
            processed_rows = []
            for row in rows:
                score = 0.0
                score_match = re.search(r"([\d.]+)/10", row['stock_symbol'])
                if score_match:
                    try:
                        score = float(score_match.group(1))
                    except:
                        pass
                row_dict = dict(row)
                row_dict['score'] = score
                processed_rows.append(row_dict)
            
            if sort_by == "score":
                processed_rows.sort(key=lambda x: x['score'], reverse=not ascending)
            else:
                processed_rows.sort(key=lambda x: x[sort_by], reverse=not ascending)
                
            return processed_rows

    def get_notes(self, symbol):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM gpt_notes WHERE stock_symbol=%s ORDER BY updated_at DESC",
                (symbol, ))
            return cur.fetchall()

    def add_note(self, symbol, note):
        # Extract rating like "Overall: 6.5/10"
        rating_match = re.search(r"Overall:\s*([\d.]+/10)", note)
        if rating_match:
            rating = rating_match.group(1)
            symbol = f"{symbol} {rating}"

        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO gpt_notes (stock_symbol,note) VALUES (%s,%s)",
                (symbol, note))
            self.conn.commit()

    def update_note(self, note_id, note, symbol):
        # Extract rating like "Overall: 6.5/10"
        rating_match = re.search(r"Overall:\s*([\d.]+/10)", note)
        if rating_match:
            rating = rating_match.group(1)
            symbol = f"{symbol} {rating}"

        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE gpt_notes SET note=%s, stock_symbol=%s, updated_at=%s WHERE id=%s",
                (note, symbol, datetime.now(), note_id))
            self.conn.commit()

    def delete_note(self, note_id):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM gpt_notes WHERE id=%s", (note_id, ))
            self.conn.commit()

# ---------------------------------------------------------
# Streamlit Page UI Component
# ---------------------------------------------------------
class GPTNotesUI:

    def __init__(self, db: GPTNotesDB):
        self.db = db

    @st.cache_data(ttl=300)
    def get_live_data(_self, symbol):
        try:
            base_sym = symbol.split(' ')[0]
            for suffix in ['.NS', '.BO']:
                t = yf.Ticker(base_sym + suffix)
                hist = t.history(period="2d")
                if not hist.empty:
                    price = hist['Close'].iloc[-1]
                    prev_close = hist['Close'].iloc[-2] if len(hist) > 1 else price
                    change = ((price - prev_close) / prev_close) * 100
                    return price, change
            return None, None
        except:
            return None, None

    def get_score_color(self, score):
        if score >= 8: return "#1e3a8a", "Strong Institutional" # Dark Blue
        if score >= 6: return "#059669", "Good" # Green
        if score >= 4: return "#d97706", "Weak" # Yellow/Orange
        return "#dc2626", "Avoid" # Red

    def page(self, symbol: str = ""):
        st.markdown("""
            <style>
            .note-card {
                border-radius: 10px;
                padding: 15px;
                margin-bottom: 15px;
                border: 1px solid #333;
                background-color: #0e1117;
            }
            .score-pill {
                padding: 2px 8px;
                border-radius: 12px;
                font-size: 0.8em;
                font-weight: bold;
                color: white;
            }
            .price-up { color: #28a745; }
            .price-down { color: #dc3545; }
            </style>
        """, unsafe_allow_html=True)

        st.subheader("🧠 GPT Analysis Notes")

        # Layout for Search and Sort
        col_s1, col_s2 = st.columns([2, 1])
        with col_s1:
            search_query = st.text_input("🔍 Search Notes", placeholder="Symbol or content...", key="notes_search", label_visibility="collapsed")
        with col_s2:
            sort_option = st.selectbox("Sort By", ["Latest", "Score (High)", "Score (Low)"], label_visibility="collapsed")
        
        sort_by = "updated_at"
        ascending = False
        if sort_option == "Score (High)":
            sort_by = "score"
            ascending = False
        elif sort_option == "Score (Low)":
            sort_by = "score"
            ascending = True

        tab2, tab1 = st.tabs(["✍ Add / Edit", "📄 View All Notes"])

        with tab1:
            notes = self.db.get_all_notes(search_query, sort_by=sort_by, ascending=ascending)
            if not notes:
                st.info("No notes found.")
            else:
                # Grid View (2 columns)
                cols = st.columns(2)
                for i, n in enumerate(notes):
                    with cols[i % 2]:
                        score = n.get('score', 0.0)
                        color, meaning = self.get_score_color(score)
                        
                        price, change = self.get_live_data(n['stock_symbol'])
                        price_html = ""
                        if price:
                            c_class = "price-up" if change >= 0 else "price-down"
                            price_html = f"<div class='{c_class}' style='font-size: 0.9em;'>₹{price:.2f} ({change:+.1f}%)</div>"

                        with st.expander(f"📌 {n['stock_symbol']}", expanded=False):
                            st.markdown(f"""
                                <div style='display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;'>
                                    <span class='score-pill' style='background-color: {color};'>{meaning}</span>
                                    {price_html}
                                </div>
                            """, unsafe_allow_html=True)
                            
                            st.markdown(
                                f"<div style='white-space:pre-wrap;font-family:Inter;padding:10px;background-color:#161b22;border-radius:5px;font-size:0.85em;border-left: 4px solid {color};'>{n['note']}</div>",
                                unsafe_allow_html=True)
                            
                            st.caption(f"Last updated: {n['updated_at'].strftime('%d %b, %I:%M %p')}")
                            
                            ecol1, ecol2 = st.columns(2)
                            if ecol1.button("✏ Edit", key=f"edit{n['id']}"):
                                st.session_state.edit_id = n["id"]
                                st.session_state.edit_text = n["note"]
                                st.session_state.edit_symbol = n["stock_symbol"]
                                st.rerun()
                            if ecol2.button("🗑 Delete", key=f"del{n['id']}"):
                                self.db.delete_note(n["id"])
                                st.rerun()

        with tab2:
            edit_id = st.session_state.get("edit_id", None)
            default_text = st.session_state.get("edit_text", "")
            default_symbol = st.session_state.get("edit_symbol", symbol if symbol else "")

            target_symbol = st.text_input("Stock Symbol", value=default_symbol, key="note_target_symbol").upper().strip()
            text = st.text_area("Note your Analysis Here", value=default_text, height=400, key="note_area_widget")
            st.session_state.edit_text = text

            col1, col2, col3 = st.columns([1, 1, 1])
            if edit_id is None:
                if col1.button("💾 Save", key="save_new"):
                    if text.strip() and target_symbol:
                        self.db.add_note(target_symbol, text)
                        st.session_state.edit_text = ""
                        st.success("Saved")
                        st.rerun()
                if col2.button("🧹 Clear", key="clear_new"):
                    st.session_state.edit_text = ""
                    st.rerun()
            else:
                if col1.button("✅ Update", key="update_note"):
                    if text.strip() and target_symbol:
                        self.db.update_note(edit_id, text, target_symbol)
                        st.session_state.edit_id = None
                        st.session_state.edit_text = ""
                        st.session_state.edit_symbol = ""
                        st.success("Updated")
                        st.rerun()
                if col2.button("🧹 Clear", key="clear_edit"):
                    st.session_state.edit_text = ""
                    st.rerun()
                if col3.button("Cancel", key="cancel_edit"):
                    st.session_state.edit_id = None
                    st.session_state.edit_text = ""
                    st.session_state.edit_symbol = ""
                    st.rerun()
