import { buildPatch, buildTrees, Ground, type RoadsFile } from "./ground";

export type WorkerRequest =
  | { type: "init"; roads: RoadsFile; terrain: Uint16Array; cover: Uint8Array }
  | { type: "patch"; id: string; cx: number; cz: number; half: number; step: number; trees?: { radius: number; spacing: number } };

let ground: Ground | null = null;
const post = (message: unknown, transfer: Transferable[]) =>
  (self as unknown as { postMessage(m: unknown, t: Transferable[]): void }).postMessage(message, transfer);

self.onmessage = (event: MessageEvent<WorkerRequest>) => {
  const m = event.data;
  if (m.type === "init") {
    ground = new Ground(m.roads, m.terrain, m.cover);
    return;
  }
  if (!ground) return;
  const patch = buildPatch(ground, m.cx, m.cz, m.half, m.step);
  const trees = m.trees ? buildTrees(ground, m.cx, m.cz, m.trees.radius, m.trees.spacing) : undefined;
  const transfer: Transferable[] = [patch.position.buffer, patch.color.buffer];
  if (trees) transfer.push(trees.spruce.buffer, trees.larch.buffer);
  post({ id: m.id, patch, trees }, transfer);
};
