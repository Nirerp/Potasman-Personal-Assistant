import { expect, test } from "vitest";
import { turnUsage } from "./turnUsage";

const call = { stage: "model.call", meta: { cost_microusd: 5000 } };
const record = {
	stage: "model.usage",
	meta: { prompt_tokens: 100, completion_tokens: 30, cost_microusd: 123 },
};
test("count only recorded usage across calls and retries", () => {
	expect(turnUsage([call, record, call, record])).toEqual({
		records: 2,
		incomplete: false,
		input: 200,
		output: 60,
		microUsd: 246,
	});
});
test("missing or partial usage differs from zero", () => {
	expect(turnUsage([]).microUsd).toBeNull();
	expect(turnUsage([call, call, record]).incomplete).toBe(true);
	expect(
		turnUsage([record, { stage: "model.usage", meta: {} }]).input,
	).toBeNull();
	expect(
		turnUsage([{ stage: "model.usage", meta: { cost_microusd: 0 } }]).microUsd,
	).toBe(0);
});
