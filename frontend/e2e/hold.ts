import type { Page } from "@playwright/test";

/** Holds the server's reply to one kind of request back until it is let go. */
export async function hold(page: Page, url: RegExp) {
  let release = () => {};
  const gate = new Promise<void>((r) => (release = r));
  const reply = page.waitForResponse((r) => url.test(r.url()));
  reply.catch(() => null); // reported where it is waited for
  await page.route(
    url,
    async (route) => {
      const response = await route.fetch();
      await gate;
      await route.fulfill({ response });
    },
    { times: 1 },
  );
  // The browser may still be turning interception on, and a request sent in that moment slips through unseen.
  await page.evaluate(() => fetch("/api/health").then((r) => r.text()));
  return async () => {
    release();
    await (await reply).finished();
    await page.waitForLoadState("networkidle");
  };
}
