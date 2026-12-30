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

test("walk through the synthetic dashboard", async ({page}, testInfo) => {
  test.skip(!process.env.DEMO_IMAGES, "Opt-in documentation capture");
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width: 1360, height: 850});
  await page.emulateMedia({reducedMotion: "reduce"});
  await page.goto("/");
  const event = page.locator(".events button").first();
  await event.waitFor();
  await page.evaluate(() => document.fonts.ready);
  const frame = async (step: number, title: string) => {
    // Keep captions outside the app, including when a modal is open.
    await page.evaluate(({step,title}) => {
      let caption = document.getElementById("demo-caption");
      if (!caption) {
        caption = document.createElement("div");
        caption.id = "demo-caption";
        caption.style.cssText = "position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#10232a;border:1px solid #4ccab6;color:white;padding:13px 24px;font:600 22px system-ui;border-radius:14px;z-index:2147483647;pointer-events:none;white-space:nowrap";
        document.body.append(caption);
      }
      const badge = document.createElement("span");
      badge.style.cssText = "color:#78f4db;margin-right:20px";
      badge.textContent = step+" / 4";
      caption.replaceChildren(badge,title);
    }, {step,title});
    await page.mouse.move(0,0);
    await page.screenshot({path:testInfo.outputPath("step"+step+".png"),animations:"disabled"});
  };
  await frame(1,"Check how your assistant is running");
  await event.click();
  await expect(page.getByText(/Trace waterfall/)).toBeVisible();
  await frame(2,"See where a request spent its time");
  await page.keyboard.press("Escape");
  await page.locator("aside").getByText("Spending").click();
  const groceries = page.getByText("Groceries",{exact:true});
  await expect(groceries).toBeVisible();
  await groceries.evaluate(el => el.scrollIntoView({block: "center", behavior: "instant"}));
  await frame(3,"Explore spending by category");
  await groceries.click();
  await expect(page.locator(".entry").first()).toContainText("Groceries");
  await frame(4,"Review the purchases behind the total");
});
