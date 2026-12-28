import type { Filters, Snapshot } from "./data";
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();
const stages = [
	"attachment",
	"chat",
	"report",
	"purchase",
	"chat",
	"statement",
	"chat",
	"attachment",
];
export const waterfall = () =>
	[
		"request",
		"task.enqueue",
		"worker.process",
		"attachment.download",
		"spreadsheet.parse",
		"chart.render",
		"telegram.message",
	].map((stage, i) => ({
		time: ago([4, 3.9, 3.6, 3.4, 2.5, 1.8, 1][i]),
		stage,
		duration_ms: [250, 110, 3150, 770, 560, 680, 480][i],
		span: i + 1,
		parent: i > 2 ? 3 : 0,
	}));
export function demo(page: string, f: Filters, hours: number): Snapshot {
	const paused = location.search.includes("paused");
	const volume = [
		12, 18, 15, 21, 20, 36, 26, 28, 17, 22, 40, 32, 52, 36, 42, 30, 25, 36, 31,
		58, 42, 47, 38, 50,
	];
	const events = Array.from({ length: 64 }, (_, i) => ({
		time: ago(24 + i * 127),
		stage: stages[i % 8],
		outcome: i % 11 === 3 ? "failed" : i % 9 === 2 ? "retry" : "ok",
		duration_ms: 140 + (i % 7) * 218,
		trace: (5543 + i).toString(16).padStart(32, "a"),
		operation_id: (782 + i).toString(16).padStart(32, "b"),
		revision: "financial-worker-demo",
		error_code: i % 11 === 3 ? "MODEL_TIMEOUT" : undefined,
		count: (i % 5) + 1,
	})).filter(
		(e) =>
			(!f.stage || f.stage === e.stage) &&
			(!f.outcome || f.outcome === e.outcome) &&
			(!f.search || e.trace.includes(f.search)) &&
			(page !== "Incidents" || e.error_code),
	);
	const categories = ["Groceries", "Fuel", "Education", "Dining", "Clothing"];
	const transactions = Array.from({ length: 36 }, (_, i) => ({
		merchant: ["פייסל", "Paz", "גן ילדים", "Café Noa", "Studio"][i % 5],
		category: categories[i % 5],
		date: ago(i * 24000).slice(0, 10),
		billing: ago(i * 24000).slice(0, 10),
		amount: i === 3 ? -5800 : 1350 + i * 673,
		currency: "ILS",
		source: i % 2 ? "isracard" : "leumi",
		state: i % 3 ? "confirmed" : "provisional",
		remaining: 0,
	}));
	const amounts = Object.fromEntries(
		categories.map((c) => [
			c,
			transactions
				.filter((t) => t.category === c)
				.reduce((a, t) => a + t.amount, 0),
		]),
	);
	const selected = transactions.filter(
		(t) =>
			(!f.category || t.category === f.category) &&
			(!f.source || t.source === f.source) &&
			(!f.state || t.state === f.state) &&
			t.merchant.includes(f.merchant) &&
			t.merchant.toLowerCase().includes(f.search.toLowerCase()),
	);
	return {
		timestamp: ago(0),
		paused,
		partial: false,
		services: ["API", "Worker", "Portal", "Cloud Tasks", "Scheduler"].map(
			(name, i) => ({
				name,
				state: paused && i !== 2 ? "paused" : "healthy",
				detail: ["Ready", "Ready", "Ready", "0 queued", "Every 15 min"][i],
			}),
		),
		events: events.slice(f.page * 25, f.page * 25 + 25),
		volume: volume.map((x) => Math.round((x * hours) / 24)),
		failures: volume.map((_, i) => (i % 5 === 2 ? 2 : 0)),
		operations: ((volume.reduce((a, b) => a + b) * hours) / 24) | 0,
		success: 99.4,
		p95: 842,
		cost: 1.28,
		calls: 124,
		tokens: 58340,
		searches: 34,
		budget: 32,
		skills: { conversation: 74, "financial-analysis": 32, "web-research": 18 },
		models: { "gemini-3.5-flash-lite": 124 },
		intents: { chat: 88, analyze_attachment: 25 },
		fallbacks: 3,
		transactions: selected.slice(f.page * 25, f.page * 25 + 25),
		trend: volume.map((x) => x * 500),
		summary: {
			total: Object.values(amounts).reduce((a, b) => a + b),
			income: 1200000,
			remaining: 120000,
			refunds: 5800,
			previous: 504300,
			pending: 12,
			flags: 0,
			complete: false,
			count: 36,
			amounts,
			merchants: categories.map((c, i) => ({
				name: transactions[i].merchant,
				amount: amounts[c],
				count: transactions.filter((t) => t.category === c).length,
			})),
		},
		statements: [{ period: "2026-10", provider: "isracard", verified: true }],
		reports: [
			{ id: "demo", period: "2026-10", title: "Monthly spending · October" },
		],
		more:
			(page === "Transactions" ? selected : events).length > (f.page + 1) * 25,
	};
}
