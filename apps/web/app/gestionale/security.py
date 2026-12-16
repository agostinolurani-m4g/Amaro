"""Password, ruoli/permessi, CSRF e limite tentativi di login."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

PBKDF2_ITERATIONS = 390_000  # i test lo abbassano

ROLES: dict[str, str] = {
    "admin": "Amministratore",
    "segreteria": "Segreteria",
    "tesoreria": "Tesoreria",
    "tecnico": "Tecnico / istruttore",
    "lettura": "Sola lettura (revisore, consigliere)",
    "volontario": "Volontario (solo postazioni del giorno evento)",
}

ROLE_HELP: dict[str, str] = {
    "admin": "Tutto, compresi utenti e impostazioni della società.",
    "segreteria": "Soci, tesseramenti, eventi, comunicazioni e contenuti del sito.",
    "tesoreria": "Contabilità completa; soci ed eventi in lettura.",
    "tecnico": "Eventi, uscite e contenuti; soci in lettura senza documenti.",
    "lettura": "Vede tutto (contabilità compresa) ma non modifica nulla.",
    "volontario": "Solo le postazioni del giorno evento: scansiona pass e ordini, consegna, cassa.",
}

# Il volontario vede solo le postazioni del giorno evento: niente soci, niente cruscotto.
_ALL = frozenset(ROLES) - {"volontario"}

# permesso -> ruoli che lo hanno. Il superadmin della piattaforma li ha tutti.
PERMISSIONS: dict[str, frozenset[str]] = {
    "dashboard.view": _ALL,
    "soci.view": _ALL,
    "soci.edit": frozenset({"admin", "segreteria"}),
    # documenti d'identità, certificati, codice fiscale, download file
    "soci.sensitive": frozenset({"admin", "segreteria"}),
    "soci.delete": frozenset({"admin"}),
    "eventi.view": _ALL,
    "eventi.edit": frozenset({"admin", "segreteria", "tecnico"}),
    "contabilita.view": frozenset({"admin", "tesoreria", "lettura"}),
    "contabilita.edit": frozenset({"admin", "tesoreria"}),
    "comunicazioni.view": frozenset({"admin", "segreteria", "lettura"}),
    "comunicazioni.send": frozenset({"admin", "segreteria"}),
    "contenuti.edit": frozenset({"admin", "segreteria", "tecnico"}),
    "impostazioni.edit": frozenset({"admin"}),
    "utenti.manage": frozenset({"admin"}),
    "registro.view": frozenset({"admin"}),
    # Giornata evento: opzioni d'iscrizione, postazioni, prodotti (configurazione)
    "giornata.config": frozenset({"admin", "segreteria", "tecnico"}),
    # Giornata evento: scanner, consegne, cassa cibo (anche i volontari)
    "giornata.operate": frozenset({"admin", "segreteria", "tecnico", "tesoreria", "volontario"}),
}


def role_can(role: str | None, permission: str, is_superadmin: bool = False) -> bool:
    if is_superadmin:
        return True
    allowed = PERMISSIONS.get(permission)
    if allowed is None:
        raise KeyError(f"Permesso sconosciuto: {permission}")
    return bool(role) and role in allowed


# ---------------------------------------------------------------------------
# Password
# ---------------------------------------------------------------------------


def hash_password(raw: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt.encode(), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(raw: str, stored: str | None) -> bool:
    if not stored or not raw:
        return False
    try:
        algo, iterations, salt, expected = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", raw.encode("utf-8"), salt.encode(), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), expected)


def verify_member_password(raw: str, stored: str | None) -> tuple[bool, bool]:
    """Password dell'area tesserati: (corretta, da_rifare).

    I soci iscritti prima avevano un SHA-256 semplice: resta valido, ma al primo login
    riuscito va sostituito con `hash_password` (da_rifare=True).
    """
    if not stored or not raw:
        return False, False
    if stored.startswith("pbkdf2_sha256$"):
        return verify_password(raw, stored), False
    legacy = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    ok = hmac.compare_digest(legacy, stored)
    return ok, ok


def password_problem(raw: str) -> str | None:
    """Messaggio d'errore se la password è troppo debole, altrimenti None."""
    if len(raw or "") < 10:
        return "La password deve avere almeno 10 caratteri."
    if raw.lower() == raw or raw.upper() == raw:
        return "Usa lettere maiuscole e minuscole."
    if not any(ch.isdigit() for ch in raw):
        return "Aggiungi almeno un numero."
    return None


def generate_temp_password() -> str:
    """Password temporanea leggibile (da cambiare al primo accesso)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    core = "".join(secrets.choice(alphabet) for _ in range(10))
    return f"{core[:5]}-{core[5:]}7a"


def password_fingerprint(stored: str | None) -> str:
    """Pezzo dell'hash salvato in sessione: cambiare password chiude le altre sessioni."""
    return (stored or "")[-12:]


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------

CSRF_SESSION_KEY = "g_csrf"
CSRF_FIELD = "_csrf"


def csrf_token(session: dict) -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(24)
        session[CSRF_SESSION_KEY] = token
    return token


def csrf_valid(session: dict, submitted: object) -> bool:
    expected = session.get(CSRF_SESSION_KEY)
    return bool(expected) and isinstance(submitted, str) and hmac.compare_digest(expected, submitted)


# ---------------------------------------------------------------------------
# Limite tentativi di login (in memoria, per IP + login)
# ---------------------------------------------------------------------------

_FAILED: dict[str, list[float]] = {}
MAX_FAILURES = 8
FAILURE_WINDOW = 15 * 60


def _key(ip: str, login: str) -> str:
    return f"{ip}|{(login or '').lower()}"


def login_blocked(ip: str, login: str) -> bool:
    now = time.time()
    attempts = [t for t in _FAILED.get(_key(ip, login), []) if now - t < FAILURE_WINDOW]
    _FAILED[_key(ip, login)] = attempts
    return len(attempts) >= MAX_FAILURES


def record_failure(ip: str, login: str) -> None:
    _FAILED.setdefault(_key(ip, login), []).append(time.time())


def clear_failures(ip: str, login: str) -> None:
    _FAILED.pop(_key(ip, login), None)
