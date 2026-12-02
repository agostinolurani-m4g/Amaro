---
paths:
  - "apps/web/**/*.py"
---
# Python (apps/web)

- Python 3.11+, FastAPI, SQLAlchemy 2 (stile `session.query` già in uso), pydantic **v1** (`from pydantic import BaseSettings`): non usare API v2.
- Importi sempre in **centesimi** (`*_cents: int`); formattazione con `services.eur()` o `format_price`.
- Date: `date` per scadenze, `DateTime(timezone=True)` per timestamp.
- Nuove dipendenze: aggiungerle sia a `requirements.txt` (Render/CI) sia a `pyproject.toml`.
- Email: mai inviare in test (`tests/_no_real_email.py`); SMTP solo da settings.
- Log e messaggi utente in italiano.
