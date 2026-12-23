import { expect, type Page } from "@playwright/test";

export const answer = (page: Page, side: "then" | "now") => page.getByTestId(`answer-${side}`);

/** Fails the test on any console error or uncaught exception. Call before goto. */
export function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  return errors;
}

export async function openPage(page: Page, query = "") {
  await page.goto(`/${query}`);
  await expect(page.getByRole("heading", { name: "Bitemporal Engine" })).toBeVisible();
  await page.waitForLoadState("networkidle");
}

/** "14.5%, 25 rejected of 172 decided" as numbers. */
export async function counts(page: Page, side: "then" | "now") {
  const text = (await answer(page, side).innerText()).replaceAll(",", "");
  const found = /(\d+) rejected of (\d+) decided/.exec(text);
  if (!found) throw new Error(`no counts in: ${text}`);
  return { rejected: Number(found[1]), decided: Number(found[2]) };
}

/** Walk the demo with the Next button and check its central claim. */
export async function walkDemo(page: Page) {
  const demo = page.getByRole("complementary", { name: "Guided demo" });
  const next = demo.getByRole("button", { name: "Next" });
  const at = async (n: number) => {
    await expect(demo.getByText(`Step ${n} of 8`)).toBeVisible();
    if (n < 8) await expect(next).toBeEnabled();
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("alert")).toHaveCount(0);
  };
  await at(1);
  await expect(page.getByText("Both answers are the same.")).toBeVisible();
  const original = await counts(page, "then");
  expect(await counts(page, "now")).toEqual(original);

  await next.click();
  await at(2);
  await expect(page.getByText(/^Restated by/)).toBeVisible();
  await next.click();
  await at(3);
  await expect(page.getByText(/equals now, exactly/)).toBeVisible();
  const beforeCorrection = await counts(page, "now");
  expect(beforeCorrection).not.toEqual(original);

  await next.click();
  await at(4);
  await expect(page.getByRole("region", { name: "Event timeline" })).toBeVisible();
  await next.click();
  await at(5);
  await expect(page.getByText(/^✓?Stored the retraction/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Event timeline" })).toContainText("Retracted");
  await next.click();
  await at(6);
  await expect
    .poll(() => counts(page, "now"))
    .toEqual({ rejected: beforeCorrection.rejected - 1, decided: beforeCorrection.decided - 1 });
  expect(await counts(page, "then")).toEqual(original);
  await expect(answer(page, "now")).toContainText(
    `${beforeCorrection.rejected} of ${beforeCorrection.decided}`,
  );
  const now = await counts(page, "now");
  const points = (now.rejected / now.decided - original.rejected / original.decided) * 100;
  await expect(page.locator(".verdict")).toContainText(`${points.toFixed(2)} points`);
  await next.click();
  await at(7);
  await expect(page.getByText("The maintained views and the recomputed ones are identical.")).toBeVisible();
  await next.click();
  await at(8);
  await expect(page.getByRole("region", { name: "Refresh benchmark results" })).toBeVisible();
}
