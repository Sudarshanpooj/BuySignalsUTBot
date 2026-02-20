import streamlit as st
import psycopg2
import re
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

    def get_all_notes(self, search_query=None):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            if search_query:
                query = """
                    SELECT * FROM gpt_notes 
                    WHERE stock_symbol ILIKE %s OR note ILIKE %s
                    ORDER BY updated_at DESC
                """
                cur.execute(query, (f"%{search_query}%", f"%{search_query}%"))
            else:
                cur.execute("SELECT * FROM gpt_notes ORDER BY updated_at DESC")
            return cur.fetchall()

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

    def page(self, symbol: str = ""):
        st.markdown("""
<style>
#scrollTopBtn {
    display: none;
    position: fixed;
    bottom: 40px;   /* change position */
    right: 30px;    /* change position */
    z-index: 9999;
    font-size: 18px;
    border: none;
    outline: none;
    background-color: #111827;
    color: white;
    cursor: pointer;
    padding: 12px 15px;
    border-radius: 12px;
    box-shadow: 0 4px 10px rgba(0,0,0,0.25);
    transition: opacity 0.3s;
}
#scrollTopBtn:hover {
    background-color: #374151;
}
</style>

<button id="scrollTopBtn" onclick="topFunction()">🚀</button>

<script>
// Show button after scroll
window.onscroll = function() {
    let btn = document.getElementById("scrollTopBtn");
    if (document.body.scrollTop > 200 || document.documentElement.scrollTop > 200) {
        btn.style.display = "block";
    } else {
        btn.style.display = "none";
    }
};

// Scroll to top smoothly
function topFunction() {
    window.scrollTo({top: 0, behavior: 'smooth'});
}
</script>
""", unsafe_allow_html=True)
        st.subheader("🧠 GPT Analysis Notes")

        # Search bar
        search_query = st.text_input("🔍 Search Notes",
                                     placeholder="Search symbol or content...",
                                     key="notes_search")

        #tab1, tab2 = st.tabs(["📄 View Notes", "✍ Add / Edit"])
        tab2, tab1 = st.tabs(["✍ Add / Edit", "📄 View All Notes"])

        # ---------------- VIEW TAB ----------------
        with tab1:
            notes = self.db.get_all_notes(search_query)

            if not notes:
                st.info("No notes found.")

            for n in notes:
                with st.expander(f"📌 {n['stock_symbol']}", expanded=False):
                    st.markdown(
                        f"<div style='white-space:pre-wrap;font-family:Inter;padding:10px;background-color:#0e1117;border-radius:5px;font-size:0.69em;'>{n['note']}</div>",
                        unsafe_allow_html=True)    #monospace

                    st.caption(
                        f"Last updated: {n['updated_at'].strftime('%d %b %Y, %I:%M %p')}"
                    )

                    col1, col2 = st.columns(2)

                    if col1.button("✏ Edit", key=f"edit{n['id']}"):
                        st.session_state.edit_id = n["id"]
                        st.session_state.edit_text = n["note"]
                        st.session_state.edit_symbol = n["stock_symbol"]
                        st.rerun()

                    if col2.button("🗑 Delete", key=f"del{n['id']}"):
                        self.db.delete_note(n["id"])
                        st.rerun()

        # ---------------- EDIT / ADD TAB ----------------
        with tab2:
            edit_id = st.session_state.get("edit_id", None)
            default_text = st.session_state.get("edit_text", "")
            default_symbol = st.session_state.get("edit_symbol",
                                                  symbol if symbol else "")

            target_symbol = st.text_input(
                "Stock Symbol", value=default_symbol,
                key="note_target_symbol").upper().strip()

            text = st.text_area("Note your Analysis Here",
                                value=st.session_state.get("edit_text", ""),
                                height=480,
                                key="note_area_widget")

            # Update session state whenever the text area changes
            st.session_state.edit_text = text

            col1, col2, col3 = st.columns([1, 1, 1])

            # SAVE NEW
            if edit_id is None:
                if col1.button("💾 Save", key="save_new"):
                    if text.strip() and target_symbol:
                        self.db.add_note(target_symbol, text)
                        st.session_state.edit_text = "" # Clear after save
                        st.success("Saved")
                        st.rerun()
                    elif not target_symbol:
                        st.warning("Please enter a stock symbol")

                if col2.button("🧹 Clear", key="clear_new"):
                    st.session_state.edit_text = ""
                    st.rerun()

            # UPDATE EXISTING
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
