"""Gestionale ASD AI-native (``/gestionale``).

Moduli: ``models`` (tabelle gest_*), ``services`` (logica pura), ``ai`` (Claude API),
``mailer`` (SMTP), ``routes`` (FastAPI router + template in ``templates/gestionale/``).
"""
from .routes import NotAuthenticated, not_authenticated_handler, router
from .services import ensure_gestionale_schema, seed_standard_deadlines

__all__ = [
    "NotAuthenticated",
    "not_authenticated_handler",
    "router",
    "ensure_gestionale_schema",
    "seed_standard_deadlines",
]
