/**
 * Pedalare insieme nei Percorsi: parte pura (attese fra le chiamate, movimento degli altri soci).
 * Tempi in secondi e distanze in metri sul percorso, salvo dove il nome dice millisecondi.
 */

export const SEND_EVERY_MS = 3000;
export const MAX_WAIT_MS = 30_000;
export const TIMEOUT_MS = 6000;
export const MAX_DRAWN = 12;
export const DRAW_M = 400;
/** Senza notizie per tanto così un socio sparisce (come la scadenza sul server). */
export const STALE_S = 15;
/** Per quanto si prosegue a velocità costante senza notizie. */
const COAST_S = 10;
/** Oltre questo errore non si insegue: si ricompare al posto giusto. */
const SNAP_M = 80;

/** Millisecondi fra una chiamata e l'altra: 3 s, poi sempre più radi fino a 30 s se non risponde. */
export function nextDelay(failures) {
  return failures <= 0 ? SEND_EVERY_MS : Math.min(MAX_WAIT_MS, SEND_EVERY_MS * 2 ** Math.min(failures, 4));
}

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const finite = (v, fallback = 0) => (Number.isFinite(v) ? v : fallback);

function anchorOf(sample, now) {
  const speed = clamp(finite(sample.speedMs), 0, 30);
  const age = clamp(finite(sample.ageS), 0, STALE_S);
  return { m: Math.max(0, finite(sample.positionM)) + speed * age, v: speed, at: now };
}

/** @returns {{ pos: number, speed: number, anchor: { m: number, v: number, at: number } }} */
export function startTrack(sample, now) {
  const anchor = anchorOf(sample, now);
  return { pos: anchor.m, speed: anchor.v, anchor };
}

export function feedTrack(track, sample, now) {
  track.anchor = anchorOf(sample, now);
}

/**
 * Avanza alla velocità ricevuta correggendo dolcemente, senza mai tornare indietro.
 * Torna `true` se l'errore era troppo grande e la posizione è saltata.
 */
export function stepTrack(track, now, dt) {
  const { m, v, at } = track.anchor;
  const since = Math.max(0, now - at);
  const goal = m + v * Math.min(COAST_S, since);
  const error = goal - track.pos;
  if (Math.abs(error) > SNAP_M) {
    track.pos = goal;
    track.speed = v;
    return true;
  }
  const want = clamp((since < COAST_S ? v : 0) + error * 0.5, 0, v + 6);
  track.speed += (want - track.speed) * Math.min(1, dt * 3);
  track.pos += track.speed * dt;
  return false;
}

/** Aggiorna l'elenco dei soci con una risposta del server: chi non c'è più va in dissolvenza. */
export function syncRoster(roster, list, now) {
  const seen = new Set();
  for (const sample of Array.isArray(list) ? list : []) {
    if (!sample || sample.id == null || !Number.isFinite(sample.positionM)) continue;
    const id = String(sample.id);
    seen.add(id);
    const known = roster.get(id);
    const name = String(sample.name ?? "Socio").slice(0, 24);
    const jersey = String(sample.jersey ?? "");
    if (known) {
      Object.assign(known, { name, jersey, seenAt: now, gone: false });
      feedTrack(known.track, sample, now);
    } else {
      roster.set(id, { id, name, jersey, track: startTrack(sample, now), opacity: 0, seenAt: now, gone: false });
    }
  }
  for (const [id, member] of roster) if (!seen.has(id)) member.gone = true;
}

export function stepRoster(roster, now, dt) {
  for (const [id, member] of roster) {
    const leaving = member.gone || now - member.seenAt > STALE_S;
    if (stepTrack(member.track, now, dt)) member.opacity = 0;
    member.opacity = clamp(member.opacity + (leaving ? -dt : dt), 0, 1);
    if (leaving && member.opacity === 0) roster.delete(id);
  }
}

/** I più vicini a `meM`, al massimo `max` ed entro `within` metri. */
export function nearest(roster, meM, max = MAX_DRAWN, within = DRAW_M) {
  return [...roster.values()]
    .filter((r) => Math.abs(r.track.pos - meM) <= within)
    .sort((a, b) => Math.abs(a.track.pos - meM) - Math.abs(b.track.pos - meM))
    .slice(0, max);
}

/** "+35 m" = davanti, "−1,2 km" = dietro. */
export function formatGap(meters) {
  const m = Math.abs(meters);
  const sign = Math.round(meters) < 0 ? "−" : "+";
  return m < 950 ? `${sign}${Math.round(m)} m` : `${sign}${(m / 1000).toFixed(1).replace(".", ",")} km`;
}
