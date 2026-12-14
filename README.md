# BuySignalsUTBot

Streamlit app for UT Bot stock analysis, screening, notes, history, and snapshots.

## Local setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:SUPABASE_DATABASE_URL = "postgresql://..."
.\.venv\Scripts\streamlit run app.py
```

## Streamlit Community Cloud

Deploy `app.py` from the `main` branch. Dependencies are declared in `requirements.txt`.
Before deploying, add this value under **App settings → Secrets**:

```toml
SUPABASE_DATABASE_URL = "postgresql://YOUR_NEW_DATABASE_PASSWORD@HOST:PORT/postgres"
```

The connection string must never be committed to the repository. Rotate any password that was previously stored in source before setting this secret.
