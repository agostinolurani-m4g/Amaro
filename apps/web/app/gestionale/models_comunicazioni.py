"""Comunicazioni email ai soci: storico degli invii e destinatari."""
from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, relationship

from ..database import Base, TenantMixin

STATUS_SENDING = "invio"
STATUS_SENT = "inviata"
STATUS_ERROR = "errore"

RECIPIENT_QUEUED = "in_coda"
RECIPIENT_SENT = "inviata"
RECIPIENT_ERROR = "errore"
RECIPIENT_SKIPPED = "saltata"


class Communication(TenantMixin, Base):
    """Un'email inviata a un gruppo di persone."""

    __tablename__ = "communications"

    id: Mapped[int] = Column(Integer, primary_key=True)
    subject: Mapped[str] = Column(String(200), nullable=False)
    body: Mapped[str] = Column(Text, nullable=False)
    segment: Mapped[str] = Column(String(60), nullable=False)
    segment_label: Mapped[str | None] = Column(String(200))
    status: Mapped[str] = Column(String(20), nullable=False, default=STATUS_SENDING)
    recipients_count: Mapped[int] = Column(Integer, nullable=False, default=0)
    sent_count: Mapped[int] = Column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = Column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = Column(Integer, nullable=False, default=0)
    created_by_user_id: Mapped[int | None] = Column(Integer)
    created_by_label: Mapped[str | None] = Column(String(160))
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))

    recipients: Mapped[list["CommunicationRecipient"]] = relationship(
        "CommunicationRecipient",
        back_populates="communication",
        cascade="all, delete-orphan",
        order_by="CommunicationRecipient.id",
    )


class CommunicationRecipient(TenantMixin, Base):
    __tablename__ = "communication_recipients"

    id: Mapped[int] = Column(Integer, primary_key=True)
    communication_id: Mapped[int] = Column(
        ForeignKey("communications.id"), nullable=False, index=True
    )
    member_id: Mapped[int | None] = Column(Integer)  # vuoto per iscritti a eventi e staff
    name: Mapped[str | None] = Column(String(200))
    first_name: Mapped[str | None] = Column(String(100))
    last_name: Mapped[str | None] = Column(String(100))
    email: Mapped[str | None] = Column(String(200))
    status: Mapped[str] = Column(String(20), nullable=False, default=RECIPIENT_QUEUED)
    sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))

    communication: Mapped["Communication"] = relationship(
        "Communication", back_populates="recipients"
    )
