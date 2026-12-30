import test from "node:test";
import assert from "node:assert/strict";
import { mergeChat } from "./chatMerge.mjs";

const m = (role, content, at) => (at ? { role, content, at } : { role, content });

test("sincronizzare due volte la stessa chat non duplica i messaggi", () => {
  const chat = [m("user", "vecchio"), m("user", "ciao", "2026-12-30T10:00:00.000Z"), m("assistant", "ehi", "2026-12-30T10:00:00.001Z")];
  assert.deepEqual(mergeChat(chat, chat), chat);
  assert.deepEqual(mergeChat(mergeChat(chat, chat), chat), chat);
});

test("messaggi di due dispositivi in ordine di tempo, vince la risposta completa", () => {
  const a = [m("user", "uno", "2026-12-30T10:00:00.000Z"), m("assistant", "Ris", "2026-12-30T10:00:00.001Z")];
  const b = [m("assistant", "Risposta", "2026-12-30T10:00:00.001Z"), m("user", "prima", "2026-12-30T09:00:00.000Z")];
  assert.deepEqual(mergeChat(a, b).map((x) => x.content), ["prima", "uno", "Risposta"]);
});

test("Pulisci vale su tutti i dispositivi e non tocca i messaggi dopo", () => {
  const mark = { role: "assistant", content: "", at: "2026-12-30T11:00:00.000Z", cleared: true };
  const old = [m("user", "senza ora"), m("user", "uno", "2026-12-30T10:00:00.000Z"), m("user", "dopo", "2026-12-30T12:00:00.000Z")];
  assert.deepEqual(mergeChat([mark], old), [mark, old[2]]);
  assert.deepEqual(mergeChat(old, [mark]), [mark, old[2]]);
});

test("al massimo 30 elementi, segnaposto compreso", () => {
  const mark = { role: "assistant", content: "", at: "2026-12-30T00:00:00.000Z", cleared: true };
  const many = Array.from({ length: 40 }, (_, i) => m("user", `n${i}`, `2026-12-30T10:00:${String(i).padStart(2, "0")}.000Z`));
  const out = mergeChat([mark], many);
  assert.equal(out.length, 30);
  assert.equal(out[0], mark);
  assert.equal(out[29].content, "n39");
});
