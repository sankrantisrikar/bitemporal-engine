import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { counts, openPage, walkDemo, watchErrors } from "./helpers";

const TABS = ["Compare", "Trace a record", "Reports", "Engine"];

for (const dataset of ["claims", "cards", "orders"]) {
  test(`the guided demo changes now and leaves then alone, for ${dataset}`, async ({ page }) => {
    const errors = watchErrors(page);
    await openPage(page, `?demo=1&play=0&dataset=${dataset}`);
    await walkDemo(page);
    expect(errors).toEqual([]);
  });
}

test("a correction sent from the form shows in the trace and the answer", async ({ page }) => {
  const errors = watchErrors(page);
  await openPage(page, "?dataset=orders");
  const then = await counts(page, "then");
  const rows = page.getByRole("region", { name: "Changed records" });
  await rows.getByRole("button").first().click();
  const timeline = page.getByRole("region", { name: "Event timeline" });
  await expect(timeline).toBeVisible();
  const before = await timeline.locator("tbody tr").count();

  await page.getByRole("combobox", { name: "Correction" }).selectOption("amend");
  await page.getByLabel("Correct date").fill("2025-09-01");
  await page.getByRole("button", { name: "Send correction" }).click();
  await expect(page.getByText(/Stored the correction of/)).toBeVisible();
  await expect(timeline.locator("tbody tr")).toHaveCount(before + 1);
  await expect(timeline.locator("tbody tr").last()).toContainText("Not arrived yet");
  await page.getByRole("button", { name: "Compare" }).click();
  await page.waitForLoadState("networkidle");
  expect(await counts(page, "then")).toEqual(then);
  expect(errors).toEqual([]);
});

test("then can never be moved after now", async ({ page }) => {
  await openPage(page, "?dataset=cards");
  const then = page.getByRole("slider", { name: "Known then" }).first();
  const now = page.getByRole("slider", { name: "Known now" }).first();
  await now.focus();
  for (let i = 0; i < 20; i++) await page.keyboard.press("PageDown");
  const floor = Number(await then.getAttribute("aria-valuenow"));
  expect(Number(await now.getAttribute("aria-valuenow"))).toBe(floor);
  await then.focus();
  await page.keyboard.press("ArrowUp");
  expect(Number(await then.getAttribute("aria-valuenow"))).toBe(floor);
  await page.keyboard.press("ArrowDown");
  expect(Number(await then.getAttribute("aria-valuenow"))).toBe(floor - 1);
});

test("dragging a line on the plane moves its clock", async ({ page }) => {
  await openPage(page, "?dataset=cards");
  const line = page.locator(".handle-x");
  const before = Number(await line.getAttribute("aria-valuenow"));
  const grip = await line.locator("circle").boundingBox();
  if (!grip) throw new Error("the as-of handle has no box");
  const [x, y] = [grip.x + grip.width / 2, grip.y + grip.height / 2];
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 100, y, { steps: 5 });
  await page.mouse.up();
  expect(Number(await line.getAttribute("aria-valuenow"))).toBeLessThan(before - 30);
});

for (const dataset of ["claims", "cards", "orders"]) {
  test(`every tab renders for ${dataset} with no errors`, async ({ page }) => {
    const errors = watchErrors(page);
    await openPage(page, `?dataset=${dataset}`);
    for (const name of TABS) {
      await page.getByRole("navigation").getByRole("button", { name }).click();
      await page.waitForLoadState("networkidle");
      await expect(page.locator(".panel").first()).toBeVisible();
    }
    expect(errors).toEqual([]);
  });
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`no accessibility violations in ${colorScheme} mode`, async ({ browser, baseURL }) => {
    const context = await browser.newContext({ colorScheme, baseURL });
    const page = await context.newPage();
    await openPage(page);
    for (const name of TABS) {
      if (name === "Trace a record") {
        await page.getByRole("region", { name: "Changed records" }).getByRole("button").first().click();
      } else {
        await page.getByRole("navigation").getByRole("button", { name }).click();
      }
      await page.waitForLoadState("networkidle");
      // Check the loaded page, not its placeholders.
      await expect(page.locator({ "Trace a record": ".timeline", Engine: ".tiles" }[name] ?? ".figure svg").first()).toBeVisible();
      const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
      expect(violations.map((v) => `${name}: ${v.id} ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
    }
    await context.close();
  });
}

test("a phone-sized screen has no sideways scroll", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await openPage(page);
  for (const name of TABS) {
    await page.getByRole("navigation").getByRole("button", { name }).click();
    await page.waitForLoadState("networkidle");
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(extra, name).toBeLessThanOrEqual(0);
  }
});

test("an unknown id and a dead server both say what to do", async ({ page }) => {
  await openPage(page, "?tab=trace");
  await page.getByLabel("Claim id").fill("E9999999");
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page.getByRole("alert")).toContainText("no event for 'E9999999' had arrived");
  await page.route("**/api/datasets", (r) => r.abort());
  await page.reload();
  await expect(page.getByRole("alert")).toContainText("make demo");
});
