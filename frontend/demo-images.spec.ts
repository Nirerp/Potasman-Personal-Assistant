import { expect, test } from "@playwright/test";
declare const process: { env: { DEMO_IMAGES?: string } };

test("render documentation with local synthetic data only", async ({ page }) => {
  test.skip(!process.env.DEMO_IMAGES, "Opt-in documentation capture");
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width: 1400, height: 880});
  await page.goto("/");
  await page.locator(".events button").first().waitFor();
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({path:"../docs/images/dashboard.png", animations:"disabled"});
  await page.locator("aside").getByText("Spending").click();
  await expect(page.getByText("Groceries",{exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  await expect(page.locator(".mobile")).toBeVisible();
  await page.screenshot({path:"../docs/images/spending.png", animations:"disabled"});
});
