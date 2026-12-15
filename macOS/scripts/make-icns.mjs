// Генерує build/icon.icns (macOS) із build/icon.png — без iconutil і без
// жодних залежностей: формат .icns — це заголовок + шматки «тип + PNG»,
// тож достатньо вкласти наявний PNG під його номінальний розмір.
// macOS сама масштабує відсутні розміри; electron-builder приймає такий файл.
//
//   node scripts/make-icns.mjs [icon.png] [icon.icns]
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = process.argv[2] ? path.resolve(process.argv[2]) : path.join(root, 'build', 'icon.png');
const dst = process.argv[3] ? path.resolve(process.argv[3]) : path.join(root, 'build', 'icon.icns');

const png = fs.readFileSync(src);
// IHDR: ширина/висота — big-endian за зсувами 16/20 протоколу PNG.
const w = png.readUInt32BE(16);
const h = png.readUInt32BE(20);
// Тип шматка ICNS за розміром PNG (ці самі entry вживає iconutil).
const TYPE_BY_SIZE = new Map([
  [1024, 'ic10'], // 1024x1024
  [512, 'ic09'],  // 512x512
  [256, 'ic08'],  // 256x256
  [128, 'ic07'],  // 128x128
]);
if (w !== h || !TYPE_BY_SIZE.has(w)) {
  throw new Error(`icon.png: очікується квадрат 128/256/512/1024, отримано ${w}x${h} (${src})`);
}
const type = TYPE_BY_SIZE.get(w);

function chunk(tag, data) {
  const head = Buffer.alloc(8);
  head.write(tag, 0, 'ascii');
  head.writeUInt32BE(data.length + 8, 4);
  return Buffer.concat([head, data]);
}

const chunks = [chunk(type, png)];
// Той самий PNG як retina-варіант для половини розміру (256pt@2x = 512px) —
// лише коли це саме відповідає розміру, інакше macOS відхилить entry.
if (w === 512) chunks.push(chunk('ic14', png)); // 256pt @2x
if (w === 1024) chunks.push(chunk('ic14', png)); // (512pt@2x теж 1024px)

const body = Buffer.concat(chunks);
const header = Buffer.alloc(8);
header.write('icns', 0, 'ascii');
header.writeUInt32BE(body.length + 8, 4);
fs.mkdirSync(path.dirname(dst), { recursive: true });
fs.writeFileSync(dst, Buffer.concat([header, body]));
console.log(`OK: ${dst} (${fs.statSync(dst).size} байт, PNG ${w}x${h}, entry ${type})`);
