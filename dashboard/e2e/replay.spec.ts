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
  await expect(page.getByText("Recorded replay.")).toBeVisible();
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
