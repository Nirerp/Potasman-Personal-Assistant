import { test, expect } from "@playwright/test";
test("private workspace", async ({ page }) => {
	await page.goto("/");
	await expect(page.getByText("Potasman", { exact: true }).first()).toBeVisible();
});

test("inspect traces and drill into spending", async ({ page }) => {
	await page.goto("/");
	await page.locator(".events button").first().click();
	await expect(page.getByText(/Trace waterfall/)).toBeVisible();
	await page.keyboard.press("Escape");
	await page.locator("aside").getByText("Spending").click();
	await page.getByText("Groceries", { exact: true }).click();
	await expect(
		page.getByRole("heading", { name: "Transactions" }),
	).toBeVisible();
	await expect(page.locator(".entry").first()).toContainText("Groceries");
});
test("phone navigation, privacy and pause", async ({ page }) => {
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto("/?paused");
	await expect(page.getByText(/Assistant paused/)).toBeVisible();
	await expect(page.locator("body")).not.toContainText("₪");
	await page.locator(".mobile").getByText("Spending").click();
	await expect(page.locator("body")).toContainText("₪");
	await page.locator(".mobile").getByText("Reports").click();
	await expect(page.getByText("Generate PDF")).toBeDisabled();
	await expect(page.locator(".input-note")).toContainText("No PDF is saved or sent");
	await page.locator(".mobile").getByText("More").click();
	await page.getByRole("dialog").getByText("Statements").click();
	await expect(page.getByText("Preview statement")).toBeDisabled();
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
		390,
	);
});

test("navigate all workspaces with no browser exceptions", async ({ page }) => {
	const errors: string[] = [];
	page.on("pageerror", (e) => errors.push(e.message));
	await page.goto("/");
	for (const name of [
		"Live logs",
		"Traces",
		"AI usage",
		"Incidents",
		"Infrastructure",
		"Spending",
		"Transactions",
		"Merchants",
		"Statements",
		"Reports",
		"Settings",
	]) {
		await page.locator("aside").getByText(name, { exact: true }).click();
		await expect(
			page.getByRole("heading", { name, exact: true }).first(),
		).toBeVisible();
		await expect(page.getByText("Loading workspace…")).toHaveCount(0);
	}
	expect(errors).toEqual([]);
});

test("inspect a conversation and its verification failure", async ({
	page,
}) => {
	await page.goto("/");
	await page.locator("aside").getByText("Conversations").click();
	await expect(page.locator("body")).not.toContainText("אילו הצגות");
	await page.locator(".threadRow").first().click();
	await expect(page.locator(".messages")).toContainText("אילו הצגות");
	const trace = page.locator(".traceBody");
	await expect(trace.locator(".turnSummary")).toContainText("אילו הצגות");
	await expect(trace.locator(".turnSummary")).toContainText("מצאתי הצגה");
	await expect(trace.locator(".turnMetrics")).toContainText("$0.0025");
	await expect(trace.locator(".stepDetails")).toHaveCount(0);
	await trace.getByText("Full JSON").click();
	const full = JSON.parse(await trace.locator("pre").innerText());
	expect(full.steps[0].output).toEqual({});
	expect(full.steps.at(-1).output.text).toEqual(full.answers[0]);
	expect(full.usage.input).toBe(760);
	expect(full.question).toContain("אילו הצגות");
	await trace.getByText("Overview").click();
	await page
		.locator(".stepList button")
		.filter({ hasText: "search.grounding" })
		.first()
		.click();
	await page.getByRole("button", { name: "Output", exact: true }).click();
	await expect(page.locator(".traceBody pre")).toContainText(
		"SEARCH_NO_SOURCES",
	);
	await trace.getByText("Full JSON").click();
	await page.locator(".messages .traceLink").first().click();
	await expect(trace.locator(".turnSummary")).toContainText("באיזו עיר");
	await expect(trace.locator(".stepDetails")).toHaveCount(0);
	await expect(trace.locator(".turnMetrics")).toContainText("—");
	await page.locator("aside").getByText("Settings").click();
	await expect(page.getByText("Delete all history")).toBeDisabled();
});
test("conversation phone drill-down and return", async ({ page }) => {
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto("/");
	await page.locator(".mobile").getByText("More").click();
	await page.getByRole("dialog").getByText("Conversations").click();
	await page.locator(".threadRow").first().click();
	await page.locator(".messages .traceLink").last().click();
	await expect(page.locator(".turnSummary")).toContainText("מצאתי הצגה");
	await expect(page.getByText("Execution waterfall")).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
		390,
	);
	await page.locator(".showTrace .historyBack").last().click();
	await page.getByRole("button", { name: "All conversations" }).click();
	await expect(page.locator(".threadRow").first()).toBeVisible();
});
test("household access and consent filtering", async ({ page }) => {
	await page.goto("/");
	await page.locator("aside").getByText("Members").click();
	await expect(page.getByText("Household access")).toBeVisible();
	await page.locator("aside").getByText("Conversations").click();
	const who = page.getByLabel("History for");
	await expect(who.locator("option")).toHaveCount(2);
	await who.selectOption({ index: 1 });
	await page.locator(".threadRow").first().click();
	await expect(page.getByLabel("Delete conversation")).toHaveCount(0);
	await expect(page.locator(".threadGrid")).toBeVisible();
});
