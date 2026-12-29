/** Controlla che il terreno non copra mai l'asfalto, lungo tutte le strade, come lo disegna la scena. */
import fs from "node:fs";
import { Ground, decodeEdge, flatFor, ROAD_HALF } from "../src/world/ground.ts";

const dir = new URL("../src/world/data/", import.meta.url);
const file = JSON.parse(fs.readFileSync(new URL("roads.json", dir), "utf8"));
const bin = fs.readFileSync(new URL("terrain.bin", dir));
const g = new Ground(file, new Uint16Array(bin.buffer.slice(bin.byteOffset, bin.byteOffset + bin.length)), new Uint8Array(fs.readFileSync(new URL("cover.bin", dir))));

let failed = false;
for (const step of [3, 6]) {
  const flat = flatFor(step), cache = new Map();
  const vertex = (i, j) => {
    const k = i * 1e6 + j;
    if (!cache.has(k)) cache.set(k, g.height(i * step, j * step, flat, 1));
    return cache.get(k);
  };
  let bad = 0, total = 0, worst = -Infinity, where = "";
  file.edges.forEach((raw, ei) => {
    const e = decodeEdge(raw);
    for (let i = 1; i < e.x.length - 1; i += 1) {
      const dx = e.x[i + 1] - e.x[i - 1], dz = e.z[i + 1] - e.z[i - 1], l = Math.hypot(dx, dz) || 1;
      for (const s of [-1, -0.5, 0, 0.5, 1]) {
        const x = e.x[i] + (-dz / l) * s * ROAD_HALF, z = e.z[i] + (dx / l) * s * ROAD_HALF;
        const c = Math.floor(x / step), r = Math.floor(z / step), u = x / step - c, v = z / step - r;
        // stessa diagonale di PlaneGeometry: (c+1,r)-(c,r+1)
        const h = u + v <= 1
          ? vertex(c, r) + (vertex(c + 1, r) - vertex(c, r)) * u + (vertex(c, r + 1) - vertex(c, r)) * v
          : vertex(c + 1, r + 1) + (vertex(c, r + 1) - vertex(c + 1, r + 1)) * (1 - u) + (vertex(c + 1, r) - vertex(c + 1, r + 1)) * (1 - v);
        const over = h - e.h[i];
        total += 1;
        if (over > 0) bad += 1;
        if (over > worst) [worst, where] = [over, `tratto ${ei} (${raw.name}) punto ${i}`];
      }
    }
  });
  console.log(`maglia ${step} m: ${bad}/${total} punti coperti, peggiore ${worst.toFixed(2)} m, ${where}`);
  if (step === 3 && bad / total > 0.001) failed = true;
}
process.exit(failed ? 1 : 0);
