import type { Turn } from "./history";
export function sample(params: Record<string, unknown>) {
	const names = [
		"web-research",
		"financial-analysis",
		"conversation",
		"pdf-generation",
		"spreadsheet-analysis",
		"merchant-research",
	];
	const items: Turn[] = names.map((name, i) => ({
		id: `turn${i}`,
		conversation: `thread${i}`,
		operation: "b".repeat(32),
		trace: "a".repeat(32),
		created: Date.now() / 1000 - 90 - i * 1070,
		kind: "chat",
		outcome: i === 0 ? "recovered" : i === 3 ? "degraded" : "ok",
		duration: i === 0 ? 6430 : 790 + i * 422,
		skills: [name],
		models: ["gemini-3.5-flash-lite"],
		tools: ["google.search", "model.call", "intent.resolve"],
		question: i
			? "Prepare a report"
			: "אילו הצגות ילדים יש בכפר סבא בסוף השבוע?",
		answers: [
			i
				? "Your sample report is ready."
				: "מצאתי הצגה אחת בשבת בשעה 11:00. זו דוגמה להמחשה בלבד.",
		],
		steps: [
			"telegram.input",
			"intent.resolve",
			"google.search",
			"model.call",
			"search.grounding",
			"google.search",
			"model.call",
			"search.grounding",
			"telegram.message",
		].map((stage, index) => ({
			stage,
			offset: [0, 6, 36, 38, 2810, 2820, 2826, 6160, 6170][index],
			duration: [5, 28, 0, 2772, 7, 0, 3334, 8, 260][index],
			attempt: 1,
			span: `demo${index}`,
			parent: "",
			input: { skill: name },
			output:
				index === 0
					? {}
					: index === 4
						? { error_code: "SEARCH_NO_SOURCES" }
						: { outcome: "ok" },
			meta: { outcome: index === 4 ? "fallback" : "ok" },
		})),
	}));
	for (const turn of items) {
		const steps = turn.steps ?? [];
		const first = steps[0];
		first.input = { text: turn.question };
		for (const call of steps.filter((s) => s.stage === "model.call")) {
			steps.splice(steps.indexOf(call) + 1, 0, {
				...call,
				stage: "model.usage",
				offset: call.offset + call.duration,
				duration: 0,
				span: `${call.span}usage`,
				input: {},
				output: {},
				meta: {
					prompt_tokens: 380,
					completion_tokens: 120,
					cost_microusd: 1250,
				},
			});
		}
		steps.push({
			...first,
			stage: "telegram.output",
			offset: turn.duration,
			duration: 0,
			span: "delivered",
			input: {},
			output: { text: turn.answers?.[0] },
		});
	}
	if (params.conversation) {
		const turn =
			items.find((t) => t.conversation === params.conversation) ?? items[0];
		return {
			items: [
				turn,
				{
					...turn,
					id: "earlier",
					steps: [],
					models: [],
					tools: [],
					skills: [],
					question: "יש אירועים לילדים?",
					answers: ["באיזו עיר לחפש?"],
					created: turn.created - 60,
				},
			],
			more: false,
			partial: false,
		};
	}
	return {
		items: items.filter(
			(i) =>
				(!params.outcome || i.outcome === params.outcome) &&
				(!params.text || i.question?.includes(String(params.text))),
		),
		more: false,
		partial: false,
	};
}
