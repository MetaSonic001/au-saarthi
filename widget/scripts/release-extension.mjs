// Builds the browser extension (same build as `npm run build:extension`) and packs it, with the judges' README,
// into <repo>/release/au-saarthi-extension.zip. extension/dist is not touched.
//   npm run release:extension            (from widget/)
import { mkdtempSync, readFileSync, readdirSync, rmSync, mkdirSync, writeFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { crc32, deflateRawSync } from "node:zlib";
import { build } from "vite";

const WIDGET = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = resolve(WIDGET, "..");
const README = join(ROOT, "extension", "JUDGES_README.txt");
const OUT_DIR = join(ROOT, "release");
const ZIP = join(OUT_DIR, "au-saarthi-extension.zip");

const stage = mkdtempSync(join(tmpdir(), "saarthi-ext-"));
try {
  // 1. Build into a temporary folder.
  await build({ root: WIDGET, configFile: join(WIDGET, "vite.extension.config.ts"), logLevel: "warn", build: { outDir: stage, emptyOutDir: true } });

  // 2. Check the build before packing it.
  const manifest = JSON.parse(readFileSync(join(stage, "manifest.json"), "utf8"));
  for (const f of ["content.js", "background.js", "popup.html", "popup.js"]) statSync(join(stage, f));
  const api = /DEFAULT_API\s*=\s*"([^"]+)"/.exec(readFileSync(join(stage, "background.js"), "utf8"))?.[1] ?? "(not found)";
  if (/127\.0\.0\.1|localhost/.test(api)) throw new Error(`The extension points at ${api}. Judges need the deployed server: fix DEFAULT_API first.`);

  // 3. Zip: the extension files at the top level (unzip, then "Load unpacked" that folder) plus README.txt.
  const files = [];
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const p = join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (!e.name.endsWith(".map")) files.push([relative(stage, p).split("\\").join("/"), readFileSync(p)]);
    }
  };
  walk(stage);
  files.unshift(["README.txt", readFileSync(README)]);
  mkdirSync(OUT_DIR, { recursive: true });
  writeFileSync(ZIP, zip(files));

  console.log(`\nAU Saarthi extension v${manifest.version} → ${relative(ROOT, ZIP)} (${(statSync(ZIP).size / 1024).toFixed(0)} KB)`);
  console.log(`Server it talks to: ${api}`);
  for (const [name, data] of files) console.log(`  ${name.padEnd(22)} ${(data.length / 1024).toFixed(1).padStart(7)} KB`);
} finally {
  rmSync(stage, { recursive: true, force: true });
}

// Minimal ZIP writer (deflate, UTF-8 names), so no extra dependency is needed.
function zip(entries) {
  const now = new Date();
  const time = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
  const date = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
  const locals = [];
  const central = [];
  let offset = 0;
  for (const [name, data] of entries) {
    const nameBuf = Buffer.from(name, "utf8");
    const comp = deflateRawSync(data, { level: 9 });
    const crc = crc32(data);
    const head = Buffer.alloc(30);
    head.writeUInt32LE(0x04034b50, 0);
    head.writeUInt16LE(20, 4);
    head.writeUInt16LE(0x0800, 6); // UTF-8 names
    head.writeUInt16LE(8, 8); // deflate
    head.writeUInt16LE(time, 10);
    head.writeUInt16LE(date, 12);
    head.writeUInt32LE(crc, 14);
    head.writeUInt32LE(comp.length, 18);
    head.writeUInt32LE(data.length, 22);
    head.writeUInt16LE(nameBuf.length, 26);
    locals.push(head, nameBuf, comp);
    const cen = Buffer.alloc(46);
    cen.writeUInt32LE(0x02014b50, 0);
    cen.writeUInt16LE(20, 4);
    cen.writeUInt16LE(20, 6);
    cen.writeUInt16LE(0x0800, 8);
    cen.writeUInt16LE(8, 10);
    cen.writeUInt16LE(time, 12);
    cen.writeUInt16LE(date, 14);
    cen.writeUInt32LE(crc, 16);
    cen.writeUInt32LE(comp.length, 20);
    cen.writeUInt32LE(data.length, 24);
    cen.writeUInt16LE(nameBuf.length, 28);
    cen.writeUInt32LE(offset, 42);
    central.push(cen, nameBuf);
    offset += head.length + nameBuf.length + comp.length;
  }
  const cenBuf = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(cenBuf.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cenBuf, end]);
}
