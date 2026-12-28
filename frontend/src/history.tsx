import { useRoster } from "./members";
import { useState } from "react";
import { useQuery, useQueryClient, useMutation } from "@tanstack/react-query";
import {
	ArrowLeft,
	ArrowUpRight,
	ChevronRight,
	History,
	RefreshCw,
	Search,
	Trash2,
	MessagesSquare,
	ShieldCheck,
	Workflow,
} from "lucide-react";
import { request, preview } from "./data";
import { Badge, Panel, Empty, type Go } from "./panels";
import { turnUsage } from "./turnUsage";
import "./history.css";

type Step = {
	stage: string;
	offset: number;
	duration: number;
	attempt: number;
	span: string;
	parent: string;
	input: Record<string, unknown>;
	output: Record<string, unknown>;
	meta: Record<string, unknown>;
};
export type Turn = {
	session?: number;
	thread_page?: number;
	id: string;
	conversation: string;
	created: number;
	kind: string;
	outcome: string;
	duration: number;
	operation: string;
	trace: string;
	skills: string[];
	tools: string[];
	models: string[];
	question?: string;
	answers?: string[];
	steps?: Step[];
	attachment?: string;
	parent?: string;
	partial?: boolean;
	truncated?: boolean;
};
type Page = { items: Turn[]; more: boolean; partial: boolean };
type Privacy = {
	enabled: boolean;
	memory: boolean;
	turns: number;
	days: number;
	bytes: number;
};
const base = "/v1/dashboard/conversations/";
const date = (seconds: number) =>
	new Date(seconds * 1000).toLocaleString("en-GB", {
		day: "2-digit",
		month: "short",
		hour: "2-digit",
		minute: "2-digit",
		second: "2-digit",
		timeZone: "Asia/Jerusalem",
	});
const duration = (n: number) =>
	n >= 1000 ? (n / 1000).toFixed(2) + " s" : n + " ms";
const labels = ["ok", "recovered", "degraded", "failed", "pending"];
async function read(params: Record<string, unknown>): Promise<Page> {
	if (import.meta.env.DEV)
		return (await import("./sampleHistory")).sample(params);
	return request(base + "list", params);
}
function useActions() {
	const cache = useQueryClient();
	return useMutation({
		mutationFn: async (data: object) => {
			if (preview) throw Error("preview");
			return request<Privacy>(base + "privacy", data);
		},
		onSuccess: (prefs) => {
			cache.setQueryData(["privacy"], prefs);
			cache.removeQueries({ queryKey: ["thread"] });
			cache.invalidateQueries({ queryKey: ["conversations"] });
		},
	});
}
export function PrivacyPanel() {
	const q = useQuery({
		queryKey: ["privacy"],
		queryFn: () =>
			preview
				? Promise.resolve({
						enabled: true,
						memory: true,
						days: 90,
						bytes: 1048576,
						turns: 24,
					})
				: request<Privacy>(base + "privacy"),
	});
	const save = useActions();
	const d = q.data;
	return (
		<Panel title="Privacy & history" action={<ShieldCheck size={18} />}>
			<div className="privacyBox">
				{d ? (
					<>
						<strong>
							{d.memory && d.enabled
								? "Recording new conversations"
								: "Recording paused"}
						</strong>
						<p>
							{d.turns} turns · {(d.bytes / 1048576).toFixed(2)} MB · {d.days}{" "}
							days
						</p>
						<p>
							History includes financial text. It is separate from the
							assistant’s memory. Telegram /memory off pauses recording.
							Confirming /forget all also clears this history.
						</p>
						{!d.memory && (
							<p>Use /memory on in Telegram to resume memory first.</p>
						)}
						<div className="tools">
							<button
								type="button"
								disabled={preview || save.isPending || !d.memory}
								onClick={() =>
									save.mutate({ action: d.enabled ? "pause" : "enable" })
								}
							>
								{d.enabled ? "Pause recording" : "Resume recording"}
							</button>
							<button
								type="button"
								className="danger"
								disabled={preview || save.isPending || !d.turns}
								onClick={() => {
									if (
										window.confirm(
											"Permanently delete all dashboard conversations? This leaves Telegram, the ledger and saved files intact.",
										)
									)
										save.mutate({ action: "clear", confirm: true });
								}}
							>
								Delete all history
							</button>
						</div>
					</>
				) : q.isError ? (
					"History settings unavailable."
				) : (
					"Loading settings…"
				)}
				{save.isError && (
					<p role="alert">Could not update privacy settings. Try again.</p>
				)}
			</div>
		</Panel>
	);
}
function StepDetails({ step }: { step: Step }) {
	const [tab, show] = useState("JSON");
	const views: Record<string, unknown> = {
		Input: step.input,
		Output: step.output,
		Metadata: {
			...step.meta,
			attempt: step.attempt,
			offset_ms: step.offset,
			duration_ms: step.duration,
			span: step.span,
			parent: step.parent,
		},
		JSON: step,
	};
	const value = views[tab] ?? {};
	return (
		<div className="stepDetails">
			<h3>
				{step.stage} · Attempt {step.attempt}
			</h3>
			<fieldset className="traceTabs" aria-label="Step details">
				{Object.keys(views).map((t) => (
					<button
						type="button"
						key={t}
						aria-pressed={t === tab}
						onClick={() => show(t)}
					>
						{t}
					</button>
				))}
			</fieldset>
			<pre dir="ltr">
				{Object.keys(value as object).length
					? JSON.stringify(value, null, 2)
					: "No captured fields."}
			</pre>
		</div>
	);
}

function TurnOverview({ turn }: { turn: Turn }) {
	const [json, setJson] = useState(false);
	const usage = turnUsage(turn.steps ?? []);
	const tokens =
		usage.input === null || usage.output === null
			? null
			: usage.input + usage.output;
	const cost =
		usage.microUsd === null
			? "—"
			: "$" + (usage.microUsd / 1e6).toFixed(6).replace(/0{1,4}$/, "");
	const partial = turn.partial || turn.truncated;
	return (
		<>
			<div className="between">
				<h3>Full turn</h3>
				<Badge state={turn.outcome} />
			</div>
			<dl className="turnMetrics">
				<div>
					<dt>Latency</dt>
					<dd>{duration(turn.duration)}</dd>
				</div>
				<div>
					<dt>Tokens</dt>
					<dd>{tokens?.toLocaleString("en-US") ?? "—"}</dd>
				</div>
				<div>
					<dt>Est. model cost</dt>
					<dd>{cost}</dd>
				</div>
			</dl>
			<small className="modelLine">
				{turn.models.join(" · ") ||
					(usage.records ? "Model unspecified" : "No model recorded")}
				{tokens !== null && (
					<span>
						{usage.input} in · {usage.output} out
					</span>
				)}
				{usage.incomplete && <span>Usage incomplete</span>}
			</small>
			<fieldset className="traceTabs" aria-label="Turn details">
				<button
					type="button"
					aria-pressed={!json}
					onClick={() => setJson(false)}
				>
					Overview
				</button>
				<button type="button" aria-pressed={json} onClick={() => setJson(true)}>
					Full JSON
				</button>
			</fieldset>
			{json ? (
				<pre dir="ltr">{JSON.stringify({ ...turn, usage }, null, 2)}</pre>
			) : (
				<div className="turnSummary">
					<h3>Input</h3>
					{turn.attachment && (
						<small>{turn.attachment.toUpperCase()} attachment</small>
					)}
					{turn.question ? (
						<div dir="auto">{turn.question}</div>
					) : (
						!turn.attachment && (
							<small>
								{partial ? "Input unavailable" : "No text input recorded"}
							</small>
						)
					)}
					<h3>Final response</h3>
					{turn.answers?.length ? (
						<div dir="auto">{turn.answers.join("\n\n")}</div>
					) : (
						<small>
							{partial
								? "Response unavailable"
								: turn.outcome === "pending"
									? "Awaiting delivery"
									: "No delivered text recorded"}
						</small>
					)}
				</div>
			)}
		</>
	);
}

function Inspector({
	turn,
	back,
	go,
}: {
	turn: Turn;
	back: () => void;
	go: Go;
}) {
	const [selected, pick] = useState<number | null>(null);
	const steps = turn.steps ?? [];
	const max = Math.max(1, ...steps.map((s) => s.offset + s.duration));
	return (
		<Panel title="Trace inspector" action={<Workflow size={17} />}>
			<button className="historyBack" type="button" onClick={back}>
				<ArrowLeft size={16} /> Conversation
			</button>
			<div className="traceBody">
				<TurnOverview turn={turn} />
				{turn.trace && (
					<button
						className="traceLink"
						type="button"
						onClick={() => go("Traces", { search: turn.trace })}
					>
						Open operational trace <ArrowUpRight size={15} />
					</button>
				)}
				{(turn.partial || turn.truncated) && (
					<p className="notice">Some details are unavailable.</p>
				)}
				<h3>Execution waterfall</h3>
				<div className="stepList">
					{steps.map((s, i) => (
						<div key={[s.stage, s.offset, s.span, s.attempt, i].join("-")}>
							<button
								type="button"
								aria-expanded={selected === i}
								onClick={() => pick(selected === i ? null : i)}
							>
								<span className="between">
									<b>
										<ChevronRight size={13} aria-hidden="true" /> {s.stage}
										{s.meta.outcome === "fallback"
											? " · Fallback"
											: s.meta.outcome === "failed"
												? " · Failed"
												: ""}
									</b>
									<small>
										{s.duration
											? duration(s.duration)
											: "+" + duration(s.offset)}
									</small>
								</span>
								<span className="track">
									<b
										className={String(s.meta.outcome || "")}
										style={{
											width: Math.max(1, (s.duration * 100) / max) + "%",
											marginLeft: Math.min(99, (s.offset * 100) / max) + "%",
										}}
									/>
								</span>
							</button>
							{selected === i && <StepDetails step={s} />}
						</div>
					))}
				</div>
				{!steps.length && <small>No steps recorded</small>}
			</div>
		</Panel>
	);
}
function Thread({
	member,
	id,
	initial,
	back,
	go,
}: {
	id: string;
	member: string;
	initial?: Turn;
	back: () => void;
	go: Go;
}) {
	const [message, select] = useState(initial?.id || ""),
		[inspect, open] = useState(false),
		[page, move] = useState(initial?.thread_page || 0);
	const q = useQuery({
		queryKey: ["thread", member, id, page],
		queryFn: () => read({ member, conversation: id, page }),
	});
	const turns = q.isError ? [] : q.data?.items || [];
	const selected = turns.find((t) => t.id === message) ?? turns[0];
	const del = useActions();
	return (
		<div className={"threadGrid " + (inspect ? "showTrace" : "showChat")}>
			<Panel
				title="Conversation"
				action={
					!member && (
						<button
							type="button"
							aria-label="Delete conversation"
							className="danger"
							disabled={preview || del.isPending}
							onClick={() => {
								if (
									window.confirm(
										"Permanently delete this conversation from Potasman?",
									)
								)
									del.mutate(
										{ action: "delete", conversation: id, confirm: true },
										{ onSuccess: back },
									);
							}}
						>
							<Trash2 size={17} />
						</button>
					)
				}
			>
				<button className="historyBack" type="button" onClick={back}>
					<ArrowLeft size={16} /> All conversations
				</button>
				{del.isError && <p role="alert">Could not delete the conversation.</p>}
				{q.isLoading ? (
					<p role="status">Loading conversation…</p>
				) : q.isError ? (
					<p role="alert">Could not load history.</p>
				) : !turns.length ? (
					<Empty />
				) : null}
				{q.data?.more && (
					<button
						className="control"
						type="button"
						onClick={() => move(page + 1)}
					>
						Older messages
					</button>
				)}
				<div className="messages">
					{[...turns].reverse().map((t) => (
						<article key={t.id} className={selected === t ? "focused" : ""}>
							<div className="between">
								<time>{date(t.created)}</time>
								<Badge state={t.outcome} />
							</div>
							{t.parent && <small>↳ Reply to an earlier message</small>}
							{t.partial && <small>Incomplete history</small>}
							{(t.question || t.attachment) && (
								<>
									<strong>You</strong>
									<div dir="auto" className="say mine">
										{t.attachment && (
											<small>{t.attachment.toUpperCase()} attachment</small>
										)}
										{t.question}
									</div>
								</>
							)}
							<button
								className="traceLink"
								type="button"
								aria-pressed={selected === t}
								onClick={() => {
									select(t.id);
									open(true);
									window.scrollTo(0, 0);
								}}
							>
								<Workflow size={15} />
								{t.steps?.length ?? 0} steps · {duration(t.duration)}
								<ChevronRight size={15} />
							</button>
							{t.answers?.length ? (
								<>
									<strong>Potasman</strong>
									<div dir="auto" className="say">
										{t.answers.join("\n\n")}
									</div>
								</>
							) : (
								<small>No delivered text recorded</small>
							)}
						</article>
					))}
				</div>
				{page > 0 && (
					<button
						className="control"
						type="button"
						onClick={() => move(page - 1)}
					>
						Newer messages
					</button>
				)}
			</Panel>
			{selected && (
				<Inspector
					key={selected.id}
					turn={selected}
					go={go}
					back={() => open(false)}
				/>
			)}
		</div>
	);
}
export function Conversations({ trace, go }: { trace: string; go: Go }) {
	const [member, pick] = useState("");
	const q = useRoster();
	const active = q.data?.people.filter((m) => m.active) ?? [];
	if (member && (q.isError || !active.some((m) => m.id === member)))
		return (
			<button type="button" onClick={() => pick("")}>
				Member history unavailable · Return to my conversations
			</button>
		);
	return (
		<>
			{active.length > 0 && (
				<label className="memberSelect">
					History for{" "}
					<select value={member} onChange={(e) => pick(e.target.value)}>
						<option value="">My conversations</option>
						{active.map((m) => (
							<option key={m.id} value={m.id}>
								{m.name} · {m.id.slice(0, 6)}
							</option>
						))}
					</select>
				</label>
			)}
			<ConversationList
				key={member}
				member={member}
				trace={member ? "" : trace}
				go={go}
			/>
		</>
	);
}
function ConversationList({
	member,
	trace,
	go,
}: {
	member: string;
	trace: string;
	go: Go;
}) {
	const [id, choose] = useState(""),
		[page, move] = useState(0);
	const [filters, apply] = useState<Record<string, unknown>>({
		trace,
		hours: trace ? 2160 : 24,
	});
	const q = useQuery({
		queryKey: ["conversations", member, filters, page],
		queryFn: () => read({ member, ...filters, page }),
		refetchOnWindowFocus: false,
	});
	const groups = new Map<string, Turn>();
	for (const t of q.data?.items || [])
		if (!groups.has(t.conversation)) groups.set(t.conversation, t);
	return (
		<>
			<form
				autoComplete="off"
				className="filters historyFilters"
				onSubmit={(e) => {
					e.preventDefault();
					const f = Object.fromEntries(new FormData(e.currentTarget));
					e.currentTarget.querySelector("details")?.removeAttribute("open");
					apply({
						...f,
						hours: Number(f.hours),
						minimum: Number(f.minimum),
						before: f.before ? String(f.before) : undefined,
					});
					move(0);
					choose("");
				}}
			>
				<input
					aria-label="Search messages"
					type="search"
					name="text"
					maxLength={160}
					placeholder="Search messages"
				/>
				<select
					aria-label="History period"
					name="hours"
					defaultValue={trace ? 2160 : 24}
				>
					<option value={24}>Last 24 hours</option>
					<option value={168}>7 days</option>
					<option value={720}>30 days</option>
					<option value={2160}>90 days</option>
				</select>
				<select name="outcome" aria-label="Status">
					<option value="">All statuses</option>
					{labels.map((x) => (
						<option key={x} value={x}>
							{x === "ok" ? "success" : x}
						</option>
					))}
				</select>
				<details>
					<summary>More filters</summary>
					<div className="extraFilters">
						<label>
							Through
							<input name="before" type="date" />
						</label>
						<label>
							Min. duration (ms)
							<input name="minimum" type="number" min="0" />
						</label>
						{["model", "skill", "tool", "trace"].map((k) => (
							<label key={k}>
								{k}
								<input
									name={k}
									pattern={k === "trace" ? "[a-f0-9]{32}" : undefined}
									maxLength={160}
									defaultValue={k === "trace" ? trace : ""}
								/>
							</label>
						))}
					</div>
				</details>
				<button type="submit" className="primary">
					<Search size={16} /> Apply
				</button>
				<button
					type="button"
					aria-label="Refresh conversations"
					onClick={() => {
						choose("");
						q.refetch();
					}}
				>
					<RefreshCw size={16} />
				</button>
			</form>
			<div className={"historyGrid " + (id ? "hasThread" : "")}>
				<Panel title="Recent threads" action={<History size={17} />}>
					{q.isLoading ? (
						<p role="status">Loading activity…</p>
					) : q.isError ? (
						<p role="alert">History unavailable.</p>
					) : !groups.size ? (
						q.data?.more ? (
							<p className="empty">
								No matches in these 20 turns. Scan older turns below.
							</p>
						) : (
							<Empty />
						)
					) : null}
					{q.data?.partial && (
						<p className="notice">Some history is unavailable.</p>
					)}
					{[...groups.values()].map((t) => (
						<button
							key={t.conversation}
							type="button"
							className="threadRow"
							aria-pressed={t.conversation === id}
							onClick={() => {
								choose(t.conversation);
								window.scrollTo(0, 0);
							}}
						>
							<span className="between">
								<time>{date(t.created)}</time>
								<Badge state={t.outcome} />
							</span>
							<b>{t.skills.at(-1) || t.kind}</b>
							<small>
								{t.session !== undefined && <>Chat {t.session + 1} · </>}
								{t.tools.length} stages · {duration(t.duration)}
							</small>
						</button>
					))}
					<div className="tools">
						{page > 0 && (
							<button type="button" onClick={() => move(page - 1)}>
								Back
							</button>
						)}
						{q.data?.more && (
							<button type="button" onClick={() => move(page + 1)}>
								Scan older turns
							</button>
						)}
					</div>
				</Panel>
				{id ? (
					<Thread
						member={member}
						key={id}
						id={id}
						initial={groups.get(id)}
						back={() => choose("")}
						go={go}
					/>
				) : (
					<div className="historyWelcome">
						<MessagesSquare size={35} />
						<h2>Inspect a conversation</h2>
						<p>
							Select a thread to reveal its messages and execution timeline.
						</p>
						<small>Private · 90-day history · Jerusalem time</small>
					</div>
				)}
			</div>
		</>
	);
}
