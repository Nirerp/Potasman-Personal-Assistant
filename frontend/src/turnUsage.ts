type UsageStep = { stage: string; meta: Record<string, unknown> };

export function turnUsage(steps: UsageStep[]) {
	const usage = steps.filter((s) => s.stage === "model.usage");
	const calls = steps.filter(
		(s) =>
			s.stage === "model.call" &&
			!["MODEL_DISABLED", "TOOL_LIMIT", "MODEL_BUDGET_EXHAUSTED"].includes(
				String(s.meta.error_code),
			),
	);
	function sum(key: string) {
		if (!usage.length) return null;
		let total = 0;
		for (const s of usage) {
			const n = s.meta[key];
			if (typeof n !== "number" || !Number.isSafeInteger(n) || n < 0)
				return null;
			total += n;
		}
		return total;
	}
	return {
		records: usage.length,
		incomplete: calls.length > usage.length,
		input: sum("prompt_tokens"),
		output: sum("completion_tokens"),
		microUsd: sum("cost_microusd"),
	};
}
