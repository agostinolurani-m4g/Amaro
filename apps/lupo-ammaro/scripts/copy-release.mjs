import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");
const releasesDir = path.join(root, "server", "releases");

function listInstallers(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((name) => /^(WattLab|Lupo Ammaro|Amaro Lab)_/.test(name) && /\.(exe|msi)$/i.test(name))
    .map((name) => path.join(dir, name));
}

function bundleDirs() {
  const dirs = [];
  const pushBundle = (targetRoot) => {
    for (const profile of ["release", "debug"]) {
      dirs.push(path.join(targetRoot, profile, "bundle"));
    }
  };

  pushBundle(path.join(root, "src-tauri", "target"));

  if (process.env.CARGO_TARGET_DIR) {
    pushBundle(process.env.CARGO_TARGET_DIR);
  }

  const sandboxRoot = path.join(os.tmpdir(), "cursor-sandbox-cache");
  if (fs.existsSync(sandboxRoot)) {
    for (const entry of fs.readdirSync(sandboxRoot)) {
      pushBundle(path.join(sandboxRoot, entry, "cargo-target"));
    }
  }

  return dirs;
}

function findInstaller() {
  const files = [];
  for (const bundleRoot of bundleDirs()) {
    for (const subdir of ["nsis", "msi"]) {
      files.push(...listInstallers(path.join(bundleRoot, subdir)));
    }
  }

  if (files.length === 0) return null;
  files.sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs);
  return files[0];
}

const source = findInstaller();
if (!source) {
  console.error("Installer non trovato. Esegui prima: npm run tauri:build:clean");
  process.exit(1);
}

if (!fs.existsSync(releasesDir)) {
  fs.mkdirSync(releasesDir, { recursive: true });
}

// Il sito e gli installer distribuiti cercano "WattLab_*": il bundle Tauri si chiama "Amaro Lab_*"
// (prima "Lupo Ammaro_*"). Il socio lo scarica come "Amaro-Lab_*" (lo rinomina il sito).
const target = path.join(releasesDir, path.basename(source).replace(/^(Lupo Ammaro|Amaro Lab)_/, "WattLab_"));
fs.copyFileSync(source, target);
console.log(`Copiato installer in ${target}`);
