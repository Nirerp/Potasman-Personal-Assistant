import { afterEach, expect, test, vi } from "vitest";
import { request, workspace } from "./data";

test("report delivery follows the serving environment", () => {
	expect(workspace("local").label).toBe("Local");
	expect(workspace("sandbox").reportNote).toContain("Telegram delivery is off");
	expect(workspace("local").reportNote).toContain("If Telegram is connected");
	expect(workspace("preview").reportNote).toContain("No PDF is saved or sent");
	expect(workspace("portal").reportNote).toContain("If Telegram is connected");
	expect(workspace().label).toBe("Workspace");
});

afterEach(() => vi.unstubAllGlobals());

test("distinguishes statement conflicts from stale confirmation errors", async () => {
	vi.stubGlobal("fetch", async () =>
		Response.json({ detail: "statement_conflict" }, { status: 409 }),
	);
	await expect(request("/v1/dashboard/preview")).rejects.toThrow(
		"statement_conflict",
	);
	await expect(request("/v1/dashboard/confirm")).rejects.toThrow("409");
});

test("a non-JSON conflict keeps its HTTP status", async () => {
	vi.stubGlobal("fetch", async () => new Response("not JSON", { status: 409 }));
	await expect(request("/v1/dashboard/preview")).rejects.toThrow("409");
});
