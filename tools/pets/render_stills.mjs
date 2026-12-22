// Render every companion in every expression from the 3D engine (app/static/pet3d) to transparent PNGs.
// Thumbnails across Quilt (sign-up cards, panel header, assessments) are these stills, so they always match the live pet.
//
//   QUILT_URL=http://127.0.0.1:8765 node tools/pets/render_stills.mjs [outDir]
// Needs a running Quilt server and playwright-core (npm install --prefix tools/pets). Uses Chrome, or CHROME_PATH.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = (process.env.QUILT_URL || "http://127.0.0.1:8765") + "/static/pet3d/pet.html";
const OUT = process.argv[2] || "var/pet-renders";
const SPECIES = { cat: "cat", dog: "puppy", rabbit: "bunny", bot: "robot", owl: "owl", panda: "panda" };
// Quilt expression -> engine mood, and when to take the picture (ms after the mood starts)
const EXPR = {
  happy: ["happy", 1500], wave: ["wave", 1300], think: ["think", 2300], study: ["study", 1800],
  celebrate: ["dance", 1900], love: ["love", 1900], eat: ["eat", 1500], hungry: ["hungry", 1600],
  sleep: ["sleep", 2600], sad: ["sad", 1800], cry: ["cry", 2600], sick: ["sick", 2000],
};

const launch = process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" };
const browser = await chromium.launch({ ...launch, args: ["--use-angle=metal", "--enable-gpu"] });
const page = await browser.newPage({ viewport: { width: 520, height: 520 }, deviceScaleFactor: 1 });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
for (const [id, pet] of Object.entries(SPECIES)) {
  fs.mkdirSync(path.join(OUT, id), { recursive: true });
  for (const [expr, [mood, wait]] of Object.entries(EXPR)) {
    await page.goto(`${BASE}?mode=still&pet=${pet}&mood=${mood}&fit=3.6`);
    await page.waitForTimeout(700 + wait);
    await page.screenshot({ path: path.join(OUT, id, expr + ".png"), omitBackground: true });
  }
  console.log("rendered", id);
}
await browser.close();
if (errors.length) { console.error(errors.join("\n")); process.exit(1); }
