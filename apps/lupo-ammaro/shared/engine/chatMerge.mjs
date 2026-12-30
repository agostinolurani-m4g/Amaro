/**
 * Fusione della chat del coach fra dispositivi, senza doppioni (gemello: `merge_chat` in apps/web/app/wattlab_sync.py).
 * Ogni messaggio ha `at` (ISO); quelli vecchi, senza `at`, si riconoscono da ruolo e testo e vengono prima.
 * "Pulisci" lascia un segnaposto `{ cleared: true, at }`: tutto ciò che è fino a quell'ora sparisce ovunque.
 */
export const CHAT_LIMIT = 30;

const stamp = (m) => (typeof m.at === "string" ? m.at : "");

export function mergeChat(left, right) {
  const found = new Map();
  let mark = null;
  for (const m of [...(left ?? []), ...(right ?? [])]) {
    if (!m || typeof m !== "object") continue;
    if (m.cleared) {
      if (stamp(m) && (!mark || stamp(m) > stamp(mark))) mark = m;
      continue;
    }
    const text = String(m.content ?? "");
    const key = stamp(m) ? `${stamp(m)}|${m.role}` : `|${m.role}|${text}`;
    const prev = found.get(key);
    // la risposta che stava ancora arrivando perde contro quella completa
    if (!prev || text.length > String(prev.content ?? "").length) found.set(key, m);
  }
  const list = [...found.values()]
    .filter((m) => !mark || stamp(m) > stamp(mark))
    .sort((a, b) => (stamp(a) < stamp(b) ? -1 : stamp(a) > stamp(b) ? 1 : 0));
  return mark ? [mark, ...list.slice(-(CHAT_LIMIT - 1))] : list.slice(-CHAT_LIMIT);
}
