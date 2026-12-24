# Gestionale V2 (`/gestionale`)

Gestionale per società sportive (ASD/SSD/APS): soci e tesseramento, certificati medici,
libro soci, eventi e iscrizioni, uscite, prima nota e rendiconto, comunicazioni email,
contenuti del sito, utenti con ruoli. Pensato per **più società sulla stessa installazione**:
Amaro è la società n. 1, le altre si aggiungono dalla pagina *Piattaforma*.

Sostituisce il vecchio pannello sqladmin, che resta su `/admin` solo come "Database
(avanzato)" per il superadmin.

## Primo accesso

All'avvio, se ci sono `ADMIN_USERNAME` e `ADMIN_PASSWORD` nell'ambiente (Render), viene
creato un utente **superadmin** con quelle credenziali, amministratore di Amaro.
Si entra da `https://amarobici.it/gestionale/`.

- Le credenziali di `ADMIN_*` restano una **chiave di recupero**: se la password del
  superadmin viene cambiata e poi persa, il login con i valori dell'ambiente funziona
  ancora (e ripristina quella password).
- Gli altri utenti si creano da *Impostazioni → Utenti e ruoli*: ricevono una password
  temporanea, da cambiare al primo accesso.
- Da riga di comando (es. shell di Render):
  `python -m app.gestionale.cli crea-superadmin --login ... --password ...`

## Messa in produzione e backup

- Al primo avvio con il gestionale, **prima** di toccare lo schema, l'app copia il database
  accanto all'originale: `/data/amaro.db.pre-gestionale-<data-ora>.bak`. Lo fa solo se il DB
  non ha ancora le tabelle del gestionale; se lo spazio sul disco non basta lo scrive nei log
  (`Backup pre-gestionale NON fatto`) e prosegue (le modifiche aggiungono solo tabelle e colonne).
- Render tiene in più uno snapshot giornaliero del disco (Dashboard → Disks).
- Tornare indietro: deploy del commit precedente da Render, poi dalla shell
  `cp /data/amaro.db.pre-gestionale-<data-ora>.bak /data/amaro.db` e riavvio. I dati inseriti
  dopo il deploy andrebbero persi: farlo solo subito.
- `/admin` usa la stessa sessione del sito: il superadmin entrato nel gestionale ci entra
  direttamente (link *Database (avanzato)*); uscendo dal gestionale si esce anche da lì.

## Ruoli

| Ruolo | Può fare |
|---|---|
| Amministratore | tutto, compresi utenti e dati della società |
| Segreteria | soci, tesseramenti, documenti, eventi, comunicazioni, contenuti del sito |
| Tesoreria | contabilità completa; soci ed eventi in lettura |
| Tecnico / istruttore | eventi, uscite, contenuti; soci in lettura senza documenti né codice fiscale |
| Sola lettura | vede tutto (contabilità compresa), non modifica nulla — revisori, consiglieri |

Il **superadmin** della piattaforma ha tutti i permessi in tutte le società, crea nuove
società e decide quali funzioni hanno attive.

## Aggiungere un'altra società

1. Superadmin → *Piattaforma* → *Nuova società*: nome, slug, email, funzioni attive e
   primo amministratore (riceve una password temporanea da comunicargli).
2. L'amministratore della nuova società completa *Dati società* (denominazione, CF,
   sede, IBAN, logo, colore), aggiunge il suo staff e importa i soci da CSV
   (*Soci → Importa da CSV*, c'è un modello da scaricare).
3. Funzioni per società (le attiva il superadmin):
   - `sito`: foto, blog, merch e uscite pubblicate su un sito collegato (oggi solo amarobici.it);
   - `acsi`: tesseramento ACSI automatico (Excel + email ad ACSI). **Usa le caselle e i dati
     di Amaro**: non attivarlo per altre società finché non ha una configurazione sua;
   - `m4g`, `lupo`: Move for Gaza e Lupo Ammaro, specifici di Amaro.

## Come funziona l'isolamento tra società

- Ogni tabella "di una società" (soci, documenti, pagamenti, eventi, iscrizioni, foto,
  blog, uscite, merch, contabilità, comunicazioni, registro) ha `organization_id`
  (`TenantMixin` in `app/database.py`). Le tabelle che esistevano prima hanno ricevuto
  `organization_id = 1` (Amaro) al primo avvio.
- `app/gestionale/tenancy.py` aggiunge a **ogni** query ORM il filtro sulla società attiva
  e assegna la società alle righe nuove:
  - nel gestionale la società attiva è quella scelta dall'utente (tra quelle a cui ha accesso);
  - sul sito pubblico, nelle API e in `/admin` è quella del dominio (`hostnames` della
    società), di default Amaro.
- Fuori da una richiesta (thread in background, script) il filtro non c'è: chi scrive
  codice lì filtra da sé. L'invio automatico ad ACSI e gli avvisi di revisione dei
  certificati partono solo per società con la funzione `acsi`.
- Gli slug (eventi, articoli, album, merch) sono unici su tutta la tabella:
  `core.unique_slug` controlla tutte le società.

## Sicurezza

- Ritorno dal pagamento Nexi accettato solo con firma (MAC) valida; cookie di sessione solo
  HTTPS e HSTS con `PRODUCTION=1`; limite tentativi anche su login soci, reset password e `/admin`.
- Password con PBKDF2-SHA256 (anche quelle dei soci, convertite al primo login); blocco dopo 8 tentativi sbagliati in 15 minuti (per IP e login).
- Token CSRF su ogni modulo (`await ctx.form()` lo verifica).
- Cambiare password chiude le altre sessioni aperte.
- Documenti dei soci scaricabili solo con il permesso `soci.sensitive`.
- Registro attività: chi ha creato, modificato, eliminato, esportato o inviato cosa.

## Limiti noti

- Sito pubblico per altre società: testi, menu, pagine, logo e contatti sono per società, ma
  colori/grafica sono quelli di Amaro e i pagamenti online (tesseramento, eventi, merch) sono
  bloccati finché non esiste una configurazione Nexi per società. Le discipline del
  tesseramento sono fisse (ciclismo/atletica).
- `acsi`, `m4g`, `lupo` e le email automatiche del tesseramento usano configurazione
  globale (variabili d'ambiente) pensata per Amaro. Le tabelle M4G (`bar_orders`,
  `m4g_registrations`) non hanno `organization_id`: sono solo di Amaro.
- SQLite su un solo disco: va bene per poche società; con molte società conviene Postgres
  (il codice usa solo SQLAlchemy, gli `ALTER` di avvio sono compatibili).

## Sito pubblico modificabile (*Sito → Pagine e testi*)

Serve la funzione `sito` e il permesso sui contenuti (amministratore, segreteria, tecnico).
Quello che si salva va subito online; ogni modifica finisce nel registro attività.

- **Home**: frase e foto di apertura, i due pulsanti, fascia di avviso in cima a tutte le
  pagine, quali sezioni mostrare (calendario, blog, foto, merch) e i loro titoli.
- **Pagine**: pagine libere con l'editor del blog (`/pagine/<indirizzo>`), bozza/pubblicata,
  nel menu e/o nel piè di pagina. Pagine fisse: *Associazione* (`/associazione`) e
  *Informativa privacy* (`/privacy`): partono da un testo predefinito, «Ripristina» lo rimette.
- **Menu, contatti e social**: voci del menu, nome del sito, descrizione per Google,
  contatti e social nel piè di pagina (denominazione, sede e C.F. arrivano da *Dati società*).
- **Tesseramento**: testo introduttivo, apertura/chiusura del tesseramento online, quote per
  disciplina (solo amministratore; valgono per i pagamenti avviati da quel momento).

L'informativa privacy predefinita è una **bozza** costruita con i dati della società: va
riletta da chi risponde del trattamento. Il modulo di tesseramento chiede il consenso e ne
salva la data (`members.privacy_consent_at`).

Ogni società ha i suoi testi: il sito risponde con quelli della società del dominio
(`hostnames`). I pagamenti online restano attivi solo per la società n. 1 (un solo conto Nexi).

## Eventi: dal "facciamo una gita" ai pagamenti

**Creare un evento** (*Eventi → Nuovo evento*): modulo corto con nome, giorno, posto, foto,
quota, percorsi, pranzo, pacco gara, link al gruppo WhatsApp. Appena creato è sul sito e ci si può segnare.
*Modulo completo* resta per i casi particolari (certificati, tracce GPX, liberatorie, maglie).

Quando si paga lo decide l'evento:

- **Prima ci si segna, poi si paga** (`payment_mode = "dopo"`): chi si iscrive non paga niente e
  occupa il posto. Quando ci sono i numeri, in *Pagamenti* si scrive la quota definitiva e si
  tocca *Apri i pagamenti e scrivi a tutti*: ognuno riceve un'email con il suo link. Se la quota
  cambia si aggiorna solo per chi non ha ancora pagato.
- **Si paga subito** (`"online"`): come prima, con la carta (Nexi) o con i metodi scelti.
- **È gratis**.

**Metodi**: carta (Nexi, solo società n. 1, conferma automatica), PayPal, Satispay, bonifico,
contanti. PayPal, Satispay e IBAN si scrivono in *Dati società → Pagamenti degli eventi*.
PayPal, Satispay e bonifico **non** si confermano da soli: chi paga tocca *Ho pagato* e lo staff,
visto l'accredito, tocca *Arrivati* in *Pagamenti* (o corregge l'importo se è arrivato meno).
Ogni incasso è una riga di `registration_payments`: acconti, "ha pagato meno" e annullamenti
finiscono anche in prima nota, una riga per incasso.

**Info e foto**: ritrovo, programma, cosa portare, contatto, gruppo WhatsApp, foto. Da qui si copia
il messaggio da girare e si manda a chi è iscritto l'email con le info. Il **gruppo WhatsApp** si
crea a mano su WhatsApp e si incolla il link d'invito: lo vede solo chi si è segnato.

**Pagina personale** (`/eventi/<slug>/pass/<token>`, nessuna password): pagamento, info, QR, gruppo,
foto da mandare (le approva lo staff), link Strava. Chi perde il link lo riceve di nuovo via email
dalla pagina dell'evento. Se attivo, il giorno dell'evento ha i pulsanti **Parto!** e **Sono al
traguardo!**: la posizione del telefono serve solo a calcolare la distanza dal ritrovo (oltre
700 m compare allo staff) e non viene salvata. I tempi sono pubblici solo se lo staff lo decide.

**Lista staff** (*Lista staff* nella pagina evento, o `/gestionale/eventi/<id>/live/lista`): da
telefono, un tocco per segnare chi arriva, ritira il pacco, parte, mangia, torna; due tocchi per
annullare. Filtri per non arrivati, da pagare, pagato meno, percorso, pasti. Incasso con importo
modificabile. Ricerca per nome o pettorale, QR, iscrizione sul posto. Senza rete avvisa e permette
di riprovare. Il ruolo **Volontario** può usarla tutta, ma annulla solo gli incassi registrati da
sé e non conferma i pagamenti dichiarati (serve chi vede il conto: segreteria, tecnico, tesoreria).

Codice: `gestionale/routes_eventi_facili.py`, `routes_lista.py` + `lista_service.py` +
`static/gestionale/lista.js`, `eventi_pagamenti.py` (unico punto che scrive i pagamenti),
`eventi_messaggi.py` (testi e invii), `models_eventi.py`; sito: `app/eventi_public.py`.

## Giornata evento (iscrizioni su misura, postazioni, cibo online)

Pensata per eventi grandi (5° Giro d'Amaro), vale per qualsiasi evento. Tab
**Percorsi, pasti, Postazioni** nella pagina dell'evento.

- **Opzioni d'iscrizione** (*Giornata → Opzioni*): domande definite dallo staff, mostrate nel
  modulo pubblico. Tipi: una scelta (Percorso: Lungo/Corto), più scelte, quantità (Pasti:
  Pranzo x2, Cena x1). Per ogni scelta: prezzo, posti, sigla per i badge, "richiede
  certificato agonistico". Le opzioni "solo staff" non compaiono sul sito. Il pulsante
  *Parti dal modello Giro d'Amaro* crea percorso, pasti, maglia e le postazioni tipiche.
- **Postazioni** (*Giornata → Postazioni*): cosa si consegna o si registra (Arrivato, Pacco
  gara, Pranzo, Cena, Maglia, Partenza/Traguardo per il tempo). Una postazione può valere solo
  per chi ha certe scelte; la quantità dovuta segue le quantità scelte (3 pranzi = 3).
- **Pass**: ogni iscritto ha un QR personale (`/eventi/<slug>/pass/<token>`, link nel
  dettaglio iscrizione e nelle email). Lo staff lo scansiona con il telefono
  (*Postazioni*: fotocamera, lettore barcode o pettorale/nome) e consegna con un tap.
- **Cibo** (*Giornata → Prodotti*): prodotti con prezzo e scorta. Con "ordini online aperti"
  il pubblico compra da `/eventi/<slug>/cibo`, paga con Nexi e riceve un QR + codice di 5
  lettere; allo stand *Ritiro cibo* lo scansiona e consegna. *Cassa* vende sul posto
  (contanti/POS/omaggio). Gli ordini online sono segnati pagati **solo** con MAC Nexi valido
  e importo esatto (ritorno o notifica server-to-server `/nexi/notifica`).
- **Ruolo Volontario**: vede solo le postazioni (scanner, ritiro cibo, cassa), niente soci.
- Orari mostrati in ora italiana anche col server in UTC (`giornata_service.to_rome`).
- In produzione serve `APP_PUBLIC_URL=https://www.amarobici.it` perché QR e link nelle email
  puntino al dominio giusto.

Codice: `gestionale/models_giornata.py`, `giornata_service.py`, `routes_giornata.py`
(configurazione), `routes_giornata_live.py` (postazioni, API JSON), `app/giornata_public.py`
(modulo, pass, cibo), static `gestionale/live.js`, `scanner.js`, `vendor/jsQR.js`.
