from __future__ import annotations

import io
import logging
import mimetypes
import os
import re
import smtplib
import tempfile
import zipfile
from copy import deepcopy
from datetime import date, datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from sqlalchemy import or_
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal
from .models import (
    DOCUMENT_CATEGORY_HEALTH,
    DOCUMENT_CATEGORY_IDENTITY,
    DOCUMENT_CATEGORY_MEDICAL,
    Member,
    MemberDocument,
    MEMBERSHIP_STATUS_COMPLETED,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
UPLOADS_DIR = (BASE_DIR / settings.uploads_path).resolve()
STATIC_FILES_DIR = BASE_DIR / "static" / "files"

ACSI_TEMPLATE_FILENAME = "Modello_tesseramento_ACSI_NUOVO.xlsx"
ACSI_TEMPLATE_PATH = STATIC_FILES_DIR / ACSI_TEMPLATE_FILENAME
ACSI_SHEET_PATH = "xl/worksheets/sheet1.xml"
ACSI_DATA_START_ROW = 13
ACSI_COLUMNS = list("ABCDEFGHIJKLMNOPQ")
ACSI_QUALIFICA_DEFAULT = "Socio - 2116"
ACSI_ASSICURAZIONE_DEFAULT = "Base Sport - 102"
ACSI_CONSENSO_DEFAULT = "SI"
ACSI_DISCIPLINE_BY_SPORT: dict[str, dict[str, list[str]]] = {
    "Solo ciclismo": {
        "coni": ["Ciclismo su strada - AX005"],
        "acsi": ["CICLISMO - 184"],
    },
    "Solo atletica": {
        "coni": ["Atletica Leggera - AF001"],
        "acsi": ["ATLETICA - 136"],
    },
    "Ciclismo + Atletica": {
        "coni": ["Ciclismo su strada - AX005", "Atletica Leggera - AF001"],
        "acsi": ["CICLISMO - 184", "ATLETICA - 136"],
    },
}
ACSI_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
ACSI_CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")

REQUIRED_DOCUMENT_CATEGORIES = {
    DOCUMENT_CATEGORY_IDENTITY,
    DOCUMENT_CATEGORY_HEALTH,
    DOCUMENT_CATEGORY_MEDICAL,
}


def medical_document_needs_manual_review(document: MemberDocument) -> bool:
    if document.document_category != DOCUMENT_CATEGORY_MEDICAL:
        return False
    if document.ocr_status in (None, "pending"):
        return False
    if document.ocr_status == "failed":
        return True
    return document.ocr_status == "done" and document.ocr_valid is None


def _member_medical_needs_manual_review(member: Member) -> MemberDocument | None:
    for document in member.documents:
        if medical_document_needs_manual_review(document):
            return document
    return None


def member_org_uses_acsi(session: Session, member: Member) -> bool:
    """Invii ad ACSI e avvisi di revisione vanno alle caselle di Amaro: solo per le
    società con la funzione "acsi" attiva (gestionale multi-società)."""
    from .database import DEFAULT_ORG_ID
    from .gestionale.models import Organization

    org_id = getattr(member, "organization_id", None) or DEFAULT_ORG_ID
    try:
        org = session.get(Organization, org_id)
    except Exception:  # tabella società assente (DB vecchio, primo avvio)
        return org_id == DEFAULT_ORG_ID
    if org is None:
        return org_id == DEFAULT_ORG_ID
    return org.feature("acsi")


def maybe_notify_medical_manual_review(member_id: int, document_id: int) -> None:
    session = SessionLocal()
    try:
        member = session.get(Member, member_id)
        document = session.get(MemberDocument, document_id)
        if not member or not document or document.member_id != member.id:
            return
        if not member_org_uses_acsi(session, member):
            return
        if not medical_document_needs_manual_review(document):
            return
        if member.medical_manual_review_notified_at and document.uploaded_at:
            if document.uploaded_at <= member.medical_manual_review_notified_at:
                return
        review_email = settings.medical_manual_review_email
        if not review_email:
            logger.warning(
                "MEDICAL_MANUAL_REVIEW_EMAIL non configurata: reminder saltato "
                "per socio %s.",
                member_id,
            )
            return
        sent = send_medical_manual_review_email(member, document, review_email)
        if not sent:
            return
        member.medical_manual_review_notified_at = datetime.now(timezone.utc)
        session.commit()
        logger.info(
            "Reminder certificato medico inviato per socio %s a %s.",
            member_id,
            review_email,
        )
    except Exception:
        logger.exception(
            "Invio reminder certificato medico fallito per socio %s", member_id
        )
    finally:
        session.close()


def send_medical_manual_review_email(
    member: Member,
    document: MemberDocument,
    to_email: str,
) -> bool:
    if not settings.smtp_host or not settings.smtp_from:
        return False

    ocr_label = "Non verificabile"
    if document.ocr_status == "failed":
        ocr_label = "Verifica OCR non riuscita"

    body = (
        "Il certificato medico di un socio non e' stato riconosciuto "
        "completamente dall'OCR.\n"
        "La pratica puo' proseguire in automatico, ma serve una verifica manuale.\n\n"
        f"Socio: {member.first_name} {member.last_name}\n"
        f"Email: {member.email}\n"
        f"Telefono: {member.phone or '-'}\n"
        f"Codice fiscale: {member.codice_fiscale or '-'}\n"
        f"Disciplina: {member.sport_type or '-'}\n"
        f"Scadenza indicata nel modulo: "
        f"{member.medical_certificate_expiry.isoformat() if member.medical_certificate_expiry else '-'}\n"
        f"Documento: {document.original_name}\n"
        f"Esito OCR: {ocr_label}\n"
    )
    if document.ocr_notes:
        body += f"\nNote OCR:\n{document.ocr_notes}\n"
    attachment = _document_attachment(document)
    download_url = f"{_site_base_url()}/dl/member-document/{document.id}"
    body += (
        f"\nID socio: {member.id}\n\n"
        "COSA FARE\n"
        "1. Apri il certificato "
        + ("in allegato" if attachment else "dal link qui sotto")
        + f" (scaricabile anche da {download_url}, serve il login admin).\n"
        "2. Controlla: nome e cognome del socio, che sia AGONISTICO per la disciplina "
        "indicata, timbro/firma del medico e data di scadenza.\n"
        "3. Se e' valido: se in Admin > Tools il socio compare tra quelli pronti, "
        "premi 'Invia ad ACSI'; se ci e' gia' partito in automatico non devi fare altro.\n"
        "4. Se NON e' valido: rispondi a questa email (arriva al socio) e chiedi un "
        "certificato corretto, poi caricalo da Admin > Tools > Carica documenti.\n\n"
        "Tutti i documenti del socio: Admin > Member documents, cerca il cognome "
        "e clicca sul nome del file per scaricarlo.\n\n"
        f"— {settings.app_name}\n"
    )

    message = EmailMessage()
    message["Subject"] = (
        f"{settings.app_name} - Certificato medico da verificare "
        f"({member.last_name} {member.first_name})"
    )
    message["From"] = settings.smtp_from
    message["To"] = to_email
    if member.email:
        message["Reply-To"] = member.email
    message.set_content(body)
    if attachment:
        data, maintype, subtype, filename = attachment
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)

    server = None
    try:
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
        else:
            server = smtplib.SMTP(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
            if settings.smtp_use_tls:
                server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)
        return True
    except Exception:
        logger.exception(
            "Invio reminder certificato medico fallito per socio %s verso %s",
            member.id,
            to_email,
        )
        return False
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def members_pending_acsi(session: Session) -> list[Member]:
    return (
        session.query(Member)
        .filter(Member.payment_status == "paid")
        .filter(
            or_(
                Member.membership_status.is_(None),
                Member.membership_status != MEMBERSHIP_STATUS_COMPLETED,
            )
        )
        .order_by(Member.last_name.asc(), Member.first_name.asc(), Member.id.asc())
        .all()
    )


def member_acsi_ready(member: Member) -> tuple[bool, str]:
    if member.payment_status != "paid":
        return False, "Pagamento non completato."
    if member.acsi_submitted_at is not None:
        return False, "Pratica gia inviata ad ACSI."
    if member.membership_status == MEMBERSHIP_STATUS_COMPLETED:
        return False, "Socio gia tesserato."

    docs_by_category: dict[str, list] = {}
    for document in member.documents:
        category = document.document_category or ""
        docs_by_category.setdefault(category, []).append(document)

    for category in REQUIRED_DOCUMENT_CATEGORIES:
        if not docs_by_category.get(category):
            return False, f"Manca documento: {category}."

    for document in member.documents:
        if document.document_category not in REQUIRED_DOCUMENT_CATEGORIES:
            continue
        if document.document_category == DOCUMENT_CATEGORY_MEDICAL:
            if document.ocr_valid is False:
                return False, f"Certificato medico non valido: {document.original_name}."
            if document.ocr_status in (None, "pending"):
                return False, f"Verifica OCR in corso: {document.original_name}."
            continue
        if document.ocr_status != "done":
            return False, f"Verifica OCR in corso: {document.original_name}."
        if document.ocr_valid is not True:
            label = "non valido" if document.ocr_valid is False else "non verificabile"
            return False, f"Documento {label}: {document.original_name}."

    return True, "Pronto per invio ACSI."


def member_acsi_ready_forced(member: Member) -> tuple[bool, str]:
    if member.payment_status != "paid":
        return False, "Pagamento non completato."
    if member.acsi_submitted_at is not None:
        return False, "Pratica gia inviata ad ACSI."
    if member.membership_status == MEMBERSHIP_STATUS_COMPLETED:
        return False, "Socio gia tesserato."

    docs_by_category: dict[str, list[MemberDocument]] = {}
    for document in member.documents:
        category = document.document_category or ""
        if category in REQUIRED_DOCUMENT_CATEGORIES:
            docs_by_category.setdefault(category, []).append(document)

    for category in REQUIRED_DOCUMENT_CATEGORIES:
        category_docs = docs_by_category.get(category)
        if not category_docs:
            return False, f"Manca documento: {category}."
        if not any((UPLOADS_DIR / doc.stored_filename).exists() for doc in category_docs):
            return False, f"File mancante per: {category}."

    return True, "Pronto per invio ACSI (verifica manuale)."


def submit_member_to_acsi(member_id: int, *, force: bool = False) -> tuple[bool, str]:
    session = SessionLocal()
    zip_path: str | None = None
    try:
        member = session.get(Member, member_id)
        if not member:
            return False, "Socio non trovato."
        if not member_org_uses_acsi(session, member):
            return False, "Tesseramento ACSI non attivo per questa società."
        ready, reason = (
            member_acsi_ready_forced(member)
            if force
            else member_acsi_ready(member)
        )
        if not ready:
            return False, reason
        if not force:
            review_doc = _member_medical_needs_manual_review(member)
            if review_doc:
                maybe_notify_medical_manual_review(member.id, review_doc.id)
        if not settings.acsi_notify_email:
            return False, "ACSI_NOTIFY_EMAIL non configurata."

        zip_path = build_acsi_export([member])
        sent = send_acsi_submission_email(member, zip_path, manual_review=force)
        if not sent:
            return False, "Invio email ACSI non riuscito."

        member.acsi_submitted_at = datetime.now(timezone.utc)
        session.commit()
        logger.info("Pacchetto ACSI inviato per socio %s (force=%s).", member_id, force)
        _notify_staff_acsi_sent(member)
        return True, (
            f"Pacchetto ACSI inviato per {member.first_name} {member.last_name}."
        )
    except Exception:
        logger.exception("Invio ACSI fallito per socio %s", member_id)
        return False, "Errore durante l'invio ad ACSI."
    finally:
        if zip_path:
            try:
                os.unlink(zip_path)
            except OSError:
                logger.warning("Impossibile rimuovere zip ACSI temporaneo: %s", zip_path)
        session.close()


def maybe_submit_member_to_acsi(member_id: int) -> None:
    success, reason = submit_member_to_acsi(member_id, force=False)
    if not success:
        logger.debug("ACSI non inviato per socio %s: %s", member_id, reason)


# Gmail rifiuta messaggi oltre 25 MB (base64 incluso): restiamo larghi.
MANUAL_REVIEW_ATTACHMENTS_MAX_BYTES = 17 * 1024 * 1024


def send_documents_manual_review_email(
    member: Member,
    documents: list[MemberDocument],
    new_document_ids: set[int] | None = None,
) -> bool:
    """Invia alla segreteria tutti i documenti del socio da verificare a mano."""
    to_email = settings.medical_manual_review_email or settings.membership_notify_email
    if not to_email or not settings.smtp_host or not settings.smtp_from:
        logger.warning(
            "Email verifica manuale non configurata per socio %s.", member.id
        )
        return False
    if not documents:
        logger.warning("Nessun documento da verificare per socio %s.", member.id)
        return False
    new_document_ids = new_document_ids or set()

    message = EmailMessage()
    message["Subject"] = (
        f"{settings.app_name} - Documenti da verificare "
        f"({member.last_name} {member.first_name})"
    )
    message["From"] = settings.smtp_from
    message["To"] = to_email
    if member.email:
        message["Reply-To"] = member.email

    attached_lines: list[str] = []
    skipped_lines: list[str] = []
    budget = MANUAL_REVIEW_ATTACHMENTS_MAX_BYTES
    attachments: list[tuple[bytes, str, str, str]] = []
    for document in documents:
        label = f"{document.document_category or 'Documento'}: {document.original_name}"
        if document.id in new_document_ids:
            label += " (nuovo)"
        ocr = _ocr_summary(document)
        if ocr:
            label += f" - OCR: {ocr}"
        path = UPLOADS_DIR / document.stored_filename
        if not path.exists():
            skipped_lines.append(f"- {label} [file non trovato sul server]")
            continue
        size = path.stat().st_size
        if size > budget:
            skipped_lines.append(f"- {label} [troppo grande per l'email: scaricalo dal pannello]")
            continue
        budget -= size
        mime_type, _encoding = mimetypes.guess_type(document.original_name)
        if mime_type and "/" in mime_type:
            maintype, subtype = mime_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        attachments.append(
            (path.read_bytes(), maintype, subtype, _safe_filename(document.original_name))
        )
        attached_lines.append(f"- {label}")

    expiry = member.medical_certificate_expiry
    body = (
        "Un socio non ha superato la verifica automatica (OCR) dei documenti e ha "
        "inviato comunque il modulo: serve un controllo manuale prima dell'invio ad ACSI.\n\n"
        f"Socio: {member.first_name} {member.last_name}\n"
        f"Email: {member.email}\n"
        f"Telefono: {member.phone or '-'}\n"
        f"Codice fiscale: {member.codice_fiscale or '-'}\n"
        f"Numero documento: {member.document_number or '-'}\n"
        f"Scadenza certificato medico: {expiry.strftime('%d/%m/%Y') if expiry else '-'}\n"
        f"Disciplina: {member.sport_type or '-'}\n"
        f"ID socio: {member.id}\n\n"
    )
    if attached_lines:
        body += "Documenti in allegato:\n" + "\n".join(attached_lines) + "\n"
    if skipped_lines:
        body += "\nNon allegati (vedi Admin > Documenti):\n" + "\n".join(skipped_lines) + "\n"
    body += (
        "\nDopo la verifica usa Admin > Tools > Invia ad ACSI per completare "
        "la pratica. Puoi rispondere a questa email per scrivere al socio.\n\n"
        f"— {settings.app_name}\n"
    )
    message.set_content(body)
    for data, maintype, subtype, filename in attachments:
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)

    server = None
    try:
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=60
            )
        else:
            server = smtplib.SMTP(
                settings.smtp_host, settings.smtp_port, timeout=60
            )
            if settings.smtp_use_tls:
                server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)
        logger.info(
            "Email verifica manuale inviata per socio %s a %s (%s allegati).",
            member.id,
            to_email,
            len(attachments),
        )
        return True
    except Exception:
        logger.exception(
            "Invio email verifica manuale fallito per socio %s verso %s",
            member.id,
            to_email,
        )
        return False
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def _site_base_url() -> str:
    """Dominio pubblico del sito, ricavato da NEXI_SUCCESS_URL (non c'è un SITE_URL)."""
    parts = urlsplit(settings.nexipay_success_url or "")
    if parts.scheme and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return "https://www.amarobici.it"


def _document_attachment(
    document: MemberDocument,
) -> tuple[bytes, str, str, str] | None:
    path = UPLOADS_DIR / document.stored_filename
    if not path.exists() or path.stat().st_size > MANUAL_REVIEW_ATTACHMENTS_MAX_BYTES:
        return None
    mime_type, _encoding = mimetypes.guess_type(document.original_name)
    if mime_type and "/" in mime_type:
        maintype, subtype = mime_type.split("/", 1)
    else:
        maintype, subtype = "application", "octet-stream"
    return path.read_bytes(), maintype, subtype, _safe_filename(document.original_name)


def _ocr_summary(document: MemberDocument) -> str:
    if document.ocr_status == "done":
        if document.ocr_valid is True:
            return "valido"
        if document.ocr_valid is False:
            return "non valido"
        return "non verificabile"
    if document.ocr_status == "failed":
        return "non verificabile"
    return ""


def send_member_documents_for_manual_review(
    member_id: int, new_document_ids: list[int] | None = None
) -> None:
    """Versione per BackgroundTasks: rilegge socio e documenti in una sessione propria."""
    session = SessionLocal()
    try:
        member = session.get(Member, member_id)
        if not member:
            return
        documents = sorted(
            member.documents, key=lambda doc: (doc.document_category or "", doc.id)
        )
        send_documents_manual_review_email(member, documents, set(new_document_ids or []))
    except Exception:
        logger.exception("Email verifica manuale fallita per socio %s", member_id)
    finally:
        session.close()


def _notify_staff_acsi_sent(member: Member) -> None:
    staff_email = settings.membership_notify_email
    if not staff_email or staff_email == settings.acsi_notify_email:
        return
    body = (
        "Invio automatico ACSI completato.\n\n"
        f"Socio: {member.first_name} {member.last_name}\n"
        f"Email: {member.email}\n"
        f"Disciplina: {member.sport_type or '-'}\n"
        f"ID socio: {member.id}\n"
    )
    message = EmailMessage()
    message["Subject"] = f"{settings.app_name} - Inviato ad ACSI {member.last_name}"
    message["From"] = settings.smtp_from
    message["To"] = staff_email
    message.set_content(body)
    server = None
    try:
        if not settings.smtp_host or not settings.smtp_from:
            return
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
        else:
            server = smtplib.SMTP(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
            if settings.smtp_use_tls:
                server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)
    except Exception:
        logger.exception("Notifica staff post-invio ACSI fallita")
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def send_acsi_submission_email(
    member: Member, zip_path: str, *, manual_review: bool = False
) -> bool:
    if not settings.smtp_host or not settings.smtp_from or not settings.acsi_notify_email:
        return False

    zip_filename = (
        f"acsi_{_safe_filename(member.last_name)}_{_safe_filename(member.first_name)}"
        f"_{member.id}_{date.today():%Y%m%d}.zip"
    )
    body = (
        "Buongiorno,\n\n"
        "in allegato il pacchetto tesseramento per l'associazione Amaro Sport e Cultura.\n\n"
        f"Socio: {member.first_name} {member.last_name}\n"
        f"Codice fiscale: {member.codice_fiscale or '-'}\n"
        f"Email: {member.email}\n"
        f"Telefono: {member.phone or '-'}\n"
        f"Disciplina: {member.sport_type or '-'}\n"
        f"ID interno: {member.id}\n\n"
        "Il pacchetto include:\n"
        "- foglio Excel ACSI compilato\n"
        "- documenti del socio (CI, tessera sanitaria, certificato medico)\n\n"
        + (
            "Documenti verificati manualmente dalla segreteria e pagamento registrato.\n\n"
            if manual_review
            else "Documenti verificati automaticamente (OCR) e pagamento registrato.\n\n"
        )
        + f"— {settings.app_name}\n"
    )
    message = EmailMessage()
    message["Subject"] = (
        f"{settings.app_name} - Tesseramento ACSI "
        f"{member.last_name} {member.first_name}"
    )
    message["From"] = settings.smtp_from
    message["To"] = settings.acsi_notify_email
    message.set_content(body)
    message.add_attachment(
        Path(zip_path).read_bytes(),
        maintype="application",
        subtype="zip",
        filename=zip_filename,
    )

    server = None
    try:
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
        else:
            server = smtplib.SMTP(
                settings.smtp_host, settings.smtp_port, timeout=30
            )
            if settings.smtp_use_tls:
                server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(message)
        return True
    except Exception:
        logger.exception(
            "Invio email ACSI fallito per socio %s verso %s",
            member.id,
            settings.acsi_notify_email,
        )
        return False
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def build_acsi_export(members: list[Member]) -> str:
    temp_xlsx = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
    temp_xlsx_path = temp_xlsx.name
    temp_xlsx.close()
    _write_acsi_excel(members, ACSI_TEMPLATE_PATH, temp_xlsx_path)

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    temp_path = temp_file.name
    temp_file.close()

    with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(temp_xlsx_path, arcname="acsi_tesseramento.xlsx")
        for member in members:
            folder = _safe_filename(
                f"{member.last_name}_{member.first_name}_{member.id}"
            )
            for document in member.documents:
                path = UPLOADS_DIR / document.stored_filename
                if not path.exists():
                    continue
                doc_name = _safe_filename(document.original_name)
                archive.write(path, arcname=f"{folder}/{document.id}_{doc_name}")

    try:
        os.unlink(temp_xlsx_path)
    except OSError:
        logger.warning("Impossibile rimuovere il file temporaneo ACSI: %s", temp_xlsx_path)

    return temp_path


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("_")
    return cleaned or "file"


def _acsi_disciplines_for_member(member: Member) -> tuple[list[str], list[str]]:
    sport_type = (member.sport_type or "").strip()
    mapping = ACSI_DISCIPLINE_BY_SPORT.get(sport_type)
    if not mapping:
        return [], []
    coni = list(mapping.get("coni", []))
    acsi = list(mapping.get("acsi", []))
    return coni, acsi


def _acsi_row_values(member: Member) -> dict[str, str]:
    coni, acsi = _acsi_disciplines_for_member(member)
    return {
        "A": member.document_id or "",
        "B": member.last_name or "",
        "C": member.first_name or "",
        "D": member.codice_fiscale or "",
        "E": ACSI_QUALIFICA_DEFAULT,
        "F": member.email or "",
        "G": member.phone or "",
        "H": ACSI_ASSICURAZIONE_DEFAULT,
        "I": coni[0] if len(coni) > 0 else "",
        "J": coni[1] if len(coni) > 1 else "",
        "K": coni[2] if len(coni) > 2 else "",
        "L": acsi[0] if len(acsi) > 0 else "",
        "M": acsi[1] if len(acsi) > 1 else "",
        "N": acsi[2] if len(acsi) > 2 else "",
        "O": ACSI_CONSENSO_DEFAULT,
        "P": ACSI_CONSENSO_DEFAULT,
        "Q": ACSI_CONSENSO_DEFAULT,
    }


def _split_cell_ref(cell_ref: str) -> tuple[str, int] | None:
    match = ACSI_CELL_REF_RE.match(cell_ref)
    if not match:
        return None
    return match.group(1), int(match.group(2))


def _set_inline_cell_value(cell: ET.Element, value: str) -> None:
    for child in list(cell):
        cell.remove(child)
    if value == "":
        cell.attrib.pop("t", None)
        return
    cell.attrib["t"] = "inlineStr"
    is_el = ET.SubElement(cell, f"{{{ACSI_NS['main']}}}is")
    t_el = ET.SubElement(is_el, f"{{{ACSI_NS['main']}}}t")
    if value.startswith(" ") or value.endswith(" "):
        t_el.attrib["{http://www.w3.org/XML/1998/namespace}space"] = "preserve"
    t_el.text = value


def _write_acsi_excel(
    members: list[Member],
    template_path: Path,
    output_path: str,
) -> None:
    if not template_path.exists():
        raise FileNotFoundError(f"Template ACSI non trovato: {template_path}")

    ET.register_namespace("", ACSI_NS["main"])

    def tag(name: str) -> str:
        return f"{{{ACSI_NS['main']}}}{name}"

    with zipfile.ZipFile(template_path, "r") as source:
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as dest:
            for item in source.infolist():
                if item.filename != ACSI_SHEET_PATH:
                    dest.writestr(item, source.read(item.filename))
                    continue

                original_xml = source.read(item.filename)
                # Mantiene i prefissi originali (mc:, x14ac:, r:…): con ns0/ns1
                # Excel segnala il file come danneggiato.
                for _event, (prefix, uri) in ET.iterparse(
                    io.BytesIO(original_xml), events=("start-ns",)
                ):
                    ET.register_namespace(prefix, uri)
                root = ET.fromstring(original_xml)
                sheet_data = root.find("main:sheetData", ACSI_NS)
                if sheet_data is None:
                    raise ValueError("Sheet ACSI non valido: sheetData mancante")

                rows = sheet_data.findall("main:row", ACSI_NS)
                rows_by_index = {
                    int(row.attrib["r"]): row
                    for row in rows
                    if row.attrib.get("r") and row.attrib["r"].isdigit()
                }
                template_row = rows_by_index.get(ACSI_DATA_START_ROW)
                if template_row is None:
                    raise ValueError("Riga modello ACSI mancante (riga 13)")

                template_cells_by_col: dict[str, ET.Element] = {}
                for cell in template_row.findall("main:c", ACSI_NS):
                    cell_ref = cell.attrib.get("r", "")
                    cell_info = _split_cell_ref(cell_ref)
                    if not cell_info:
                        continue
                    template_cells_by_col[cell_info[0]] = cell

                def clone_row(row_index: int) -> ET.Element:
                    new_row = deepcopy(template_row)
                    new_row.attrib["r"] = str(row_index)
                    for cell in new_row.findall("main:c", ACSI_NS):
                        cell_ref = cell.attrib.get("r", "")
                        cell_info = _split_cell_ref(cell_ref)
                        if cell_info:
                            cell.attrib["r"] = f"{cell_info[0]}{row_index}"
                        for child in list(cell):
                            cell.remove(child)
                        cell.attrib.pop("t", None)
                    return new_row

                def insert_row(row_index: int, row: ET.Element) -> None:
                    inserted = False
                    for idx, existing in enumerate(sheet_data.findall("main:row", ACSI_NS)):
                        existing_ref = existing.attrib.get("r")
                        if existing_ref and existing_ref.isdigit() and int(existing_ref) > row_index:
                            sheet_data.insert(idx, row)
                            inserted = True
                            break
                    if not inserted:
                        sheet_data.append(row)

                for offset, member in enumerate(members):
                    row_index = ACSI_DATA_START_ROW + offset
                    row = rows_by_index.get(row_index)
                    if row is None:
                        row = clone_row(row_index)
                        insert_row(row_index, row)
                        rows_by_index[row_index] = row

                    cells_by_col: dict[str, ET.Element] = {}
                    for cell in row.findall("main:c", ACSI_NS):
                        cell_ref = cell.attrib.get("r", "")
                        cell_info = _split_cell_ref(cell_ref)
                        if not cell_info:
                            continue
                        cells_by_col[cell_info[0]] = cell

                    values = _acsi_row_values(member)
                    for col in ACSI_COLUMNS:
                        cell = cells_by_col.get(col)
                        if cell is None:
                            cell = ET.SubElement(row, tag("c"), {"r": f"{col}{row_index}"})
                            template_cell = template_cells_by_col.get(col)
                            if template_cell is not None and "s" in template_cell.attrib:
                                cell.attrib["s"] = template_cell.attrib["s"]
                            cells_by_col[col] = cell
                        _set_inline_cell_value(cell, str(values.get(col, "")))

                dim = root.find("main:dimension", ACSI_NS)
                if dim is not None:
                    dim_ref = dim.attrib.get("ref", "")
                    dim_end_row = 0
                    match = re.match(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$", dim_ref)
                    if match:
                        dim_end_row = int(match.group(4))
                    last_row_needed = ACSI_DATA_START_ROW + max(len(members) - 1, 0)
                    new_end = max(dim_end_row, last_row_needed)
                    if new_end:
                        dim.attrib["ref"] = f"A1:Q{new_end}"

                dest.writestr(
                    item,
                    _restore_root_tag(
                        original_xml,
                        ET.tostring(root, encoding="utf-8", xml_declaration=True),
                    ),
                )


_ROOT_TAG_RE = re.compile(rb"<worksheet\b[^>]*>")
_XMLNS_DECL_RE = re.compile(rb'\sxmlns:([\w.-]+)="[^"]*"')


def _restore_root_tag(original_xml: bytes, generated_xml: bytes) -> bytes:
    """Rimette nel tag <worksheet> le dichiarazioni xmlns dell'originale mancanti.

    ElementTree scarta i namespace non usati (es. x14ac), ma mc:Ignorable="x14ac"
    li richiede ancora: senza, Excel apre il file solo dopo un "ripristino".
    """
    original_tag = _ROOT_TAG_RE.search(original_xml)
    generated_tag = _ROOT_TAG_RE.search(generated_xml)
    if original_tag is None or generated_tag is None:
        return generated_xml
    declared = {m.group(1) for m in _XMLNS_DECL_RE.finditer(generated_tag.group(0))}
    missing = b"".join(
        m.group(0)
        for m in _XMLNS_DECL_RE.finditer(original_tag.group(0))
        if m.group(1) not in declared
    )
    if not missing:
        return generated_xml
    tag = generated_tag.group(0)
    new_tag = tag[:-1] + missing + b">"
    return generated_xml[: generated_tag.start()] + new_tag + generated_xml[generated_tag.end():]
