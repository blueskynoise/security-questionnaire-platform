import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";

// Runs only against a demo deployment: SQP_E2E_ENVIRONMENT=demo npx playwright test e2e/demo.spec.ts
test.skip(process.env.SQP_E2E_ENVIRONMENT !== "demo", "requires a demo deployment");

type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];

test("demo deployment shows the synthetic-data banner everywhere and no production notice", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: process.env.SQP_SCREENSHOTS ? 2 : 1 });
  const page = await context.newPage();
  await page.goto("/");
  const banner = page.getByRole("note", { name: "Synthetic demonstration" });
  await expect(banner).toHaveText(/SYNTHETIC DEMONSTRATION DATA/);
  await expect(page.getByText("Not yet approved for real data")).toHaveCount(0);
  await page.getByLabel("Workspace name").fill("SynthCo demo");
  await page.getByLabel("Your name").fill("Demo Operator");
  await page.getByLabel("Your email").fill("operator@synthco.example");
  await page.getByLabel("Password", { exact: true }).fill("demo deployment passphrase");
  await page.getByLabel("Confirm password").fill("demo deployment passphrase");
  await page.getByLabel("Setup token").fill("e2e-setup-token-not-a-secret-0123");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(banner).toBeVisible();
  await expect(page.getByRole("note", { name: "Production readiness" })).toHaveCount(0);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    await page.waitForTimeout(250); // let the 120 ms color transitions settle before measuring contrast
    const r = await new AxeBuilder({ page: page as unknown as AxePage }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(r.violations.map((v) => v.id)).toEqual([]);
    if (process.env.SQP_SCREENSHOTS) {
      mkdirSync(process.env.SQP_SCREENSHOTS, { recursive: true });
      await page.screenshot({ path: `${process.env.SQP_SCREENSHOTS}/demo-overview-${theme}.png` });
    }
  }
  await context.close();
});
