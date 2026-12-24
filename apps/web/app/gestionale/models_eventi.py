"""Eventi: movimenti di pagamento degli iscritti e foto dell'evento.

- `RegistrationPayment`: ogni incasso (o tentativo/dichiarazione) di un'iscrizione. La somma dei
  "confermato" è `EventRegistration.paid_amount_cents`. Si scrive solo da `eventi_pagamenti.py`.
- `EventPhoto`: foto caricate dallo staff o mandate dai partecipanti (da approvare).
"""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, relationship

from ..database import Base, TenantMixin

PAYMENT_STATUSES: dict[str, str] = {
    "avviato": "Carta: in attesa della banca",
    "dichiarato": "Da verificare",
    "confermato": "Ricevuto",
    "respinto": "Non riuscito",
}


class RegistrationPayment(TenantMixin, Base):
    """Un pagamento di un iscritto: carta (Nexi), PayPal, contanti…"""

    __tablename__ = "event_payments"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    registration_id: Mapped[int] = Column(
        ForeignKey("event_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount_cents: Mapped[int] = Column(Integer, nullable=False)
    method: Mapped[str] = Column(String(20), nullable=False)  # eventi_pagamenti.METHODS
    status: Mapped[str] = Column(String(12), nullable=False, default="confermato")
    reference: Mapped[str | None] = Column(String(40), unique=True)  # codTrans Nexi
    note: Mapped[str | None] = Column(String(300))
    # Incasso di un'iscrizione segnata pagata prima di questa tabella: in prima nota è "er:<id>".
    legacy: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    by_label: Mapped[str | None] = Column(String(160))
    by_user_id: Mapped[int | None] = Column(Integer)
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())
    confirmed_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))


class EventPhoto(TenantMixin, Base):
    """Foto di un evento. Quelle dei partecipanti restano in attesa finché lo staff non approva."""

    __tablename__ = "event_photos"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    photo_id: Mapped[int] = Column(ForeignKey("photos.id"), nullable=False)
    registration_id: Mapped[int | None] = Column(Integer, index=True)  # None = caricata dallo staff
    author: Mapped[str | None] = Column(String(160))
    approved: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())

    photo: Mapped["Photo"] = relationship("Photo")  # type: ignore[name-defined]  # noqa: F821
