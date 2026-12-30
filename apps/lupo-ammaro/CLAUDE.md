# apps/lupo-ammaro — Amaro Lab (ex Lupo Ammaro, ex WattLab)

App di allenamento ciclismo per i tesserati: rulli smart via BLE (FTMS), workout ERG, calendario/piano, coach AI, classifica.
Nome pubblico **Amaro Lab**; nel codice restano `wattlab` (package, API `/api/wattlab/*`, installer `WattLab_*.exe`) — non rinominare.

Un unico frontend React gira in due modi (`src/lib/runtime.ts → isTauri()`):
- **Desktop Tauri**: BLE, registrazione sessione, FIT, storage locale via `invoke(...)` Rust.
- **Web mobile** (`/lupo/` su amarobici.it): niente BLE; storage browser (`browserStorage.ts`) + sync server.

## Struttura

| Path | Ruolo |
|---|---|
| `src/App.tsx` | Shell, auth, navigazione a stato `screen` (tipo `Screen` in `src/types.ts`: connect, live, summary, profile, workouts, calendar, today, leaderboard, coach, history, lab, gym, world, worldRide) |
| `src/pages/` | Una pagina per screen (`LiveRidePage`, `CalendarPage`/`MobileCalendarPage`, `CoachPage`, `LabPage`…) + `LoginPage`, `MembershipBlockedPage` |
| `src/components/` | Grafici (uPlot: `PowerChart`, `SessionSeriesChart`, `WorkoutProfileChart`, `ClimbProfileChart`, `CoachChart`; tema in `lib/chartTheme.ts`), `AppNav` + `NavIcon`, card coach |
| `src/hooks/` | `useBle` (Tauri BLE), `useCoach`, `useStrava`, `useStorage`, `useLeaderboard`, `useMobileShell` |
| `src/lib/` | Logica client: `amaroAuth` (login/fetch API), `syncClient`/`syncMerge` (sync bundle server), `*Store.ts` (persistenza), `coach*` (briefing, proposte, piano), `workoutEngine`, `trainingZones`, `sessionStats/Evaluation`, `climb*` (modello salite, dati in `src/data/climbs/*.json`) |
| `src/styles/` | `global.css`, `training.css`, `login.css` (CSS puro, niente framework) |
| `shared/engine/*.mjs` | Motore condiviso client+server: carico/PMC (`load`), fisiologia, planner, predictor, generatore workout, sport, date |
| `shared/knowledge/*.md` + `index.mjs` | Base di conoscenza allenamento (italiano) usata dal coach |
| `server/` | Express dev/backend locale: `index.mjs` (rotte `/api/wattlab/*` + `/health`), `auth.mjs` (JWT), `coach.mjs` (agente con tool), `coachTools.mjs`, `llm.mjs` (Ollama / Anthropic / OpenAI-compatibile), `strava*.mjs`, `syncStore.mjs`, `webSearch.mjs` |
| `src-tauri/src/` | Rust: `ble/` (scan, FTMS, controllo potenza), `session/` (recorder, `fit_writer`), `storage/` + `storage_commands.rs`, `strava/`, `commands.rs`; comandi registrati in `lib.rs` |
| `scripts/` | `build-web.mjs` (build → `../web/app/static/lupo`, base `/lupo/`), `run-tauri.mjs`, `dev-all.mjs`, `free-vite-port.mjs` (libera :1420 su Windows), `check-text.mjs`, `fetch-climb-profiles.mjs`, `copy-release.mjs` |

## Percorsi (mondo 3D)

Salite vere in scala 1:1 (Alta Valtellina e "Salite Amaro"), solo desktop: `lib/worldFlag.ts` + `VITE_WORLD=0` in `build-web.mjs` la tolgono dalla build `/lupo/`.
- Mappe: una cartella per zona in `src/world/data/<zona>/` (roads, places, terrain, cover), generate da `node scripts/bake-world.mjs [zona …]` (OSM + Terrain Tiles, cache in `.world-cache/`); non editare a mano. Dopo ogni modifica a mappa o `ground.ts`: `node scripts/check-world.mjs [zona …]` (il terreno non deve coprire l'asfalto).
- Percorsi e gruppi della pagina di scelta in `src/world/data.ts` (`ROUTE_GROUPS`); una zona senza tutti i file si nasconde.
- `src/world/ground.ts` è senza Three.js: lo usano scena, worker e controlli. `scene.ts` = motore, `road.ts` (anche le scritte sull'asfalto), `terrain.ts`, `scatter.ts` (alberi, case, erba), `rider.ts`, `camera.ts`.
- Incitamenti a schermo e sull'asfalto: `lib/worldCheers.ts`.
- Compagni e fantasma: `src/world/pack.ts` (compagni di `shared/engine/worldPack.mjs`, corsie, scia, attesa oltre 150 m, etichette). Record e maglie: `lib/worldProgress.ts`, salvati una sola volta per uscita da `WorldRidePage` (mai in "Prova senza rullo").
- Pedalare insieme: scelta "Fatti vedere dagli altri soci" spenta di default (`lib/worldTogether.ts`, chiamate `/api/wattlab/world/*`; spenta non si chiede né si manda niente). La strada condivisa è `route.path` e la posizione è in metri dall'inizio della strada, così chi fa solo il finale incontra chi la fa intera. Logica pura in `shared/engine/worldTogether.mjs`, soci in scena in `world/others.ts` (massimo 12, corsie insieme ai compagni). In `/world.html` c'è un server finto (`window.__soci`).
- Nel mondo un allenamento a blocchi di watt si segue in ERG (la pendenza non va al rullo); salite e pendenze no. La pedalata manda al registratore velocità, distanza e quota del mondo (`setVirtualState`, `null` all'uscita).
- Fisica in `shared/engine/worldPhysics.mjs`: la velocità viene dai watt, non dal rullo.
- Prova senza login né rullo: `npx vite --port 1431`, poi `/world.html` (con rullo, allenamento e record finti). In sviluppo, senza rullo vero, `window.__world.jumpTo(metri, secondi?)`.

## Sensori

`src-tauri/src/ble/sensors.rs`: fascia/orologio, cadenza, misuratore di potenza, con adattatore separato dal rullo. L'unione dei dati avviene nelle notifiche del rullo; i valori scadono dopo 5 s. Interfaccia: `components/SensorsPanel.tsx` nella pagina Rullo.

## File FIT

Due scrittori con la stessa struttura: `src-tauri/src/session/fit_writer.rs` (ultima sessione, "Salva .fit" di fine uscita e Strava) e `shared/engine/fitWriter.mjs` (Storico, `lib/fitExport.ts`; ora di inizio non salvata → mezzogiorno). Se si cambia il formato, rileggere il file con il lettore ufficiale `@garmin/fitsdk`.

## Palestra

Schede di forza/core con sessione guidata a tempo (screen `gym`, `pages/GymPage.tsx` + `components/GymPlayer.tsx`, disegnini in `components/ExerciseFigure.tsx`, catalogo e schede pronte in `lib/gymLibrary.ts`).
- Le schede stanno nel documento `gym_workouts` (`lib/gymStore.ts`, via `getDoc`/`saveDoc`) e nel sync come `gymWorkouts`; eliminazione morbida con `deleted: true`.
- Sul calendario una seduta è una `CalendarEntry` con `sport: "strength"` e `workoutId` = id della scheda: **niente campi nuovi** su `CalendarEntry`/`Workout`, il backend Rust scarta quelli che non conosce.
- Il coach le crea con lo strumento `crea_palestra` (artefatto `type: "gym"`).

## Coach

L'agente gira **nell'app** (`shared/coach/agent.mjs` + `tools.mjs`); il server fa solo da proxy verso Claude Haiku (`apps/web/app/wattlab_coach.py` in produzione, `server/coachProxy.mjs` in dev). Regola: numeri e limiti li calcola il motore, il modello spiega.
- Motore: `shared/engine/execution.mjs` (pianificato contro fatto, rilievi codificati), `limiters.mjs` (profilo di potenza e "dove lavorare"), `painRules.mjs` (dolore → sedute vietate, tetto d'intensità, invito al medico).
- Memoria: documento `coach_memory` (`lib/coachMemory.ts`: dolori, note, analisi delle uscite, riga del mattino), nel sync come `coachMemory`.
- `lib/coachCycle.ts`: all'apertura e dopo un sync Strava con uscite nuove commenta le uscite e scrive la riga del mattino (evento finestra `lupo:coach-cycle`). `lib/coachProposals.ts`: proposte con modifica pronta (dolore, prontezza, carico, seduta saltata, impegni).
- Zwift: `lib/zwoExport.ts` + comando Rust `save_zwo`; le uscite su strada hanno la "SCHEDA STRADA" nelle note della voce.
- Schede `shared/knowledge/*.md`: ogni scheda chiude con `Fonti:`; non aggiungere citazioni non verificate.
- Prove: `npm run test:engine` (motore) e `npm run coach:scenarios` (21 atleti finti, senza modello). `node scripts/coach-scenarios.mjs --live` chiama il modello vero e costa: chiedere prima.

## Design

Stesso stile di Amaro Explore: token in testa a `styles/global.css`, componenti in `styles/ui.css` e `components/ui/`, regole in `src/styles/README.md` (granata solo come firma, niente colori fissi nelle pagine). Tema chiaro/scuro in `lib/theme.ts`.
Banco di prova senza login né server: `npx vite --port 1431 --strictPort --host 127.0.0.1` e `/lab.html` (`?screen=…&theme=light&mobile=1&w=1280&h=800`), fuori dalla build.

## Comandi

```powershell
npm run dev          # libera :1420 e avvia vite (proxy /api → 127.0.0.1:8000)
npm run server:dev   # server Node su :8000 (coach AI)
npm run dev:all      # server Node + Tauri dev
npm run build        # tsc + vite build (dist/)
npm run build:web    # tsc --noEmit + build in apps/web/app/static/lupo  → COMMITTARE l'output
npm run tauri:build  # installer Windows
npm run check:text   # controlla testi/encoding
```
Nessun test dell'interfaccia: verificare con `npx tsc --noEmit`, `npm run test:engine`, `npm run coach:scenarios` e prova manuale.

## Note / gotcha

- LLM configurato da `server/.env` (`LLM_PROVIDER`, `LLM_MODEL`, `ANTHROPIC_API_KEY`…); default Ollama locale.
- Env frontend: `VITE_AMARO_API_URL`, `VITE_AMARO_DOWNLOAD_URL`. `.env` vale solo in sviluppo; ogni build prende gli indirizzi da `.env.production` (committato, `https://www.amarobici.it`), così un IP locale non finisce nell'installer.
- L'app desktop può chiamare solo gli indirizzi in `src-tauri/capabilities/default.json` (`http:default`): `amarobici.it` reindirizza a `www`, servono entrambi.
- Nomi: l'app è **Amaro Lab** (productName e titolo Tauri), l'app sorella è **Amaro Explore** (companion.amarobici.it), il mondo 3D nei testi è "Percorsi". `identifier` resta `com.agolu.wattlab`: lì stanno i dati.
- Cambiando `productName` l'installer NSIS non riconosce la vecchia installazione: `src-tauri/windows/hooks.nsh` toglie in silenzio "Lupo Ammaro" e "WattLab" (mai i dati). A un altro cambio di nome aggiungere lì quello vecchio. Bundle solo `nsis`.
- Icone: sorgente `public/icon.svg`, `npx tauri icon public/icon.svg`; se cambiano alzare `CACHE` in `public/sw.js`.
- Nuovo installer: alzare la versione in `package.json`, `src-tauri/tauri.conf.json` e `src-tauri/Cargo.toml` (il sito serve il file con la versione più alta).
- Testi UI in italiano; attenzione a mojibake (UTF-8) — usare `lib/textFix.ts` / `check:text`.
- Nuovo comando Rust: implementarlo e aggiungerlo a `generate_handler!` in `src-tauri/src/lib.rs`, più permessi in `src-tauri/capabilities/default.json` se serve.
