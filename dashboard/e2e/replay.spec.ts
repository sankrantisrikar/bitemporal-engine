import { existsSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { openPage, walkDemo, watchErrors } from "./helpers";

test.beforeAll(() => {
  if (!existsSync("dist-replay/index.html")) {
    throw new Error("There is no replay build. Run npm run build:replay first.");
  }
});

test("the recorded replay runs the whole demo without a server", async ({ page }) => {
  const errors = watchErrors(page);
  const calls: string[] = [];
  page.on("request", (r) => new URL(r.url()).pathname.startsWith("/api") && calls.push(r.url()));
  await openPage(page);
  await expect(page.locator(".notice").getByText("Recorded replay.")).toBeVisible();
  await walkDemo(page);

  // Going back and starting over must also stay inside the recording.
  const demo = page.getByRole("complementary", { name: "Guided demo" });
  for (let n = 7; n >= 1; n--) {
    await demo.getByRole("button", { name: "Back" }).click();
    await expect(demo.getByText(`Step ${n} of 8`)).toBeVisible();
    await expect(demo.getByRole("button", { name: "Next" })).toBeEnabled();
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("alert")).toHaveCount(0);
  }
  expect(errors).toEqual([]);
  expect(calls).toEqual([]);
});

for (const [name, viewport] of [
  ["desktop", { width: 1366, height: 768 }],
  ["phone", { width: 390, height: 844 }],
] as const) {
  test(`the replay opens at the top and says it is recorded, on a ${name}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await openPage(page);
    const demo = page.getByRole("complementary", { name: "Guided demo" });
    await expect(demo.getByRole("button", { name: "Next" })).toBeEnabled();
    await page.waitForTimeout(1_200); // longer than the demo waits before it scrolls
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
    await expect(page.getByRole("heading", { name: "Bitemporal Engine" })).toBeInViewport();
    await expect(page.locator(".notice")).toBeInViewport({ ratio: 1 });

    // Further down the page the panel still says so, and no text claims to act live.
    for (let n = 2; n <= 7; n++) {
      await demo.getByRole("button", { name: "Next" }).click();
      await expect(demo.getByText(`Recorded replay. Step ${n} of 8`)).toBeInViewport();
      await expect(demo.getByRole("button", { name: "Next" })).toBeEnabled();
      await expect(page.locator("body")).not.toContainText(/writes a real|this machine's log|just now/);
    }
  });
}

test("every tab opens at every step of the replay", async ({ page }) => {
  await openPage(page);
  const demo = page.getByRole("complementary", { name: "Guided demo" });
  for (let n = 1; n <= 8; n++) {
    await expect(demo.getByText(`Step ${n} of 8`)).toBeVisible();
    if (n < 8) await expect(demo.getByRole("button", { name: "Next" })).toBeEnabled();
    for (const name of ["Compare", "Trace a record", "Reports", "Engine"]) {
      await page.getByRole("navigation").getByRole("button", { name }).click();
      await page.waitForTimeout(250);
      await expect(page.getByRole("alert"), `${name} at step ${n}`).toHaveCount(0);
    }
    if (n < 8) await demo.getByRole("button", { name: "Next" }).click();
  }
});
