import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import {
	Activity,
	ArrowUpRight,
	Bot,
	CheckCircle2,
	ChevronRight,
	Clock3,
	Copy,
	FileDown,
	Flame,
	Globe,
	Layers,
	Radio,
	Server,
	Timer,
	Wallet,
	X,
	Zap,
} from "lucide-react";
import { Chart } from "./chart";
import { clock, shekel } from "./format";
import {
	trace,
	preview,
	request,
	type EventRow,
	type Snapshot,
	type Filters,
} from "./data";
export type Go = (page: string, patch?: Partial<Filters>) => void;
export function Panel({
	title,
	children,
	action,
}: {
	title: string;
	children: ReactNode;
	action?: ReactNode;
}) {
	return (
		<section className="panel">
			<header>
				<h2>{title}</h2>
				{action}
			</header>
			{children}
		</section>
	);
}
export function Drawer({
	title,
	close,
	children,
}: {
	title: string;
	close: () => void;
	children: ReactNode;
}) {
	return (
		<Dialog.Root
			open
			onOpenChange={(open) => {
				if (!open) close();
			}}
		>
			<Dialog.Portal>
				<Dialog.Overlay className="veil" />
				<Dialog.Content className="drawer" aria-describedby={undefined}>
					<header>
						<Dialog.Title>{title}</Dialog.Title>
						<Dialog.Close aria-label="Close">
							<X />
						</Dialog.Close>
					</header>
					{children}
				</Dialog.Content>
			</Dialog.Portal>
		</Dialog.Root>
	);
}
export function Empty() {
	return <p className="empty">No matching activity in this period.</p>;
}
export function Badge({ state }: { state: string }) {
	return (
		<span className={"badge " + state}>
			<i />
			{state === "ok" ? "Success" : state}
		</span>
	);
}
export function Cards({
	items,
}: {
	items: [string, string, string, typeof Activity, number[]?][];
}) {
	return (
		<div className="cards">
			{items.map(([name, value, note, Icon, series], i) => (
				<section key={name} className={"card c" + i}>
					<div>
						<Icon size={16} />
						{name}
					</div>
					<strong>{value}</strong>
					<small>{note}</small>
					{series?.length ? (
						<Chart
							mini
							values={series}
							stamp={new Date().toISOString()}
							color={["#2dd4bf", "#8bafff", "#ad96ff", "#f5ba60"][i]}
							label={name}
						/>
					) : null}
				</section>
			))}
		</div>
	);
}
function Timeline({ id }: { id: string }) {
	const q = useQuery({
		queryKey: ["trace", id],
		queryFn: () => trace(id),
		retry: false,
	});
	if (!q.data?.length)
		return (
			<p className="notice">
				{q.isLoading
					? "Loading spans…"
					: q.isError
						? "Could not load this trace."
						: "No spans available. Check retention and sampling."}
			</p>
		);
	const start = Math.min(...q.data.map((s) => Date.parse(s.time)));
	const total = Math.max(
		1,
		...q.data.map((s) => Date.parse(s.time) - start + s.duration_ms),
	);
	return (
		<div className="waterfall">
			<h3>Trace waterfall · {total} ms</h3>
			{q.data.map((s) => (
				<div key={s.span}>
					<div className="between">
						<code>{s.stage}</code>
						<small>{s.duration_ms} ms</small>
					</div>
					<div className="track">
						<b
							style={{
								marginLeft: ((Date.parse(s.time) - start) * 100) / total + "%",
								width: (s.duration_ms * 100) / total + "%",
							}}
						/>
					</div>
				</div>
			))}
		</div>
	);
}
const identifier = (e: EventRow) => e.trace || e.operation_id || "";
export function Events({
	go,
	items,
	incidents = false,
}: {
	items: EventRow[];
	go: Go;
	incidents?: boolean;
}) {
	const [event, set] = useState<EventRow>(),
		[copy, feedback] = useState("");
	if (!items.length) return <Empty />;
	return (
		<>
			<div className="events">
				<div className="row labels">
					<span>Time</span>
					<span>Operation</span>
					<span>Service</span>
					<span>Status</span>
					<span>{incidents ? "Count" : "Duration"}</span>
					<span />
				</div>
				{items.map((e) => (
					<button
						type="button"
						className="row"
						key={
							e.time +
							identifier(e) +
							e.stage +
							e.outcome +
							e.duration_ms +
							e.revision
						}
						onClick={() => {
							set(e);
							feedback("");
						}}
					>
						<time>{clock(e.time)}</time>
						<span className="operation">
							<Layers size={15} />
							{e.error_code || e.stage}
						</span>
						<span>{e.revision?.split("-")[1] || "—"}</span>
						<Badge state={e.outcome} />
						<code>
							{incidents
								? e.count
								: e.duration_ms != null
									? e.duration_ms + " ms"
									: "—"}
						</code>
						<ChevronRight size={15} />
					</button>
				))}
			</div>
			{event && (
				<Drawer title={event.stage} close={() => set(undefined)}>
					<Badge state={event.outcome} />
					<dl>
						{Object.entries(event).map(([k, v]) => (
							<div key={k}>
								<dt>{k}</dt>
								<dd>{String(v)}</dd>
							</div>
						))}
					</dl>
					<button
						type="button"
						className="control"
						onClick={async () => {
							try {
								await navigator.clipboard.writeText(
									"Investigate this event using the diagnostics guide. " +
										JSON.stringify(event),
								);
								feedback("Copied");
							} catch {
								feedback("Clipboard unavailable");
							}
						}}
					>
						<Copy size={15} />
						{copy || "Copy diagnostics"}
					</button>
					{identifier(event) && (
						<button
							type="button"
							className="control"
							onClick={() => go("Conversations", { search: identifier(event) })}
						>
							Find conversation
						</button>
					)}
					{event.trace && <Timeline id={event.trace} />}
				</Drawer>
			)}
		</>
	);
}
export function Services({ data }: { data: Snapshot }) {
	return (
		<div className="services">
			{data.services.map(({ name, state, detail }, i) => {
				const Icon = [Globe, Server, Layers, Radio, Clock3][i] || Activity;
				return (
					<div key={name}>
						<Icon size={17} />
						<div>
							<b>{name}</b>
							<small>{detail}</small>
						</div>
						<Badge state={state} />
					</div>
				);
			})}
		</div>
	);
}
export function Overview({
	d,
	go,
	hours,
}: {
	d: Snapshot;
	go: Go;
	hours: number;
}) {
	return (
		<>
			<Cards
				items={[
					[
						"Operations",
						d.operations.toLocaleString(),
						"Processed requests",
						Activity,
						d.volume,
					],
					[
						"Success rate",
						d.success == null ? "—" : d.success + "%",
						"Completed operations",
						CheckCircle2,
					],
					[
						"P95 latency",
						d.p95 == null ? "—" : d.p95 + " ms",
						"Worker processing",
						Timer,
					],
					["AI spend", "$" + d.cost.toFixed(2), "Estimated · USD", Zap],
				]}
			/>
			<div className="split">
				<Panel
					title="Operation activity"
					action={
						<div className="legend">
							<i />
							Processed <i />
							Failed / degraded
						</div>
					}
				>
					<Chart
						values={d.volume}
						second={d.failures}
						hours={hours}
						stamp={d.timestamp}
					/>
				</Panel>
				<Panel
					title="Service health"
					action={
						<button
							type="button"
							aria-label="View infrastructure"
							onClick={() => go("Infrastructure")}
						>
							<ArrowUpRight size={18} />
						</button>
					}
				>
					<Services data={d} />
				</Panel>
			</div>
			<Panel
				title="Recent activity"
				action={
					<button
						type="button"
						className="link"
						onClick={() => go("Live logs")}
					>
						View logs <ArrowUpRight size={15} />
					</button>
				}
			>
				<Events go={go} items={d.events.slice(0, 6)} />
			</Panel>
		</>
	);
}
export function Bars({
	values,
	select,
	money = false,
}: {
	values: Record<string, number>;
	select?: (k: string) => void;
	money?: boolean;
}) {
	const entries = Object.entries(values).sort((a, b) => b[1] - a[1]);
	const max = Math.max(1, ...entries.map((x) => Math.abs(x[1])));
	return entries.length ? (
		<div className="bars">
			{entries.map(([k, n]) => (
				<button
					type="button"
					key={k}
					disabled={!select}
					onClick={() => select?.(k)}
				>
					<span className="between">
						<b dir="auto">{k}</b>
						<code>{money ? shekel(n) : n}</code>
					</span>
					<span className="track">
						<b
							style={{
								width: (Math.abs(n) / max) * 100 + "%",
								background: n < 0 ? "#a49aff" : undefined,
							}}
						/>
					</span>
				</button>
			))}
		</div>
	) : (
		<Empty />
	);
}
export function AI({ d }: { d: Snapshot }) {
	return (
		<>
			<Cards
				items={[
					["Model calls", String(d.calls), "In selected window", Bot],
					["Tokens", d.tokens.toLocaleString(), "Input and output", Layers],
					["Searches", String(d.searches), "Grounding requests", Globe],
					["AI spend", "$" + d.cost.toFixed(2), "Estimated · USD", Wallet],
				]}
			/>
			<Panel title="Monthly AI limits" action={<Flame size={18} />}>
				<div className="budget">
					<strong>{d.budget}%</strong> of the most used allowance ·{" "}
					{d.fallbacks} fallbacks in this window
					<div className="track">
						<b style={{ width: Math.min(100, d.budget) + "%" }} />
					</div>
				</div>
			</Panel>
			<div className="two">
				{Object.entries({
					Skills: d.skills,
					Models: d.models,
					Intents: d.intents,
				}).map(([name, v]) => (
					<Panel key={name} title={name}>
						<Bars values={v} />
					</Panel>
				))}
			</div>
		</>
	);
}
export function Finance({
	d,
	go,
	page,
}: {
	d: Snapshot;
	go: Go;
	page: string;
}) {
	const s = d.summary;
	const merchants = (
		<Panel title="Merchants">
			<Bars
				money
				values={Object.fromEntries(
					s.merchants
						.slice(0, page === "Merchants" ? undefined : 5)
						.map((x) => [x.name, x.amount]),
				)}
				select={(merchant) => go("Transactions", { merchant })}
			/>
		</Panel>
	);
	if (page === "Merchants") return merchants;
	return (
		<>
			{!s.complete && (
				<p className="notice">
					Provisional coverage · {s.pending} pending · {s.flags} for review
				</p>
			)}
			<Cards
				items={[
					[
						"Net spending",
						shekel(s.total),
						s.previous == null
							? "No comparison"
							: "Prior " + shekel(s.previous),
						Wallet,
					],
					["Income", shekel(s.income), "Billing period", Activity],
					["Refunds", shekel(s.refunds), "Included in net", CheckCircle2],
					["Commitments", shekel(s.remaining), "Future installments", Clock3],
				]}
			/>
			<Panel
				title="Daily net spending · ILS"
				action={
					<button
						type="button"
						className="link"
						onClick={() => go("Transactions")}
					>
						{s.count} transactions <ArrowUpRight size={15} />
					</button>
				}
			>
				<Chart
					values={d.trend.map((n) => n / 100)}
					finance
					stamp={d.timestamp}
					label="ILS"
				/>
			</Panel>
			<div className="two">
				<Panel title="Categories">
					<Bars
						money
						values={s.amounts}
						select={(category) => go("Transactions", { category })}
					/>
				</Panel>
				{merchants}
			</div>
		</>
	);
}
export function Transactions({ d }: { d: Snapshot }) {
	const [selected, set] = useState<Snapshot["transactions"][number]>();
	return (
		<Panel title="Transaction history">
			{!d.transactions.length ? (
				<Empty />
			) : (
				d.transactions.map((t, i) => (
					<button
						type="button"
						className="entry"
						key={t.date + t.merchant + String(i)}
						onClick={() => set(t)}
					>
						<div>
							<b dir="auto">{t.merchant}</b>
							<small>
								{t.date} · {t.category} · {t.source}
							</small>
						</div>
						<span>
							{t.currency === "ILS"
								? shekel(t.amount)
								: (t.amount / 100).toFixed(2) + " " + t.currency}
						</span>
						<ChevronRight size={16} />
					</button>
				))
			)}
			{selected && (
				<Drawer title="Transaction" close={() => set(undefined)}>
					<dl>
						{Object.entries(selected).map(([k, v]) => (
							<div key={k}>
								<dt>{k}</dt>
								<dd dir="auto">
									{["amount", "remaining"].includes(k)
										? (Number(v) / 100).toFixed(2) + " " + selected.currency
										: v}
								</dd>
							</div>
						))}
					</dl>
				</Drawer>
			)}
		</Panel>
	);
}
export function Documents({
	d,
	reports,
	month,
	refresh,
}: {
	d: Snapshot;
	reports: boolean;
	month: string;
	refresh: () => void;
}) {
	const [notice, set] = useState(""),
		[busy, lock] = useState(false),
		[draft, setDraft] = useState<{
			key: string;
			count: number;
			total: number;
		}>();
	async function submit(form: HTMLFormElement) {
		const fields = new FormData(form);
		lock(true);
		set("");
		try {
			if (preview) {
				set("Preview mode · No data saved");
				return;
			}
			if (!reports && !draft) {
				const review = await request<{
					key: string;
					count: number;
					total: number;
				}>("/v1/dashboard/preview", fields);
				if (form.isConnected) setDraft(review);
				return;
			}
			if (draft) fields.set("key", draft.key);
			const result = reports
				? await request<{ id: string }>(
						"/v1/reports",
						Object.fromEntries(fields),
					)
				: await request<{ id: string }>("/v1/dashboard/confirm", fields);
			setDraft(undefined);
			set("Processing…");
			for (let i = 0; i < 30; i++) {
				await new Promise((resolve) => setTimeout(resolve, 2000));
				const status = await request<{ status: string; reason?: string }>(
					"/v1/dashboard/jobs/" + result.id,
				);
				if (status.status === "review") throw Error(status.reason);
				if (status.status === "done") {
					set("Completed");
					refresh();
					return;
				}
			}
			set("Still processing. Refresh the archive later.");
		} catch (error) {
			set(
				error instanceof Error && error.message === "statement_conflict"
					? "A different statement is already saved for this provider and billing month. Your records are unchanged. Check the file and billing month."
					: "Unable to complete. Check the dates, file and assistant status.",
			);
			setDraft(undefined);
		} finally {
			lock(false);
		}
	}
	return (
		<>
			<Panel title={reports ? "Generate report" : "Import statement"}>
				<p className="input-note">
					{reports
						? "A copy will also be sent to your private Telegram chat."
						: "Check the billing month and preview the net total. Without a control total, coverage stays unverified."}
				</p>
				<form
					className="inputs"
					onChange={() => {
						setDraft(undefined);
						set("");
					}}
					onSubmit={(e) => {
						e.preventDefault();
						submit(e.currentTarget);
					}}
				>
					{reports ? (
						<>
							<label>
								From
								<input
									disabled={busy || d.paused}
									name="start"
									type="date"
									required
									defaultValue={month + "-01"}
								/>
							</label>
							<label>
								Through
								<input
									disabled={busy || d.paused}
									name="end"
									type="date"
									required
								/>
							</label>
						</>
					) : (
						<>
							<label>
								Provider
								<select disabled={busy || d.paused} name="provider">
									<option value="isracard">Isracard</option>
									<option value="leumi">Leumi</option>
								</select>
							</label>
							<label>
								Billing month
								<input
									required
									type="month"
									disabled={busy || d.paused}
									name="period"
									defaultValue={month}
								/>
							</label>
							<label>
								Statement
								<input
									disabled={busy || d.paused}
									name="file"
									type="file"
									required
									accept=".csv,.xlsx,.xls,.pdf"
								/>
							</label>
							<label>
								Control total · ₪
								<input
									type="number"
									step="0.01"
									disabled={busy || d.paused}
									name="control"
									placeholder="Optional"
								/>
							</label>
						</>
					)}
					{draft && (
						<strong>
							{draft.count} rows · Net {shekel(draft.total)}
						</strong>
					)}
					<button disabled={busy || d.paused} className="primary" type="submit">
						{reports
							? "Generate PDF"
							: draft
								? "Confirm import"
								: "Preview statement"}
					</button>
				</form>
				<p role="status">{notice}</p>
			</Panel>
			<Panel title={reports ? "Report archive" : "Monthly coverage"}>
				{reports
					? d.reports.map((r) => (
							<div className="entry" key={r.id}>
								<div>
									<b dir="auto">{r.title}</b>
									<small>{r.period}</small>
								</div>
								{!preview && (
									<>
										<a
											href={"/v1/reports/" + r.id + "?format=png"}
											target="_blank"
											rel="noreferrer"
										>
											Chart
										</a>
										<a href={"/v1/reports/" + r.id} download>
											<FileDown size={16} /> PDF
										</a>
									</>
								)}
							</div>
						))
					: d.statements.map((s) => (
							<div className="entry" key={s.period + s.provider}>
								<span>
									{s.period} · {s.provider}
								</span>
								<Badge state={s.verified ? "verified" : "unverified"} />
							</div>
						))}
				{!(reports ? d.reports : d.statements).length && <Empty />}
			</Panel>
		</>
	);
}
