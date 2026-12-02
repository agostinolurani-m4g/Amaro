"""Immagini locali curate per il sito pubblico (home e galleria).

Ogni voce punta a una miniatura WebP ottimizzata in ``static/img/site/`` (lato
lungo 800px) e, quando c'è, all'originale ad alta risoluzione da aprire al clic.
Path relativi a ``/static``; ``width``/``height`` sono quelli della miniatura,
usati negli ``<img>`` per evitare salti di layout.

Per rigenerare le miniature: Pillow, ``thumbnail((800, 800))``, WebP quality 80.
"""

from __future__ import annotations

from dataclasses import dataclass

INSTAGRAM_PROFILE_URL = "https://www.instagram.com/amaro.bici/"
INSTAGRAM_HANDLE = "@amaro.bici"
# Stesso indirizzo pubblico usato dal sito Move for Gaza (m4g_config.M4G_EVENT)
CONTACT_EMAIL = "amaro.bici@gmail.com"
CITY = "Milano"
# Post Instagram (carosello) dell'annuncio Move for Gaza 2026
INSTAGRAM_M4G_POST_URL = "https://www.instagram.com/p/Dd65foPiL6K/"


@dataclass(frozen=True)
class SiteImage:
    src: str
    alt: str
    width: int
    height: int
    full: str | None = None
    source_url: str | None = None
    caption: str | None = None

    @property
    def is_portrait(self) -> bool:
        return self.height > self.width


def _m4g_2025(n: int, alt: str, width: int, height: int) -> SiteImage:
    return SiteImage(
        src=f"img/site/m4g-2025-{n:02d}.webp",
        alt=alt,
        width=width,
        height=height,
        full=f"m4g/2025/m4g-edizione-2025-{n:02d}.jpeg",
    )


def _instagram(slug: str, alt: str, caption: str) -> SiteImage:
    return SiteImage(
        src=f"img/site/ig-{slug}.webp",
        alt=alt,
        width=600,
        height=800,
        full=f"img/instagram/{slug}.jpg",
        source_url=INSTAGRAM_M4G_POST_URL,
        caption=caption,
    )


HERO_IMAGE = SiteImage(
    src="img/site/hero-1600.webp",
    alt="Panorama di guglie rocciose tra le nuvole, osservato da un belvedere",
    width=1600,
    height=900,
    full="img/hero.png",
)

# Slide del post Instagram di Move for Gaza (poster grafici 3:4)
INSTAGRAM_IMAGES: list[SiteImage] = [
    _instagram(
        "m4g-iscrizioni-aperte",
        "Poster Move4Gaza: iscrizioni aperte su move-4-gaza.com, sabato 17 ottobre, Arci Olmi Milano",
        "Move4Gaza: iscrizioni aperte",
    ),
    _instagram(
        "m4g-ride",
        "Poster Ride for Gaza: tre percorsi in bici da 110, 94 e 20 km, strada o gravel",
        "Ride for Gaza: tre percorsi in bici",
    ),
    _instagram(
        "m4g-run",
        "Poster Run for Gaza: anello di 7 km al Parco Agricolo Sud, singolo o staffetta",
        "Run for Gaza: 7 km al Parco Agricolo Sud",
    ),
    _instagram(
        "m4g-play",
        "Poster Play for Gaza: torneo solidale di calcio a 5 aperto a tutti",
        "Play for Gaza: torneo di calcio a 5",
    ),
    _instagram(
        "m4g-programma",
        "Poster con il programma della giornata Move4Gaza: sport al mattino, poi talk, merch e cibo",
        "Il programma della giornata",
    ),
]

# Foto reali della prima edizione di Move for Gaza (2025), senza doppioni
M4G_2025_IMAGES: list[SiteImage] = [
    _m4g_2025(1, "Due cicliste pedalano su una ciclabile alberata durante Move for Gaza 2025", 640, 800),
    _m4g_2025(3, "Il gruppo di Ride for Gaza in fila su una strada di campagna", 640, 800),
    _m4g_2025(7, "Partecipanti seduti sul prato e sulle sedie a riposare dopo la pedalata", 800, 533),
    _m4g_2025(8, "Partita del torneo di calcio a 5: una giocatrice calcia il pallone", 800, 533),
    _m4g_2025(9, "Ciclisti con le bici da corsa radunati al villaggio dell'evento", 800, 533),
    _m4g_2025(10, "Volontarie e volontari distribuiscono cibo sotto il gazebo", 800, 533),
    _m4g_2025(11, "Gazebo con bandiere palestinesi e partecipanti nel cortile dell'Arci Olmi", 800, 533),
    _m4g_2025(13, "Un'organizzatrice sorride e brinda con due signore al bar dell'evento", 800, 533),
    _m4g_2025(15, "Due giocatori si contendono il pallone sul campo in cemento", 800, 533),
    _m4g_2025(16, "Foto di gruppo degli ospiti con le kefiah, sorridenti e con il segno della vittoria", 800, 519),
    _m4g_2025(23, "Due ciclisti sorridenti in posa con le loro bici al ritrovo", 800, 640),
    _m4g_2025(20, "Il pubblico seduto sul prato ascolta il talk del pomeriggio", 535, 800),
    _m4g_2025(4, "Ciclisti in partenza nel parcheggio con il sole basso del mattino", 640, 800),
    _m4g_2025(6, "Cicliste con le bici chiacchierano al ritrovo, tra le bandiere", 600, 800),
    _m4g_2025(12, "Partita di calcio a 5 al coperto in una tensostruttura", 800, 533),
    _m4g_2025(14, "Partecipanti seduti a terra a chiacchierare sotto la tensostruttura", 800, 533),
    _m4g_2025(17, "Una giocatrice con la maglia arancione numero 9 in campo", 800, 533),
    _m4g_2025(18, "Tre ospiti con le kefiah posano davanti alla bandiera palestinese", 535, 800),
    _m4g_2025(26, "Un partecipante sorridente mostra il braccialetto con i colori della Palestina", 535, 800),
    _m4g_2025(27, "Tre cicliste pedalano affiancate su una strada sterrata tra i campi", 535, 800),
    _m4g_2025(2, "Il gruppo di ciclisti controluce in fondo a una strada di campagna", 640, 800),
    _m4g_2025(25, "Fila di ciclisti in arrivo su una strada di campagna", 535, 800),
    _m4g_2025(29, "Ciclisti in lontananza su una strada tra i campi nella foschia", 535, 800),
]

# Selezione breve per la sezione Move for Gaza in home
M4G_HOME_IMAGES: list[SiteImage] = [M4G_2025_IMAGES[i] for i in (4, 3, 5, 10)]

# Gli album locali mostrati in /galleria quando Drive non è configurato
LOCAL_ALBUMS: list[dict[str, object]] = [
    {
        "title": "Move for Gaza 2025",
        "description": "La prima edizione: bici, corsa, calcio e un pomeriggio insieme all'Arci Olmi.",
        "images": M4G_2025_IMAGES,
        "link": "/m4g",
        "link_label": "Scopri Move for Gaza",
    },
    {
        "title": "Dal nostro Instagram",
        "description": "Le grafiche dell'annuncio di Move4Gaza 2026.",
        "images": INSTAGRAM_IMAGES,
        "link": INSTAGRAM_M4G_POST_URL,
        "link_label": "Guarda il post su Instagram",
    },
]

# Attività e discipline mostrate in home
ACTIVITIES: list[dict[str, str]] = [
    {
        "icon": "bike",
        "title": "Bici: strada, gravel e MTB",
        "text": "Uscite di gruppo da Milano verso laghi, colli e passi alpini, "
        "con andature diverse e nessuno lasciato indietro.",
    },
    {
        "icon": "run",
        "title": "Corsa e trail",
        "text": "Allenamenti in città e nei parchi, gare su strada e sentieri, "
        "staffette e giornate in montagna.",
    },
    {
        "icon": "book",
        "title": "Cultura e solidarietà",
        "text": "Talk, proiezioni, raccolte fondi ed eventi come Move for Gaza: "
        "lo sport come strumento di comunità.",
    },
]

# Foto «di bici» usate come copertina degli eventi senza cover_image_url
EVENT_FALLBACK_IMAGES: list[SiteImage] = [
    img for img in M4G_2025_IMAGES if img.src.endswith(("-01.webp", "-03.webp", "-27.webp", "-23.webp", "-09.webp", "-04.webp"))
]
