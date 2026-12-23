// Record the guided demo from the live app. Run it with `npm run record`.
//
// It starts the real engine on freshly seeded data and makes, in one go:
//   public-replay/replay.json   every API response the demo needs, for the static replay build
//   ../docs/media/guided-demo.* a video of the demo playing by itself, and a GIF of it
//   ../docs/media/*.png         screenshots
// The video formats need ffmpeg, on the PATH or named by FFMPEG. Nothing is edited afterwards. The timings on screen are the ones measured in that run.
import { spawn, execFileSync } from "node:child_process";
import { mkdirSync, renameSync, writeFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const python = process.env.TM_PYTHON ?? "../.venv/bin/python";
const MEDIA = "../docs/media";
mkdirSync(MEDIA, { recursive: true });
mkdirSync("public-replay", { recursive: true });

async function withServer(port, use) {
  const server = spawn("node", ["scripts/serve-fresh.mjs", python, String(port)], { stdio: "ignore" });
  try {
    const base = `http://127.0.0.1:${port}`;
    for (let i = 0; ; i++) {
      const up = await fetch(`${base}/api/datasets`).then((r) => r.ok, () => false);
      if (up) break;
      if (i > 240) throw new Error("the engine did not start");
      await new Promise((r) => setTimeout(r, 500));
    }
    return await use(base);
  } finally {
    server.kill();
  }
}

const demoOf = (page) => page.getByRole("complementary", { name: "Guided demo" });

/** Step through the demo, opening every tab at every step, and keep each response. */
async function recordResponses(browser, base) {
  const phases = [{}];
  const pending = [];
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    if (request.method() === "POST" && url.pathname.endsWith("/events")) phases.push({});
    const phase = phases.length - 1;
    const key = `${request.method()} ${url.pathname}${url.search}`;
    pending.push(
      (async () => {
        const response = await request.response();
        if (!response?.ok()) throw new Error(`${key} answered ${response?.status()}`);
        phases[phase][key] = await response.json();
      })(),
    );
  });
  await page.goto(`${base}/?demo=1&play=0`);
  const demo = demoOf(page);
  for (let n = 1; n <= 8; n++) {
    await demo.getByText(`Step ${n} of 8`).waitFor();
    const next = demo.getByRole("button", { name: "Next" });
    if (n < 8) await page.waitForFunction(() => {
      const button = [...document.querySelectorAll(".demo button")].find((b) => b.textContent === "Next");
      return button && !button.disabled;
    });
    await page.waitForLoadState("networkidle");
    for (const name of ["Compare", "Trace a record", "Reports", "Engine"]) {
      await page.getByRole("navigation").getByRole("button", { name }).click();
      await page.waitForTimeout(200);
      await page.waitForLoadState("networkidle");
    }
    if (n < 8) await next.click();
  }
  await Promise.all(pending);
  await page.close();
  // Keep an answer once if the correction did not change it.
  for (let i = phases.length - 1; i > 0; i--) {
    for (const [key, value] of Object.entries(phases[i])) {
      if (JSON.stringify(phases[i - 1][key]) === JSON.stringify(value)) delete phases[i][key];
    }
  }
  const commit = execFileSync("git", ["rev-parse", "--short", "HEAD"]).toString().trim();
  const recording = { recorded_at: new Date().toISOString(), commit, phases };
  writeFileSync("public-replay/replay.json", JSON.stringify(recording));
  console.log(`replay.json: ${phases.map((p) => Object.keys(p).length).join(" + ")} responses`);
}

/** Let the demo play by itself and film it. */
async function film(browser, base) {
  const size = { width: 1280, height: 800 };
  const context = await browser.newContext({ viewport: size, recordVideo: { dir: MEDIA, size } });
  const page = await context.newPage();
  const started = Date.now();
  await page.goto(`${base}/?demo=1`);
  await demoOf(page).getByText("Step 8 of 8").waitFor({ timeout: 180_000 });
  await page.waitForTimeout(7000);
  const seconds = (Date.now() - started) / 1000;
  const video = page.video();
  await context.close();
  renameSync(await video.path(), `${MEDIA}/guided-demo.webm`);
  const ffmpeg = (...args) =>
    execFileSync(process.env.FFMPEG ?? "ffmpeg", ["-v", "error", "-y", "-i", `${MEDIA}/guided-demo.webm`, ...args]);
  try {
    ffmpeg("-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart", `${MEDIA}/guided-demo.mp4`);
    const palette = "split[a][b];[a]palettegen=max_colors=64:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle";
    ffmpeg("-vf", `fps=4,scale=960:-1:flags=lanczos,${palette}`, `${MEDIA}/guided-demo.gif`);
  } catch (error) {
    console.log(`Only the .webm was made. The other formats need ffmpeg: ${error.message}`);
  }
  console.log(`guided demo: ${seconds.toFixed(0)} seconds`);
}

async function screenshots(browser, base) {
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: 2 });
  const shoot = async (name, options) => {
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(600);
    await page.screenshot({ path: `${MEDIA}/${name}.png`, ...options });
  };
  await page.goto(base);
  await shoot("compare");
  await page.getByRole("region", { name: "Changed records" }).getByRole("button").nth(1).click();
  await shoot("trace", { fullPage: true });
  await page.getByRole("navigation").getByRole("button", { name: "Engine" }).click();
  await page.locator("#refresh table").waitFor();
  await page.waitForTimeout(600);
  await page.locator("#refresh").screenshot({ path: `${MEDIA}/refresh.png` });
  await page.close();
}

const browser = await chromium.launch();
try {
  // Each part changes or films its own copy of the demo, so they can run side by side.
  await Promise.all([
    withServer(8141, (base) => recordResponses(browser, base)),
    withServer(8142, (base) => film(browser, base)),
    withServer(8143, (base) => screenshots(browser, base)),
  ]);
} finally {
  await browser.close();
}
