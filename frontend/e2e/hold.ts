import type { Page } from "@playwright/test";

/** Holds the server's reply to one kind of request back until it is let go. */
export async function hold(page: Page, url: RegExp) {
  let release = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let done = () => {};
  const finished = new Promise<void>((r) => (done = r));
  await page.route(
    url,
    async (route) => {
      const response = await route.fetch();
      await gate;
      await route.fulfill({ response });
      done();
    },
    { times: 1 },
  );
  return async () => {
    release();
    await finished;
    await page.waitForLoadState("networkidle");
  };
}
