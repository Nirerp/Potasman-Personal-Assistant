export type EventRow = {
	time: string;
	stage: string;
	outcome: string;
	operation_id?: string;
	trace?: string;
	duration_ms?: number;
	error_code?: string;
	revision?: string;
	status?: number;
	fingerprint?: string;
	attempt?: number;
	count?: number;
};
export type Span = {
	time: string;
	stage: string;
	duration_ms: number;
	span: number | string;
	parent: number | string;
};
export type Service = { name: string; state: string; detail: string };
export type Summary = {
	total: number;
	income: number;
	remaining: number;
	refunds: number;
	previous: number | null;
	pending: number;
	flags: number;
	complete: boolean;
	count: number;
	amounts: Record<string, number>;
	merchants: { name: string; amount: number; count: number }[];
};
export type Transaction = {
	merchant: string;
	category: string;
	date: string;
	billing: string;
	amount: number;
	currency: string;
	source: string;
	state: string;
	remaining: number;
};
export type Snapshot = {
	timestamp: string;
	partial: boolean;
	paused: boolean;
	services: Service[];
	events: EventRow[];
	volume: number[];
	failures: number[];
	operations: number;
	success: number | null;
	p95: number | null;
	cost: number;
	calls: number;
	tokens: number;
	searches: number;
	budget: number;
	skills: Record<string, number>;
	intents: Record<string, number>;
	fallbacks: number;
	models: Record<string, number>;
	summary: Summary;
	transactions: Transaction[];
	trend: number[];
	statements: { provider: string; period: string; verified: boolean }[];
	reports: { id: string; title: string; period: string }[];
	more: boolean;
};
export type Filters = {
	search: string;
	source: string;
	state: string;
	category: string;
	merchant: string;
	page: number;
	stage: string;
	service: string;
	outcome: string;
	severity: string;
	skill: string;
};
export const blank: Filters = {
	search: "",
	source: "",
	state: "",
	category: "",
	merchant: "",
	page: 0,
	stage: "",
	service: "",
	outcome: "",
	severity: "",
	skill: "",
};
export const finance = [
	"Spending",
	"Transactions",
	"Merchants",
	"Statements",
	"Reports",
];
export const pages = [
	"Overview",
	"Conversations",
	"Live logs",
	"Traces",
	"AI usage",
	"Incidents",
	"Infrastructure",
	...finance,
	"Members",
	"Settings",
];
export const preview = import.meta.env.DEV;
export function workspace(runtime?: string) {
	switch (runtime) {
		case "preview":
			return {
				label: "Preview",
				reportNote: "Sample data only. No PDF is saved or sent.",
			};
		case "sandbox":
			return {
				label: "Local",
				reportNote:
					"PDFs stay in your local archive. Telegram delivery is off.",
			};
		case "local":
		case "portal":
			return {
				label: runtime === "portal" ? "Production" : "Local",
				reportNote:
					"PDFs are saved in your archive. If Telegram is connected, you’ll also receive a copy in your private chat.",
			};
		default:
			return {
				label: "Workspace",
				reportNote: "Find generated PDFs in your archive.",
			};
	}
}
export const currentWorkspace = workspace(
	preview ? "preview" : document.documentElement.dataset.runtime,
);
export const endpoint = (page: string) =>
	({
		"Live logs": "logs",
		"AI usage": "ai",
		Infrastructure: "services",
		Spending: "finance",
		Merchants: "finance",
	})[page] ?? page.toLowerCase();
export async function request<T>(
	url: string,
	body?: FormData | object,
): Promise<T> {
	const form = body instanceof FormData;
	const r = await fetch(url, {
		method: body ? "POST" : "GET",
		cache: "no-store",
		headers: {
			"X-Finance": "1",
			...(body && !form ? { "Content-Type": "application/json" } : {}),
		},
		body: form ? body : body ? JSON.stringify(body) : undefined,
	});
	if (!r.headers.get("content-type")?.includes("application/json"))
		throw Error(String(r.status));
	if (
		url === "/v1/dashboard/preview" &&
		r.status === 409 &&
		(await r.json().catch(() => null))?.detail === "statement_conflict"
	)
		throw Error("statement_conflict");
	if (!r.ok) throw Error(String(r.status));
	return r.json();
}
export async function load(
	page: string,
	hours: number,
	month: string,
	filters: Filters,
): Promise<Snapshot> {
	if (import.meta.env.DEV)
		return (await import("./demo")).demo(page, filters, hours);
	const path = `/v1/dashboard/${endpoint(page)}`;
	if (page === "Transactions") return request(path, { month, ...filters });
	const params = finance.includes(page)
		? new URLSearchParams({ month })
		: new URLSearchParams({
				hours: String(hours),
				...Object.fromEntries(
					Object.entries(filters).filter(
						([k, v]) =>
							v !== "" &&
							k !== "search" &&
							k !== "merchant" &&
							k !== "category",
					),
				),
			});
	if (filters.search) params.set("id", filters.search);
	return request(`${path}?${params}`);
}
export async function trace(id: string): Promise<Span[]> {
	if (import.meta.env.DEV) return (await import("./demo")).waterfall();
	return request(`/v1/dashboard/traces/${id}`);
}
