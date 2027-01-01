import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

// Branding journey with a made-up company: upload a logo, take the color from it, preview both modes, save, and
// check that the app and the sign-in page wear it. Runs last because the other journeys expect the default look.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const SHOTS = process.env.SQP_SCREENSHOTS;
const LOGO = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 40"><path d="M2 38 20 4l18 34z" fill="#e4572e"/><path d="M50 8h140v24H50z" fill="#1b1b1e"/></svg>`;
const SYMBOL = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><path d="M2 38 20 4l18 34z" fill="#e4572e"/></svg>`;
const svg = (name: string, body: string) => ({ name, mimeType: "image/svg+xml", buffer: Buffer.from(body) });
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];
let page: Page;

async function bothThemes(p: Page, label: string) {
  for (const theme of ["light", "dark"] as const) {
    await p.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    await p.waitForTimeout(250);
    const results = await new AxeBuilder({ page: p as unknown as AxePage }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    const summary = results.violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
    expect(summary, `axe violations on ${label} (${theme})`).toEqual([]);
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await p.screenshot({ path: `${SHOTS}/branding-${label.replace(/\W+/g, "-")}-${theme}.png` });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

const token = (p: Page, name: string) => p.evaluate((n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), name);

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
  page = await context.newPage();
});
test.afterAll(async () => {
  await page.context().close();
});

test("sign in (or set up a fresh workspace)", async () => {
  await page.goto("/");
  const setup = page.getByRole("heading", { name: "Set up your workspace" });
  const login = page.getByRole("button", { name: "Sign in" });
  await expect(setup.or(login)).toBeVisible();
  if (await setup.isVisible()) {
    await page.getByLabel("Setup token").fill("e2e-setup-token-not-a-secret-0123");
    await page.getByLabel("Workspace name").fill("E2E Workspace");
    await page.getByLabel("Your name").fill(ADMIN.name);
    await page.getByLabel("Your email").fill(ADMIN.email);
    await page.getByLabel("Password", { exact: true }).fill(ADMIN.password);
    await page.getByLabel("Confirm password").fill(ADMIN.password);
    await page.getByRole("button", { name: "Create workspace" }).click();
  } else {
    await page.getByLabel("Email").fill(ADMIN.email);
    await page.getByLabel("Password").fill(ADMIN.password);
    await login.click();
  }
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
});

test("the editor suggests the logo's color and warns when a logo can't be seen", async () => {
  await page.goto("/settings/branding");
  await page.getByLabel("File: Logo on light backgrounds").setInputFiles(svg("logo.svg", LOGO));
  await expect(page.getByText(/Hard to see here/)).toHaveCount(1);
  await page.getByLabel("Recolor for the other background").check();
  await expect(page.getByText(/Hard to see here/)).toHaveCount(0);
  await page.getByLabel("File: Symbol on light backgrounds").setInputFiles(svg("symbol.svg", SYMBOL));
  await page.getByRole("button", { name: "#e4572e" }).click();
  await expect(page.getByLabel("Light mode brand color", { exact: true })).toHaveValue("#e4572e");
  await expect(page.getByText(/hard to read as text/).first()).toBeVisible();
  await bothThemes(page, "editor");
});

test("nothing changes for anyone until it's saved, and leaving asks first", async () => {
  expect(await token(page, "--sqp-brand")).not.toBe("#e4572e");
  await page.getByRole("link", { name: "People" }).click();
  await expect(page.getByRole("dialog", { name: "Leave without saving?" })).toBeVisible();
  await page.getByRole("button", { name: "Keep editing" }).click();
  await expect(page.getByLabel("Light mode brand color", { exact: true })).toHaveValue("#e4572e");
});

test("saving applies everywhere at once", async () => {
  await page.getByText("Always dark", { exact: true }).click();
  await page.getByText("Manrope", { exact: true }).click();
  await page.getByText("Round", { exact: true }).click();
  await page.getByLabel("Product name").fill("Trust desk");
  await page.getByLabel("Sign-in message").fill("Security answers, in one place.");
  await page.getByRole("button", { name: "Save branding" }).click();
  await expect(page.getByText(/Branding saved/)).toBeVisible();
  await expect.poll(() => token(page, "--sqp-brand")).toBe("#e4572e");
  await page.goto("/");
  await expect(page).toHaveTitle(/Trust desk/);
  await expect(page.getByRole("img", { name: "E2E Workspace" }).first()).toBeVisible();
  expect(await token(page, "--radius-lg")).toBe("20px");
  await bothThemes(page, "overview");
});

test("a brand-colored sidebar stays readable", async () => {
  await page.goto("/settings/branding");
  await page.getByText("Brand color", { exact: true }).click();
  await expect(page.getByText(/disappears into the sidebar/).first()).toBeVisible();
  await page.getByRole("button", { name: "Save branding" }).click();
  await expect.poll(() => token(page, "--sqp-nav-bg")).toBe("#e4572e");
  await page.goto("/questionnaires");
  await bothThemes(page, "questionnaires");
});

test("the mode can be fixed for everyone", async () => {
  await page.goto("/settings/branding");
  await page.getByRole("radiogroup", { name: "Default mode" }).getByText("Dark", { exact: true }).click();
  await page.getByLabel("Let people switch").uncheck();
  await page.getByRole("button", { name: "Save branding" }).click();
  await expect(page.getByText(/Branding saved/)).toBeVisible();
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: /Account menu/ }).click();
  await expect(page.getByRole("menuitem", { name: "Sign out" })).toBeVisible();
  await expect(page.getByText("Match system")).toHaveCount(0);
  await page.keyboard.press("Escape");
});

test("the sign-in page is branded before anyone signs in", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
  const guest = await context.newPage();
  await guest.goto("/");
  await expect(guest.getByText("Security answers, in one place.")).toBeVisible();
  await expect(guest.getByRole("img", { name: "E2E Workspace" })).toBeVisible();
  await expect(guest.locator("html")).toHaveAttribute("data-theme", "dark");
  const icon = await guest.request.get("/api/branding/icon");
  expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  await bothThemes(guest, "sign-in");
  await context.close();
});

test("going back to the default look", async () => {
  await page.goto("/settings/branding");
  await page.getByRole("button", { name: "Start from the default" }).click();
  await page.getByRole("button", { name: "Save branding" }).click();
  await expect.poll(() => token(page, "--sqp-brand")).not.toBe("#e4572e");
  await expect(page.getByRole("button", { name: "Start from the default" })).toHaveCount(0);
});
