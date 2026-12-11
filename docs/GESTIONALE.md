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

- Password con PBKDF2-SHA256; blocco dopo 8 tentativi sbagliati in 15 minuti (per IP e login).
- Token CSRF su ogni modulo (`await ctx.form()` lo verifica).
- Cambiare password chiude le altre sessioni aperte.
- Documenti dei soci scaricabili solo con il permesso `soci.sensitive`.
- Registro attività: chi ha creato, modificato, eliminato, esportato o inviato cosa.

## Limiti noti

- Il sito pubblico (tesseramento online, area tesserati, pagine eventi) esiste solo per Amaro.
  Le altre società usano il gestionale; un sito pubblico per società è un passo successivo.
- `acsi`, `m4g`, `lupo` e le email automatiche del tesseramento usano configurazione
  globale (variabili d'ambiente) pensata per Amaro. Le tabelle M4G (`bar_orders`,
  `m4g_registrations`) non hanno `organization_id`: sono solo di Amaro.
- SQLite su un solo disco: va bene per poche società; con molte società conviene Postgres
  (il codice usa solo SQLAlchemy, gli `ALTER` di avvio sono compatibili).
