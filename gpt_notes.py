import streamlit as st
import psycopg2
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

    def get_notes(self, symbol):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM gpt_notes WHERE stock_symbol=%s ORDER BY created_at DESC",
                (symbol,))
            return cur.fetchall()

    def add_note(self, symbol, note):
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO gpt_notes (stock_symbol,note) VALUES (%s,%s)",
                (symbol, note))
            self.conn.commit()

    def update_note(self, note_id, note):
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE gpt_notes SET note=%s, updated_at=%s WHERE id=%s",
                (note, datetime.now(), note_id))
            self.conn.commit()

    def delete_note(self, note_id):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM gpt_notes WHERE id=%s", (note_id,))
            self.conn.commit()


# ---------------------------------------------------------
# Streamlit Page UI Component
# ---------------------------------------------------------
class GPTNotesUI:
    def __init__(self, db: GPTNotesDB):
        self.db = db

    def page(self, symbol: str):

        st.subheader("🧠 GPT Analysis Notes")
        st.caption(f"Stock → {symbol}")

        tab1, tab2 = st.tabs(["📄 View Notes", "✍ Add / Edit"])

        # ---------------- VIEW TAB ----------------
        with tab1:
            notes = self.db.get_notes(symbol)

            if not notes:
                st.info("No notes saved yet.")

            for n in notes:
                with st.container(border=True):

                    st.markdown(
                        f"<pre style='white-space:pre-wrap;font-family:monospace'>{n['note']}</pre>",
                        unsafe_allow_html=True
                    )

                    col1, col2 = st.columns(2)

                    if col1.button("✏ Edit", key=f"edit{n['id']}"):
                        st.session_state.edit_id = n["id"]
                        st.session_state.edit_text = n["note"]

                    if col2.button("🗑 Delete", key=f"del{n['id']}"):
                        self.db.delete_note(n["id"])
                        st.rerun()

        # ---------------- EDIT / ADD TAB ----------------
        with tab2:

            edit_id = st.session_state.get("edit_id", None)
            default_text = st.session_state.get("edit_text", "")

            text = st.text_area(
                "Paste GPT analysis",
                value=default_text,
                height=400,
                key=f"note_area_{symbol}"
            )

            col1, col2 = st.columns(2)

            # SAVE NEW
            if edit_id is None:
                if col1.button("💾 Save", key=f"save_new_{symbol}"):
                    if text.strip():
                        self.db.add_note(symbol, text)
                        st.success("Saved")
                        st.rerun()

            # UPDATE EXISTING
            else:
                if col1.button("✅ Update", key=f"update_note_{symbol}"):
                    self.db.update_note(edit_id, text)
                    st.session_state.edit_id = None
                    st.session_state.edit_text = ""
                    st.success("Updated")
                    st.rerun()

                if col2.button("Cancel", key=f"cancel_edit_{symbol}"):
                    st.session_state.edit_id = None
                    st.session_state.edit_text = ""
                    st.rerun()
