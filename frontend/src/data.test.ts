import { afterEach, expect, test, vi } from "vitest";
import { request } from "./data";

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
