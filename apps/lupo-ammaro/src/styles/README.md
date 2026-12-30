# Stili di Amaro Lab

CSS puro. `global.css` = token + resto delle pagine; `ui.css` (importato da global) = componenti di base;
i file di pagina vengono dopo (li importa la pagina). Componenti React in `components/ui/` (`import { … } from "../components/ui"`).

## Regole
- **Mai colori fissi** in componenti e pagine (niente hex o `rgba`): solo `var(--…)` o `color-mix()` sui token.
- **Granata (`--brand`) solo firma**: logo, record, traguardi, maglia Amaro. Azioni e selezioni usano `--accent`.
- Una sola azione `btn--primary` per schermata. Poco testo.
- Niente sfumature né vetro. Numeri in colonna o dal vivo: classe `num` (tabellari).
- Telefono (≤ 720 px): bersagli da 44 px (già nei componenti). Testare chiaro e scuro.
- I CSS di pagina non devono ridefinire i componenti (`.btn`, `.card`…): se serve, selettore più specifico.

## Token
| Token | Uso |
|---|---|
| `--bg`, `--surface`, `--elev`, `--border` | sfondo, schede, rialzo, bordi |
| `--text`, `--muted`, `--faint` | testo, attenuato, tenue |
| `--accent` / `--accent-ink` / `--accent-dim` | azione (verde acqua), testo sopra, sfondo selezione |
| `--accent-2` (`-dim`) | secondo accento (viola) |
| `--ok`, `--warn`, `--danger` (`-dim`) | stati |
| `--brand` / `--brand-ink` / `--brand-dim` | granata piena, testo sopra, sfondo |
| `--brand-text` | granata come testo sullo sfondo (leggibile in entrambi i temi) |
| `--c-blue … --c-stone` | serie dei grafici, tipi di seduta, sport, zone |
| `--radius` (10) `--radius-sm` (8) `--shadow` `--backdrop` | forma |
| `--rail` `--tabbar` `--safe-bottom` | navigazione |

`--bg-0/1/2`, `--text-2`, `--surface-raised`, `--glass*`, `--shadow-lg/md` sono nomi vecchi (alias): non usarli nel codice nuovo.

## Componenti
| Cosa | React | Classi |
|---|---|---|
| Titolo pagina | `<PageHeader title="Calendario" sub="Luglio" actions={<button className="btn">…</button>} />` | `page` (`page--narrow`), `page-head` |
| Scheda | `<Card title="Impegni" actions={…} tone="accent">…</Card>` | `card`, `panel`, `card__head`, `card--accent`, `card--brand` |
| Pulsanti | — | `btn` (secondario), `btn--primary`, `btn--tonal`, `btn--ghost`, `btn--danger`, `btn--small`, `btn--large`, `btn--block`, `btn--active`, `icon-btn` |
| Chip | — | `chip`, `chip--on/--accent/--ok/--warn/--danger/--brand`, `chip-row`, `chip-toggle(--on)` |
| Tab sottolineate | `<Tabs label="Vista" items={[{id:"w",label:"Settimana"}]} value={v} onChange={setV} />` | `tabs`, `tab` + `aria-current="page"` |
| Segmenti | — | `<div className="seg"><button aria-pressed="true">Scuro</button></div>` |
| Campi | — | `<label className="field"><span>Email</span><input /></label>` (input, select, textarea già vestiti) |
| Interruttore | `<Switch checked={on} onChange={setOn} label="Potenza" hint="…" />` | `switch` |
| Elenco | — | `<ul className="list"><li className="list__item"><div className="list__main"><strong/><span className="list__sub"/></div><div className="list__side"/></li></ul>` |
| Metrica | `<Metric label="Potenza" value="210" unit="W" accent />` | `metric`, `metric--brand`, `metrics-grid` |
| Avviso | `<Alert tone="error|warn|ok|info">…</Alert>` | `alert alert--…` |
| Vuoto | `<EmptyState title="Niente" text="…"><button className="btn" /></EmptyState>` | `empty` |
| Caricamento | `<Skeleton rows={3} />` | `skeleton` |
| Tema | `<ThemeButton />`, `<ThemeSwitch />` | — |
| Logo | `<BrandMark />` | — |

## Tema e grafici
`lib/theme.ts`: `useTheme()` (effettivo), `useThemePref()`, `setThemePref("dark"|"light"|"auto")`; chiave `wattlab.theme`.
Canvas/uPlot: `chartTheme` e `resolveColor("var(--c-blue)")` da `lib/chartTheme.ts`, e `theme` nelle dipendenze dell'effetto che costruisce il grafico.

## Navigazione
`components/AppNav.tsx`: gruppi (Oggi, Pedala, Allenamenti, Calendario, Coach, Progressi, Profilo) con le schermate
`Screen`; `SectionTabs` disegna i tab del gruppo (lo fa `App.tsx`: le pagine non devono rifarli).

## Banco di prova
`npx vite --port 1431 --strictPort --host 127.0.0.1`, poi `http://127.0.0.1:1431/lab.html` (`src/dev/lab.tsx`, dati in `labData.ts`).

| Parametro | Effetto |
|---|---|
| `screen=` | `today` (default), `connect`, `live` (con `rullo=1`), `world`, `workouts`, `gym`, `calendar`, `history`, `coach`, `lab`, `leaderboard`, `profile`, `login`, `blocked` |
| `theme=` | `dark` (default), `light`, `auto` |
| `mobile=1` | cornice 390×844 (`h=` per l'altezza), app web senza Tauri |
| `w=1280` (`h=800`) | cornice desktop di quella misura, ridotta se la finestra è più piccola |
| `web=1` | app web (senza Tauri) a tutta finestra |
| `rullo=1` | rullo e fascia finti già collegati |
| `vuoto=1` | senza calendario, dolori e impegni |
