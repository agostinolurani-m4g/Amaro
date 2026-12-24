"""Giornata evento: opzioni d'iscrizione su misura, postazioni di consegna, cibo online.

Pensato per eventi grandi (es. Giro d'Amaro) ma valido per qualsiasi `Event`:

- `EventOptionGroup` / `EventOptionChoice`: domande del modulo d'iscrizione definite dallo
  staff (Percorso: Lungo/Corto; Pasti: Pranzo/Cena; Maglia: S/M/L…), con prezzo e posti.
  Le scelte di ogni iscritto stanno in `RegistrationChoice`.
- `EventStation`: postazioni del giorno dell'evento ("Arrivato", "Pacco gara", "Pranzo",
  "Partenza", "Arrivo"…). Una postazione può valere solo per chi ha certe scelte
  (`condition_choice_ids`). Ogni consegna/passaggio è una `StationMark`.
- `EventProduct` / `EventOrder` / `EventOrderItem`: cibo e bevande venduti online (Nexi) o in
  cassa; l'ordine ha un QR (`token`) che lo staff scansiona per consegnare.

Ogni iscrizione ha un `pass_token` (colonna aggiunta a `event_registrations`) che va nel QR
del "pass" del partecipante.
"""
from __future__ import annotations

import json

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, relationship

from ..database import Base, TenantMixin

OPTION_KINDS: dict[str, str] = {
    "single": "Una scelta",
    "multi": "Più scelte",
    "qty": "Quantità (es. pasti per accompagnatori)",
}

STATION_KINDS: dict[str, str] = {
    "consegna": "Consegna / spunta (pacco gara, pasto, maglia, arrivato…)",
    "tempo": "Passaggio cronometrato (partenza, arrivo)",
}

TIMING_ROLES: dict[str, str] = {
    "": "Nessuno",
    "partenza": "Partenza (inizio del tempo)",
    "arrivo": "Arrivo (fine del tempo)",
}

ORDER_STATUSES: dict[str, str] = {
    "pending": "In attesa di pagamento",
    "paid": "Pagato",
    "failed": "Pagamento non riuscito",
    "annullato": "Annullato",
}

ORDER_CHANNELS: dict[str, str] = {"online": "Online", "cassa": "Cassa"}
PAYMENT_METHODS: dict[str, str] = {
    "nexi": "Carta online",
    "contanti": "Contanti",
    "pos": "POS",
    "omaggio": "Omaggio",
}


class EventOptionGroup(TenantMixin, Base):
    """Una domanda del modulo d'iscrizione (es. "Percorso", "Pasti", "Maglia")."""

    __tablename__ = "event_option_groups"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    label: Mapped[str] = Column(String(120), nullable=False)
    help_text: Mapped[str | None] = Column(String(300))
    kind: Mapped[str] = Column(String(10), nullable=False, default="single")  # OPTION_KINDS
    required: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    # False = solo staff: non compare nel modulo pubblico, si imposta dal gestionale.
    public: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    max_qty: Mapped[int] = Column(Integer, nullable=False, default=5)  # solo kind=qty
    position: Mapped[int] = Column(Integer, nullable=False, default=0)

    choices: Mapped[list["EventOptionChoice"]] = relationship(
        "EventOptionChoice",
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="EventOptionChoice.position, EventOptionChoice.id",
    )


class EventOptionChoice(TenantMixin, Base):
    """Una risposta possibile (es. "Lungo 120 km", "Pranzo", "Taglia M")."""

    __tablename__ = "event_option_choices"

    id: Mapped[int] = Column(Integer, primary_key=True)
    group_id: Mapped[int] = Column(ForeignKey("event_option_groups.id"), nullable=False, index=True)
    label: Mapped[str] = Column(String(120), nullable=False)
    # Sigla breve per i badge allo scanner (es. "LUNGO", "PRANZO"); vuota = label.
    code: Mapped[str | None] = Column(String(20))
    description: Mapped[str | None] = Column(String(300))
    price_cents: Mapped[int] = Column(Integer, nullable=False, default=0)  # per unità
    capacity: Mapped[int | None] = Column(Integer)  # posti/pezzi totali, None = illimitati
    requires_medical: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)

    group: Mapped["EventOptionGroup"] = relationship("EventOptionGroup", back_populates="choices")

    @property
    def badge(self) -> str:
        return (self.code or self.label or "").strip()


class RegistrationChoice(TenantMixin, Base):
    """Scelta fatta da un iscritto."""

    __tablename__ = "registration_choices"
    __table_args__ = (UniqueConstraint("registration_id", "choice_id", name="uq_registration_choice"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    registration_id: Mapped[int] = Column(
        ForeignKey("event_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_id: Mapped[int] = Column(ForeignKey("event_option_groups.id"), nullable=False)
    choice_id: Mapped[int] = Column(ForeignKey("event_option_choices.id"), nullable=False, index=True)
    quantity: Mapped[int] = Column(Integer, nullable=False, default=1)
    unit_price_cents: Mapped[int] = Column(Integer, nullable=False, default=0)  # prezzo al momento

    choice: Mapped["EventOptionChoice"] = relationship("EventOptionChoice")
    group: Mapped["EventOptionGroup"] = relationship("EventOptionGroup")


class EventStation(TenantMixin, Base):
    """Postazione del giorno dell'evento: cosa si consegna o si registra."""

    __tablename__ = "event_stations"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    label: Mapped[str] = Column(String(120), nullable=False)
    kind: Mapped[str] = Column(String(10), nullable=False, default="consegna")  # STATION_KINDS
    timing_role: Mapped[str] = Column(String(10), nullable=False, default="")  # TIMING_ROLES
    # JSON: lista di id di EventOptionChoice. Vuota = vale per tutti gli iscritti.
    # Se piena vale solo per chi ha almeno una di queste scelte; la quantità dovuta è la
    # somma delle quantità scelte (es. 3 pranzi = 3 consegne).
    condition_choice_ids: Mapped[str | None] = Column(Text)
    # Se vero la postazione accetta solo iscritti in regola col pagamento.
    require_paid: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    instructions: Mapped[str | None] = Column(String(300))  # promemoria per il volontario
    active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)

    def condition_ids(self) -> list[int]:
        try:
            raw = json.loads(self.condition_choice_ids or "[]")
        except (TypeError, ValueError):
            return []
        return [int(x) for x in raw if str(x).isdigit()]

    def set_condition_ids(self, ids: list[int]) -> None:
        clean = sorted({int(i) for i in ids})
        self.condition_choice_ids = json.dumps(clean) if clean else None


class StationMark(TenantMixin, Base):
    """Consegna o passaggio registrato a una postazione."""

    __tablename__ = "station_marks"
    __table_args__ = (UniqueConstraint("station_id", "registration_id", name="uq_station_mark"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    station_id: Mapped[int] = Column(ForeignKey("event_stations.id"), nullable=False, index=True)
    registration_id: Mapped[int] = Column(
        ForeignKey("event_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    quantity: Mapped[int] = Column(Integer, nullable=False, default=1)  # quante unità consegnate
    at: Mapped[DateTime] = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    by_user_id: Mapped[int | None] = Column(Integer)
    by_label: Mapped[str | None] = Column(String(160))
    note: Mapped[str | None] = Column(String(300))
    # "pass" = segnato dal partecipante sulla sua pagina; vuoto = dallo staff
    source: Mapped[str | None] = Column(String(10))
    # Distanza dal ritrovo quando si è segnato da solo (la posizione non viene salvata)
    distance_m: Mapped[int | None] = Column(Integer)

    station: Mapped["EventStation"] = relationship("EventStation")


class EventProduct(TenantMixin, Base):
    """Cibo, bevande o altro venduto all'evento."""

    __tablename__ = "event_products"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    name: Mapped[str] = Column(String(120), nullable=False)
    description: Mapped[str | None] = Column(String(300))
    category: Mapped[str | None] = Column(String(60))  # "Cibo", "Bevande"…
    price_cents: Mapped[int] = Column(Integer, nullable=False, default=0)
    stock: Mapped[int | None] = Column(Integer)  # pezzi disponibili in tutto, None = illimitati
    online: Mapped[bool] = Column(Boolean, nullable=False, default=True)  # acquistabile dal sito
    active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)


class EventOrder(TenantMixin, Base):
    """Ordine di cibo/bevande: online (Nexi) o battuto in cassa."""

    __tablename__ = "event_orders"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False, index=True)
    token: Mapped[str] = Column(String(40), nullable=False, unique=True)  # nel QR
    short_code: Mapped[str] = Column(String(8), nullable=False, index=True)  # da dettare a voce
    reference: Mapped[str | None] = Column(String(40), unique=True)  # codTrans Nexi
    registration_id: Mapped[int | None] = Column(ForeignKey("event_registrations.id", ondelete="SET NULL"))
    buyer_name: Mapped[str | None] = Column(String(160))
    buyer_email: Mapped[str | None] = Column(String(140))
    buyer_phone: Mapped[str | None] = Column(String(40))
    channel: Mapped[str] = Column(String(10), nullable=False, default="online")  # ORDER_CHANNELS
    status: Mapped[str] = Column(String(12), nullable=False, default="pending")  # ORDER_STATUSES
    payment_method: Mapped[str | None] = Column(String(12))  # PAYMENT_METHODS
    total_cents: Mapped[int] = Column(Integer, nullable=False, default=0)
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())
    paid_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    collected_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))  # tutto consegnato
    created_by_label: Mapped[str | None] = Column(String(160))
    notes: Mapped[str | None] = Column(String(300))

    items: Mapped[list["EventOrderItem"]] = relationship(
        "EventOrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="EventOrderItem.id",
    )


class EventOrderItem(TenantMixin, Base):
    __tablename__ = "event_order_items"

    id: Mapped[int] = Column(Integer, primary_key=True)
    order_id: Mapped[int] = Column(ForeignKey("event_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id: Mapped[int | None] = Column(ForeignKey("event_products.id", ondelete="SET NULL"))
    name: Mapped[str] = Column(String(120), nullable=False)  # copia al momento dell'ordine
    unit_price_cents: Mapped[int] = Column(Integer, nullable=False, default=0)
    quantity: Mapped[int] = Column(Integer, nullable=False, default=1)
    delivered_qty: Mapped[int] = Column(Integer, nullable=False, default=0)

    order: Mapped["EventOrder"] = relationship("EventOrder", back_populates="items")
