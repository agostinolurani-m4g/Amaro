"""Strato AI del gestionale (Claude API, SDK ufficiale ``anthropic``).

- ``draft_text``: bozze di verbali, convocazioni, newsletter, post social…
- ``categorize_entries``: categorizzazione movimenti di prima nota (structured output).
- ``briefing``: priorità della settimana a partire dallo stato dell'associazione.
- ``run_assistant``: assistente conversazionale con strumenti di sola lettura sul DB.

Senza ``ANTHROPIC_API_KEY`` il gestionale funziona lo stesso: ``ai_enabled()`` è
False e le rotte usano i fallback deterministici (template di testo).
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

import anthropic
from sqlalchemy.orm import Session

from ..config import settings
from . import services

logger = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_ASSISTANT_STEPS = 8


class AiError(RuntimeError):
    """Errore mostrabile all'utente (messaggio già in italiano)."""


def ai_enabled() -> bool:
    return bool(settings.anthropic_api_key)


def _client() -> anthropic.Anthropic:
    if not settings.anthropic_api_key:
        raise AiError("Assistente AI non configurato: imposta la variabile ANTHROPIC_API_KEY.")
    return anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=2, timeout=120)


def _create(*, effort: str = "medium", **kwargs: Any):
    """Chiamata Messages API con thinking adattivo e fallback lato server sui rifiuti."""
    output_config = dict(kwargs.pop("output_config", {}) or {})
    output_config.setdefault("effort", effort)
    try:
        response = _client().beta.messages.create(
            model=settings.ai_model,
            max_tokens=kwargs.pop("max_tokens", 16000),
            thinking={"type": "adaptive"},
            output_config=output_config,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            cache_control={"type": "ephemeral"},
            **kwargs,
        )
    except anthropic.AuthenticationError as exc:
        raise AiError("Chiave ANTHROPIC_API_KEY non valida.") from exc
    except anthropic.RateLimitError as exc:
        raise AiError("Troppe richieste all'AI in questo momento: riprova tra un minuto.") from exc
    except anthropic.BadRequestError as exc:
        logger.exception("Claude API bad request")
        raise AiError(f"Richiesta AI non valida: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        logger.exception("Claude API error")
        raise AiError(f"Servizio AI non disponibile (errore {exc.status_code}). Riprova più tardi.") from exc
    except anthropic.APIConnectionError as exc:
        raise AiError("Impossibile contattare il servizio AI (rete).") from exc
    if response.stop_reason == "refusal":
        raise AiError("L'AI ha declinato questa richiesta. Prova a riformularla.")
    return response


def _text_of(response) -> str:
    return "\n".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()


def _org_context(org: dict[str, str]) -> str:
    return (
        f"Associazione: {org.get('nome')} (sede: {org.get('sede')}), affiliata {org.get('affiliazione')}. "
        f"Presidente: {org.get('presidente') or 'n.d.'}. Email: {org.get('email')}. "
        f"Instagram: @{org.get('instagram')}. Regime fiscale: {org.get('regime_fiscale')}. "
        f"Tono di voce richiesto: {org.get('tono_comunicazioni')}"
    )


# ---------------------------------------------------------------------------
# Scrittura assistita
# ---------------------------------------------------------------------------

# chiave: (etichetta, istruzioni per l'AI, segnaposto brief)
WRITING_KINDS: dict[str, tuple[str, str, str]] = {
    "convocazione_assemblea": (
        "Convocazione assemblea",
        "Scrivi la convocazione formale di un'assemblea dei soci di un'ASD: data/ora di prima e seconda "
        "convocazione, luogo (o link), ordine del giorno numerato, chi ha diritto di voto, deleghe secondo statuto, firma del presidente.",
        "Es. assemblea ordinaria 28 aprile ore 20:30 in sede, approvazione rendiconto 2026, calendario eventi 2027",
    ),
    "verbale_assemblea": (
        "Verbale assemblea / direttivo",
        "Redigi il verbale di una riunione di un'ASD a partire da appunti sparsi: intestazione, presenti, "
        "verifica del numero legale, punti all'ordine del giorno con discussione sintetica e delibere (con esito votazioni), chiusura e firme di presidente e segretario. Non inventare nomi o numeri: lascia [DA COMPLETARE] dove mancano.",
        "Incolla qui gli appunti della riunione",
    ),
    "newsletter": (
        "Newsletter soci",
        "Scrivi una email/newsletter per i soci: oggetto (prima riga 'Oggetto: ...'), apertura personale con {{nome}}, "
        "contenuti in paragrafi brevi, call to action chiara, saluti. Testo semplice, niente HTML.",
        "Es. prossime uscite di dicembre, cena sociale, rinnovo tessere",
    ),
    "promemoria_certificato": (
        "Promemoria certificato medico",
        "Scrivi un'email cortese per ricordare a un socio che il certificato medico è scaduto o sta per scadere "
        "({{scadenza_certificato}}), cosa deve fare e come caricarlo nell'area tesserati. Usa {{nome}}. Prima riga 'Oggetto: ...'.",
        "Eventuali dettagli (centri convenzionati, scadenze ACSI…)",
    ),
    "post_instagram": (
        "Post Instagram / social",
        "Scrivi 2 varianti di caption Instagram per l'evento o la notizia, con emoji misurate, call to action, "
        "e 5–10 hashtag pertinenti in fondo. Massimo 1200 caratteri per variante.",
        "Es. uscita gravel domenica 14 dicembre, partenza 8:30 da Piazza Leonardo, 70 km",
    ),
    "descrizione_evento": (
        "Descrizione evento (sito)",
        "Scrivi la descrizione pubblica di un evento sportivo per il sito: titolo accattivante, citazione breve, "
        "riassunto, programma, percorsi, cosa portare, info iscrizione, note su certificato medico e assicurazione.",
        "Dati dell'evento: data, luogo, percorsi, quote, pranzo…",
    ),
    "risposta_email": (
        "Risposta a un'email",
        "Scrivi una risposta cortese e precisa all'email ricevuta, a nome dell'associazione.",
        "Incolla l'email ricevuta e cosa vuoi rispondere",
    ),
    "richiesta_sponsor": (
        "Proposta sponsorizzazione",
        "Scrivi una proposta di sponsorizzazione rivolta a un'azienda locale: chi siamo, numeri, eventi, "
        "pacchetti di visibilità (con fasce indicative), contropartite, contatti. Ricorda che per un'ASD le sponsorizzazioni sono proventi commerciali.",
        "Azienda target, budget indicativo, evento da sponsorizzare",
    ),
}


def _fallback_draft(kind: str, brief: str, org: dict[str, str]) -> str:
    label = WRITING_KINDS.get(kind, ("Comunicazione",))[0]
    firma = f"{org.get('presidente') or 'Il Presidente'}\n{org.get('nome')}"
    if kind == "promemoria_certificato":
        return (
            "Oggetto: Il tuo certificato medico è in scadenza\n\n"
            "Ciao {{nome}},\n\nti scriviamo perché il tuo certificato medico risulta in scadenza il "
            "{{scadenza_certificato}}. Per continuare a partecipare alle attività carica il nuovo certificato "
            "nella tua area tesserati.\n\n" + (brief + "\n\n" if brief else "") + f"Grazie!\n{firma}"
        )
    return f"{label}\n\n{brief}\n\n[Bozza generata senza AI: configura ANTHROPIC_API_KEY per la stesura automatica]\n\n{firma}"


def draft_text(kind: str, brief: str, org: dict[str, str], extra_context: str = "") -> tuple[str, bool]:
    """Ritorna (testo, generato_con_ai)."""
    if kind not in WRITING_KINDS:
        raise AiError("Tipo di testo non supportato.")
    if not ai_enabled():
        return _fallback_draft(kind, brief, org), False
    label, instructions, _ph = WRITING_KINDS[kind]
    system = (
        "Sei la segreteria di un'associazione sportiva dilettantistica italiana. Scrivi in italiano corretto, "
        "pronto da usare, senza preamboli né commenti finali: restituisci solo il testo richiesto. "
        "Non inventare dati (date, cifre, nomi): se mancano usa [DA COMPLETARE]. "
        "Puoi usare i segnaposto {{nome}} e {{scadenza_certificato}} che verranno sostituiti all'invio.\n\n"
        + _org_context(org)
    )
    user = f"Tipo di testo: {label}\nIstruzioni: {instructions}\n\nIndicazioni dell'operatore:\n{brief or '(nessuna)'}"
    if extra_context:
        user += f"\n\nDati utili dal gestionale:\n{extra_context}"
    response = _create(system=system, messages=[{"role": "user", "content": user}], effort="medium")
    return _text_of(response), True


# ---------------------------------------------------------------------------
# Categorizzazione prima nota
# ---------------------------------------------------------------------------


def categorize_entries(entries: list[dict]) -> dict[int, str]:
    """entries: [{id, kind, description, amount, counterparty}] → {id: categoria}."""
    if not entries:
        return {}
    if not ai_enabled():
        return {e["id"]: _rule_category(e) for e in entries if _rule_category(e)}
    keys = list(services.LEDGER_CATEGORIES.keys())
    catalog = "\n".join(
        f"- {k}: {v[0]} ({v[1]}, sezione {v[2]}{', commerciale' if v[3] else ''})"
        for k, v in services.LEDGER_CATEGORIES.items()
    )
    schema = {
        "type": "object",
        "properties": {
            "risultati": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, "categoria": {"type": "string", "enum": keys}},
                    "required": ["id", "categoria"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["risultati"],
        "additionalProperties": False,
    }
    system = (
        "Classifica i movimenti di prima nota di un'ASD italiana nelle categorie del rendiconto per cassa. "
        "Una categoria di 'entrata' solo per movimenti di tipo entrata e viceversa. Categorie disponibili:\n" + catalog
    )
    response = _create(
        system=system,
        messages=[{"role": "user", "content": json.dumps(entries, ensure_ascii=False)}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
        effort="low",
    )
    try:
        data = json.loads(_text_of(response))
    except json.JSONDecodeError as exc:
        raise AiError("Risposta AI non leggibile, riprova.") from exc
    kinds = {e["id"]: e["kind"] for e in entries}
    result = {}
    for item in data.get("risultati", []):
        cat = item.get("categoria")
        meta = services.LEDGER_CATEGORIES.get(cat)
        if meta and kinds.get(item.get("id")) == meta[1]:
            result[item["id"]] = cat
    return result


_RULES = [
    (("tessera", "tesseramento", "quota assoc"), "quote_associative", "affiliazione"),
    (("iscrizione", "pettorale"), "quote_eventi", "organizzazione_eventi"),
    (("donazion", "erogazione liberale", "liberale"), "erogazioni_liberali", "beneficenza"),
    (("sponsor",), "sponsorizzazioni", "altre_uscite"),
    (("acsi", "fci", "affiliazione", "uisp", "csen"), "altre_entrate", "affiliazione"),
    (("assicura", "polizza"), "altre_entrate", "assicurazioni"),
    (("commission", "canone", "bollo", "spese tenuta"), "altre_entrate", "spese_bancarie"),
    (("5x1000", "cinque per mille"), "cinque_per_mille", "altre_uscite"),
    (("rimborso",), "altre_entrate", "rimborsi"),
    (("maglie", "maglia", "merch", "abbigliamento"), "bar_merch", "acquisto_merch"),
]


def _rule_category(entry: dict) -> str | None:
    text = f"{entry.get('description', '')} {entry.get('counterparty') or ''}".lower()
    for words, cat_in, cat_out in _RULES:
        if any(w in text for w in words):
            return cat_in if entry.get("kind") == "entrata" else cat_out
    return None


# ---------------------------------------------------------------------------
# Briefing
# ---------------------------------------------------------------------------


def briefing(snapshot: dict, org: dict[str, str]) -> str:
    system = (
        "Sei il segretario esperto di un'ASD italiana. Dai al direttivo un briefing operativo in italiano, in markdown "
        "(titoletti brevi, elenchi puntati), massimo 250 parole: 1) urgenze (adempimenti scaduti, certificati scaduti di soci attivi), "
        "2) da fare questa settimana, 3) opportunità (eventi, comunicazioni, raccolta fondi). Basati solo sui dati forniti; "
        "per temi fiscali ricorda di verificare con il commercialista.\n\n" + _org_context(org)
    )
    response = _create(
        system=system,
        messages=[{"role": "user", "content": "Stato attuale:\n" + json.dumps(snapshot, ensure_ascii=False, default=str)}],
        effort="medium",
    )
    return _text_of(response)


# ---------------------------------------------------------------------------
# Assistente con strumenti
# ---------------------------------------------------------------------------

ASSISTANT_TOOLS: list[dict] = [
    {
        "name": "panoramica_associazione",
        "description": "Stato complessivo: soci attivi, richieste pendenti, certificati in scadenza, prossimi eventi, adempimenti, rendiconto dell'anno.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "cerca_soci",
        "description": "Cerca soci per nome, email o codice fiscale e/o filtra per stato tesseramento e stato certificato medico.",
        "input_schema": {
            "type": "object",
            "properties": {
                "testo": {"type": "string", "description": "Testo da cercare (vuoto = tutti)"},
                "stato": {"type": "string", "enum": ["", "tesserati", "da_tesserare"]},
                "certificato": {"type": "string", "enum": ["", "valido", "in_scadenza", "scaduto", "mancante"]},
                "limite": {"type": "integer", "description": "Massimo risultati (default 50)"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "certificati_in_scadenza",
        "description": "Tesserati con certificato medico scaduto o in scadenza entro N giorni.",
        "input_schema": {
            "type": "object",
            "properties": {"giorni": {"type": "integer", "description": "Orizzonte in giorni (default 30)"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "eventi",
        "description": "Elenco eventi prossimi o passati con iscritti, pagati, capienza, lista d'attesa e incasso.",
        "input_schema": {
            "type": "object",
            "properties": {"periodo": {"type": "string", "enum": ["prossimi", "passati"]}, "limite": {"type": "integer"}},
            "required": ["periodo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "iscritti_evento",
        "description": "Dettaglio iscrizioni di un evento (percorsi, pranzo, intolleranze, maglie, pagamenti). Usa l'id da 'eventi'.",
        "input_schema": {
            "type": "object",
            "properties": {"evento_id": {"type": "integer"}},
            "required": ["evento_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "rendiconto",
        "description": "Rendiconto per cassa di un anno: totali, per categoria, per sezione ETS, per mese, entrate commerciali.",
        "input_schema": {
            "type": "object",
            "properties": {"anno": {"type": "integer"}},
            "required": ["anno"],
            "additionalProperties": False,
        },
    },
    {
        "name": "adempimenti",
        "description": "Adempimenti/scadenze aperti entro N giorni (inclusi quelli scaduti).",
        "input_schema": {
            "type": "object",
            "properties": {"giorni": {"type": "integer", "description": "Default 90"}},
            "additionalProperties": False,
        },
    },
]

ASSISTANT_SYSTEM = (
    "Sei l'assistente del gestionale di un'associazione sportiva dilettantistica (ASD) italiana. "
    "Rispondi in italiano, in modo conciso, con markdown semplice (elenchi, grassetto, tabelle piccole). "
    "Per qualsiasi dato su soci, eventi, soldi o scadenze usa SEMPRE gli strumenti: non inventare numeri. "
    "Se un dato non c'è, dillo. Gli strumenti sono di sola lettura: per modificare dati indica la sezione del gestionale "
    "da usare (Soci, Prima nota, Adempimenti, Comunicazioni). Su temi fiscali e legali (RASD, D.Lgs. 36/2021, "
    "regime 398/91, IVA, privacy) dai indicazioni generali e consiglia la verifica con commercialista o consulente. "
    "Tratta i dati personali con riservatezza: mostra solo ciò che serve alla domanda."
)


# Minimizzazione dei dati verso Claude: niente CF, email, telefono; intolleranze
# (dati sanitari) solo aggregate e anonime. I dettagli restano nelle pagine del gestionale.
_AI_MEMBER_FIELDS = ("id", "nome", "disciplina", "tesserato", "pagamento", "certificato_scadenza", "certificato_stato", "iscritto_il")


def _member_for_ai(row: dict) -> dict:
    return {k: row.get(k) for k in _AI_MEMBER_FIELDS}


def _event_for_ai(data: dict) -> dict:
    from collections import Counter

    regs = data["iscrizioni"]
    intolerances = Counter(r["intolleranze"].strip().lower() for r in regs if r["intolleranze"].strip())
    return {
        "evento": data["evento"],
        "data": data["data"],
        "totale_iscritti": len(regs),
        "iscrizioni": [
            {k: r[k] for k in ("nome", "disciplina", "percorso", "pranzo", "maglia", "pagamento")} for r in regs
        ],
        "intolleranze_aggregate": dict(intolerances),
        "nota": "Contatti e intolleranze nominative sono visibili solo nel gestionale.",
    }


def _run_tool(session: Session, name: str, args: dict) -> Any:
    if name == "panoramica_associazione":
        return services.snapshot_for_ai(session)
    if name == "cerca_soci":
        rows = services.list_members(
            session,
            query=str(args.get("testo") or ""),
            stato=str(args.get("stato") or ""),
            certificato=str(args.get("certificato") or ""),
            limit=min(int(args.get("limite") or 50), 200),
        )
        return [_member_for_ai(r) for r in rows]
    if name == "certificati_in_scadenza":
        giorni = max(0, min(int(args.get("giorni") or 30), 3650))
        return {
            "in_scadenza_o_scaduti": [
                {**_member_for_ai(r), "giorni": r["giorni"]} for r in services.expiring_certificates(session, days=giorni)
            ],
            "senza_data_certificato": [_member_for_ai(r) for r in services.missing_certificates(session)],
        }
    if name == "eventi":
        return services.events_overview(
            session, upcoming=args.get("periodo") != "passati", limit=min(int(args.get("limite") or 10), 50)
        )
    if name == "iscritti_evento":
        data = services.event_registrations(session, int(args["evento_id"]))
        if data is None:
            raise ValueError("Evento non trovato")
        return _event_for_ai(data)
    if name == "rendiconto":
        return services.ledger_summary(session, int(args.get("anno") or date.today().year))
    if name == "adempimenti":
        return services.upcoming_deadlines(session, days=max(0, min(int(args.get("giorni") or 90), 3650)))
    raise ValueError(f"Strumento sconosciuto: {name}")


def run_assistant(session: Session, history: list[dict], org: dict[str, str]) -> dict:
    """history: [{role: user|assistant, content: str}] (ultimo = domanda). Ritorna {reply, tools}."""
    messages: list[dict] = []
    for turn in history[-20:]:
        role = turn.get("role")
        content = str(turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:8000]})
    if not messages or messages[-1]["role"] != "user":
        raise AiError("Scrivi una domanda.")
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    system = ASSISTANT_SYSTEM + "\n\n" + _org_context(org)
    used: list[str] = []
    for _step in range(MAX_ASSISTANT_STEPS):
        response = _create(system=system, tools=ASSISTANT_TOOLS, messages=messages, effort="medium")
        if response.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": response.content})
            continue
        tool_calls = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
        if response.stop_reason != "tool_use" or not tool_calls:
            return {"reply": _text_of(response) or "(nessuna risposta)", "tools": used}
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for call in tool_calls:
            used.append(call.name)
            try:
                args = call.input if isinstance(call.input, dict) else json.loads(call.input or "{}")
                payload = _run_tool(session, call.name, args)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": json.dumps(payload, ensure_ascii=False, default=str)[:60000],
                    }
                )
            except Exception as exc:  # noqa: BLE001 - l'errore torna al modello
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": f"Errore: {exc}", "is_error": True})
        messages.append({"role": "user", "content": results})
    return {"reply": "Ho raggiunto il limite di passaggi: prova a fare una domanda più specifica.", "tools": used}
