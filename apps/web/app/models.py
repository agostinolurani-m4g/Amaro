from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Text, Boolean, func
from sqlalchemy.orm import Mapped, relationship

from .database import Base, TenantMixin

DOCUMENT_CATEGORY_IDENTITY = "Carta d'identita / Passaporto"
DOCUMENT_CATEGORY_HEALTH = "Tessera sanitaria"
DOCUMENT_CATEGORY_MEDICAL = "Certificato medico agonistico"

MEMBERSHIP_STATUS_PENDING = "da_tesserare"
MEMBERSHIP_STATUS_COMPLETED = "tesserato"


class Event(TenantMixin, Base):
    __tablename__ = "events"

    id: Mapped[int] = Column(Integer, primary_key=True)
    title: Mapped[str] = Column(String(160), nullable=False)
    slug: Mapped[str] = Column(String(160), unique=True, nullable=False)
    description: Mapped[str | None] = Column(Text)
    activity: Mapped[str | None] = Column(String(120))
    location: Mapped[str | None] = Column(String(120))
    location_map_url: Mapped[str | None] = Column(String(255))
    summary: Mapped[str | None] = Column(Text)
    date: Mapped[Date | None] = Column(Date)
    hero_quote: Mapped[str | None] = Column(String(240))
    teaser: Mapped[str | None] = Column(String(240))
    cover_image_url: Mapped[str | None] = Column(String(255))
    gallery_urls: Mapped[str | None] = Column(Text)
    is_featured: Mapped[bool] = Column(Boolean, default=False)
    is_amaro_event: Mapped[bool] = Column(Boolean, default=False)
    require_first_name: Mapped[bool] = Column(Boolean, default=True)
    require_last_name: Mapped[bool] = Column(Boolean, default=True)
    require_email: Mapped[bool] = Column(Boolean, default=True)
    require_phone: Mapped[bool] = Column(Boolean, default=True)
    require_residence: Mapped[bool] = Column(Boolean, default=False)
    require_intolerances: Mapped[bool] = Column(Boolean, default=False)
    require_acsi_fci: Mapped[bool] = Column(Boolean, default=False)
    require_medical_certificate: Mapped[bool] = Column(Boolean, default=False)
    medical_certificate_policy: Mapped[str] = Column(
        String(20), default="optional"
    )  # none | optional | required (lungo resta sempre obbligo agonistico)
    route_option_mode: Mapped[str] = Column(
        String(20), default="distances"
    )  # distances | trail | corsa
    require_privacy_photo: Mapped[bool] = Column(Boolean, default=True)
    require_privacy_other: Mapped[bool] = Column(Boolean, default=True)
    registration_notes: Mapped[str | None] = Column(Text)
    documents_urls: Mapped[str | None] = Column(Text)
    instagram_url: Mapped[str | None] = Column(String(255))
    enable_lunch_option: Mapped[bool] = Column(Boolean, default=False)
    lunch_description: Mapped[str | None] = Column(Text)
    enable_discipline_option: Mapped[bool] = Column(Boolean, default=False)
    enable_route_option: Mapped[bool] = Column(Boolean, default=False)
    waiver_url: Mapped[str | None] = Column(String(255))
    require_waiver_upload: Mapped[bool] = Column(Boolean, default=False)
    require_waiver_acceptance: Mapped[bool] = Column(Boolean, default=False)
    enable_jersey: Mapped[bool] = Column(Boolean, default=False)
    jersey_description: Mapped[str | None] = Column(Text)
    jersey_sizes: Mapped[str | None] = Column(String(140))
    jersey_price_cents: Mapped[int | None] = Column(Integer)
    jersey_image_url_male: Mapped[str | None] = Column(String(255))
    jersey_image_url_female: Mapped[str | None] = Column(String(255))
    jersey_gallery_urls: Mapped[str | None] = Column(Text)
    jersey_gallery_link: Mapped[str | None] = Column(String(255))
    event_price_cents: Mapped[int | None] = Column(Integer)
    event_lunch_price_cents: Mapped[int | None] = Column(Integer)
    sponsors_urls: Mapped[str | None] = Column(Text)
    route_gpx_urls: Mapped[str | None] = Column(Text)
    event_activities_config: Mapped[str | None] = Column(Text)
    registration_capacity: Mapped[int | None] = Column(Integer)
    # Giornata evento (gestionale/models_giornata.py): cibo acquistabile online dal sito
    food_online_open: Mapped[bool] = Column(Boolean, default=False)
    food_note: Mapped[str | None] = Column(Text)
    # Info logistiche e gruppo (gestionale/routes_eventi_facili.py)
    meeting_time: Mapped[str | None] = Column(String(5))  # "08:30"
    meeting_point: Mapped[str | None] = Column(String(200))
    meeting_coords: Mapped[str | None] = Column(String(60))  # "45.4642, 9.1900" (controllo posizione)
    program_text: Mapped[str | None] = Column(Text)  # una riga per voce: "08:30 | Ritrovo"
    bring_text: Mapped[str | None] = Column(Text)  # cosa portare
    contact_name: Mapped[str | None] = Column(String(120))
    contact_phone: Mapped[str | None] = Column(String(40))
    whatsapp_url: Mapped[str | None] = Column(String(255))  # invito al gruppo, solo per gli iscritti
    # Pagamenti: "online" = si paga iscrivendosi; "dopo" = prima ci si segna, poi si paga
    payment_mode: Mapped[str] = Column(String(10), nullable=False, default="online")
    payments_open: Mapped[bool] = Column(Boolean, nullable=False, default=False)  # solo con "dopo"
    payment_deadline: Mapped[Date | None] = Column(Date)
    pay_methods: Mapped[str | None] = Column(String(120))  # "nexi,paypal,…"; vuoto = predefiniti
    # Giornata: il partecipante segna da solo partenza/arrivo e manda foto dalla sua pagina
    self_checkin: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    results_public: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    participant_photos: Mapped[bool] = Column(Boolean, nullable=False, default=False)

    registrations: Mapped[list["EventRegistration"]] = relationship(
        "EventRegistration", back_populates="event", cascade="all, delete-orphan"
    )
    waitlist_entries: Mapped[list["EventWaitlistEntry"]] = relationship(
        "EventWaitlistEntry", back_populates="event", cascade="all, delete-orphan"
    )


class MerchItem(TenantMixin, Base):
    __tablename__ = "merch_items"

    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(140), nullable=False)
    slug: Mapped[str] = Column(String(140), unique=True, nullable=False)
    description: Mapped[str | None] = Column(Text)
    price_cents: Mapped[int] = Column(Integer, default=0)
    stock: Mapped[int] = Column(Integer, default=0)
    image_url: Mapped[str | None] = Column(String(255))


class Member(TenantMixin, Base):
    __tablename__ = "members"

    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(200), nullable=False)
    first_name: Mapped[str] = Column(String(80), nullable=False)
    last_name: Mapped[str] = Column(String(80), nullable=False)
    email: Mapped[str] = Column(String(140), nullable=False)
    phone: Mapped[str | None] = Column(String(40))
    birth_date: Mapped[Date | None] = Column(Date)
    birth_place: Mapped[str | None] = Column(String(140))
    residence: Mapped[str | None] = Column(String(220))
    codice_fiscale: Mapped[str | None] = Column(String(32))
    document_type: Mapped[str | None] = Column(String(80))
    document_number: Mapped[str | None] = Column(String(60))
    document_id: Mapped[str | None] = Column(String(90))
    tessera_sanitaria: Mapped[str | None] = Column(String(80))
    medical_certificate: Mapped[str | None] = Column(Text)
    medical_certificate_expiry: Mapped[Date | None] = Column(Date)
    membership_type: Mapped[str] = Column(String(80), nullable=False)
    sport_type: Mapped[str | None] = Column(String(80))
    message: Mapped[str | None] = Column(Text)
    membership_status: Mapped[str] = Column(
        String(40), default=MEMBERSHIP_STATUS_PENDING
    )
    payment_status: Mapped[str] = Column(String(60), default="pending")
    payment_reference: Mapped[str | None] = Column(String(120))
    access_code: Mapped[str | None] = Column(String(80))
    password_hash: Mapped[str | None] = Column(String(200))
    password_reset_token_hash: Mapped[str | None] = Column(String(200))
    password_reset_expires_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    acsi_submitted_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    medical_manual_review_notified_at: Mapped[DateTime | None] = Column(
        DateTime(timezone=True)
    )
    strava_access_token: Mapped[str | None] = Column(Text)
    strava_refresh_token: Mapped[str | None] = Column(Text)
    strava_expires_at: Mapped[int | None] = Column(Integer)
    strava_athlete_id: Mapped[int | None] = Column(Integer)
    strava_scope: Mapped[str | None] = Column(Text)  # scope concesso (vuoto = collegato prima della lettura)
    # Gestionale: libro soci e tesseramento
    member_number: Mapped[int | None] = Column(Integer)  # n. progressivo libro soci
    admitted_at: Mapped[Date | None] = Column(Date)  # data ammissione
    ended_at: Mapped[Date | None] = Column(Date)  # data cessazione (vuoto = socio attivo)
    season_year: Mapped[int | None] = Column(Integer)  # anno sociale del tesseramento
    card_number: Mapped[str | None] = Column(String(60))  # n. tessera ente (ACSI, FCI…)
    card_expiry: Mapped[Date | None] = Column(Date)
    internal_notes: Mapped[str | None] = Column(Text)
    privacy_consent_at: Mapped[DateTime | None] = Column(DateTime)  # consenso informativa al tesseramento
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    documents: Mapped[list["MemberDocument"]] = relationship(
        "MemberDocument", back_populates="member", cascade="all, delete-orphan"
    )


class MemberDocument(TenantMixin, Base):
    __tablename__ = "member_documents"

    id: Mapped[int] = Column(Integer, primary_key=True)
    member_id: Mapped[int] = Column(ForeignKey("members.id"), nullable=False)
    document_category: Mapped[str | None] = Column(String(80))
    original_name: Mapped[str] = Column(String(255), nullable=False)
    stored_filename: Mapped[str] = Column(String(255), nullable=False)
    content_type: Mapped[str | None] = Column(String(120))
    ocr_status: Mapped[str | None] = Column(String(20), default="pending")
    ocr_valid: Mapped[bool | None] = Column(Boolean)
    ocr_notes: Mapped[str | None] = Column(Text)
    ocr_text: Mapped[str | None] = Column(Text)
    uploaded_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    member: Mapped["Member"] = relationship("Member", back_populates="documents")


class MembershipPayment(TenantMixin, Base):
    __tablename__ = "membership_payments"

    id: Mapped[int] = Column(Integer, primary_key=True)
    reference: Mapped[str] = Column(String(40), unique=True, nullable=False)
    email: Mapped[str | None] = Column(String(140))
    sport_type: Mapped[str] = Column(String(80), nullable=False)
    amount_cents: Mapped[int] = Column(Integer, nullable=False)
    status: Mapped[str] = Column(String(20), default="pending")
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    paid_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    member_id: Mapped[int | None] = Column(ForeignKey("members.id"))


class EventRegistration(TenantMixin, Base):
    __tablename__ = "event_registrations"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False)
    first_name: Mapped[str | None] = Column(String(80))
    last_name: Mapped[str | None] = Column(String(80))
    email: Mapped[str | None] = Column(String(140))
    phone: Mapped[str | None] = Column(String(40))
    residence: Mapped[str | None] = Column(String(220))
    intolerances: Mapped[str | None] = Column(Text)
    privacy_photo: Mapped[bool] = Column(Boolean, default=False)
    privacy_other: Mapped[bool] = Column(Boolean, default=False)
    acsi_fci_original_name: Mapped[str | None] = Column(String(255))
    acsi_fci_stored_filename: Mapped[str | None] = Column(String(255))
    acsi_fci_content_type: Mapped[str | None] = Column(String(120))
    medical_original_name: Mapped[str | None] = Column(String(255))
    medical_stored_filename: Mapped[str | None] = Column(String(255))
    medical_content_type: Mapped[str | None] = Column(String(120))
    lunch_option: Mapped[str | None] = Column(String(40))
    lunch_guests: Mapped[int | None] = Column(Integer)
    team_name: Mapped[str | None] = Column(String(120))
    discipline: Mapped[str | None] = Column(String(40))
    route_length: Mapped[str | None] = Column(String(40))
    waiver_original_name: Mapped[str | None] = Column(String(255))
    waiver_stored_filename: Mapped[str | None] = Column(String(255))
    waiver_content_type: Mapped[str | None] = Column(String(120))
    waiver_accepted: Mapped[bool] = Column(Boolean, default=False)
    jersey_size: Mapped[str | None] = Column(String(40))
    jersey_gender: Mapped[str | None] = Column(String(40))
    payment_reference: Mapped[str | None] = Column(String(40))
    payment_status: Mapped[str | None] = Column(String(20))
    total_amount_cents: Mapped[int | None] = Column(Integer)
    # Gestionale: giorno gara
    bib_number: Mapped[str | None] = Column(String(20))  # pettorale
    checked_in_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    admin_notes: Mapped[str | None] = Column(Text)
    # Giornata evento: token del QR del "pass" del partecipante (random, non indovinabile)
    pass_token: Mapped[str | None] = Column(String(40), index=True)
    # Soldi davvero ricevuti (somma di event_payments confermati). None = iscrizione vecchia:
    # vale payment_status. Si modifica solo con gestionale/eventi_pagamenti.py.
    paid_amount_cents: Mapped[int | None] = Column(Integer)
    # Metodo con cui dice di aver pagato, in attesa di conferma dello staff (es. "paypal")
    payment_claim: Mapped[str | None] = Column(String(20))
    payment_requested_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    logistics_sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    strava_url: Mapped[str | None] = Column(String(255))
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )

    event: Mapped["Event"] = relationship("Event", back_populates="registrations")


class EventWaitlistEntry(TenantMixin, Base):
    __tablename__ = "event_waitlist_entries"

    id: Mapped[int] = Column(Integer, primary_key=True)
    event_id: Mapped[int] = Column(ForeignKey("events.id"), nullable=False)
    first_name: Mapped[str] = Column(String(80), nullable=False)
    last_name: Mapped[str] = Column(String(80), nullable=False)
    phone: Mapped[str] = Column(String(40), nullable=False)
    email: Mapped[str] = Column(String(140), nullable=False)
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )

    event: Mapped["Event"] = relationship("Event", back_populates="waitlist_entries")


class BarOrder(Base):
    __tablename__ = "bar_orders"

    id: Mapped[int] = Column(Integer, primary_key=True)
    reference: Mapped[str] = Column(String(40), unique=True, nullable=False)
    kind: Mapped[str] = Column(String(10), default="bar", nullable=False)
    email: Mapped[str | None] = Column(String(140))
    items_json: Mapped[str] = Column(Text, nullable=False)
    amount_cents: Mapped[int] = Column(Integer, nullable=False)
    payment_status: Mapped[str] = Column(String(20), default="pending")
    payment_method: Mapped[str | None] = Column(String(20))
    short_code: Mapped[str | None] = Column(String(12))
    voucher_token: Mapped[str | None] = Column(String(80), unique=True)
    voucher_status: Mapped[str] = Column(String(20), default="none")
    consumption_tokens_json: Mapped[str | None] = Column(Text)
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    paid_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    order_email_sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    confirmation_email_to: Mapped[str | None] = Column(String(140))
    redeemed_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))


class PhotoAlbum(TenantMixin, Base):
    """Album foto del sito, gestito dal gestionale (/gestionale/foto)."""

    __tablename__ = "photo_albums"

    id: Mapped[int] = Column(Integer, primary_key=True)
    title: Mapped[str] = Column(String(160), nullable=False)
    slug: Mapped[str] = Column(String(160), unique=True, nullable=False)
    description: Mapped[str | None] = Column(Text)
    date: Mapped[Date | None] = Column(Date)
    is_published: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    # niente FK: evita il ciclo album <-> foto; la foto si risolve a mano
    cover_photo_id: Mapped[int | None] = Column(Integer)
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )

    photos: Mapped[list["Photo"]] = relationship(
        "Photo",
        back_populates="album",
        order_by="(Photo.position, Photo.id)",
    )


class Photo(TenantMixin, Base):
    """Foto caricata dal gestionale: file in UPLOAD_PATH/media, servita su /media/."""

    __tablename__ = "photos"

    id: Mapped[int] = Column(Integer, primary_key=True)
    album_id: Mapped[int | None] = Column(ForeignKey("photo_albums.id"))
    stored_filename: Mapped[str] = Column(String(80), nullable=False)
    thumb_filename: Mapped[str] = Column(String(80), nullable=False)
    original_name: Mapped[str | None] = Column(String(255))
    caption: Mapped[str | None] = Column(String(240))
    width: Mapped[int | None] = Column(Integer)
    height: Mapped[int | None] = Column(Integer)
    show_on_home: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)
    # "gallery" = pagina Foto del gestionale; "blog" = copertina/immagine di un articolo
    source: Mapped[str] = Column(String(20), nullable=False, default="gallery")
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )

    album: Mapped["PhotoAlbum | None"] = relationship(
        "PhotoAlbum", back_populates="photos"
    )

    @property
    def url(self) -> str:
        return f"/media/{self.stored_filename}"

    @property
    def thumb_url(self) -> str:
        return f"/media/{self.thumb_filename}"


class BlogPost(TenantMixin, Base):
    __tablename__ = "blog_posts"

    id: Mapped[int] = Column(Integer, primary_key=True)
    title: Mapped[str] = Column(String(200), nullable=False)
    slug: Mapped[str] = Column(String(200), unique=True, nullable=False)
    excerpt: Mapped[str | None] = Column(String(400))
    body_html: Mapped[str | None] = Column(Text)
    cover_photo_id: Mapped[int | None] = Column(ForeignKey("photos.id"))
    is_published: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    published_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[DateTime | None] = Column(
        DateTime(timezone=True), onupdate=func.now()
    )

    cover_photo: Mapped["Photo | None"] = relationship("Photo")


class MemberRide(TenantMixin, Base):
    """Uscita riservata ai soci: compare solo nell'area tesserati (sola lettura)."""

    __tablename__ = "member_rides"

    id: Mapped[int] = Column(Integer, primary_key=True)
    title: Mapped[str] = Column(String(160), nullable=False)
    date: Mapped[Date] = Column(Date, nullable=False)
    start_time: Mapped[str | None] = Column(String(5))  # "08:30"
    meeting_point: Mapped[str | None] = Column(String(200))
    meeting_map_url: Mapped[str | None] = Column(String(255))
    distance_km: Mapped[int | None] = Column(Integer)
    elevation_m: Mapped[int | None] = Column(Integer)
    route_url: Mapped[str | None] = Column(String(255))
    notes: Mapped[str | None] = Column(Text)


class M4gRegistration(Base):
    __tablename__ = "m4g_registrations"

    id: Mapped[int] = Column(Integer, primary_key=True)
    reference: Mapped[str] = Column(String(40), unique=True, nullable=False)
    activity: Mapped[str] = Column(String(20), nullable=False)
    first_name: Mapped[str | None] = Column(String(80))
    last_name: Mapped[str | None] = Column(String(80))
    email: Mapped[str | None] = Column(String(140))
    phone: Mapped[str | None] = Column(String(40))
    payload_json: Mapped[str] = Column(Text, nullable=False, default="{}")
    amount_cents: Mapped[int] = Column(Integer, nullable=False)
    payment_status: Mapped[str] = Column(String(20), default="pending")
    hidden: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    confirmation_token: Mapped[str | None] = Column(String(80), unique=True)
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now()
    )
    paid_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    paid_email_sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    logistics_email_sent_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    event_checkin_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    activity_finished_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
