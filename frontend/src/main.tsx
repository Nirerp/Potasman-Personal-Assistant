import { Members } from "./members";
import { Conversations, PrivacyPanel } from "./history";
import { createRoot } from "react-dom/client";
import { useState } from "react";
import {
	ArrowLeftRight,
	MessagesSquare,
	Bot,
	ChartPie,
	ChevronRight,
	CircleAlert,
	Clock3,
	Ellipsis,
	FileChartColumn,
	FileStack,
	Globe,
	LayoutDashboard,
	ListFilter,
	Network,
	Pause,
	Play,
	RefreshCw,
	Users,
	Settings,
	Store,
	Workflow,
} from "lucide-react";
import {
	QueryClient,
	QueryClientProvider,
	useQuery,
} from "@tanstack/react-query";
import { MotionConfig, motion } from "motion/react";
import {
	pages,
	blank,
	finance,
	load,
	currentWorkspace,
	preview,
	type Filters,
	type Snapshot,
} from "./data";
import {
	AI,
	Panel,
	Events,
	Services,
	Drawer,
	Finance,
	Transactions,
	Documents,
	Overview,
} from "./panels";
import { clock } from "./format";
import "./style.css";
const icons = [
	LayoutDashboard,
	MessagesSquare,
	ListFilter,
	Workflow,
	Bot,
	CircleAlert,
	Network,
	ChartPie,
	ArrowLeftRight,
	Store,
	FileStack,
	FileChartColumn,
	Users,
	Settings,
];
const client = new QueryClient({
	defaultOptions: {
		queries: { retry: 1, gcTime: 0, refetchOnWindowFocus: true },
	},
});
const today = () =>
	new Date()
		.toLocaleDateString("sv-SE", { timeZone: "Asia/Jerusalem" })
		.slice(0, 7);
function App() {
	const [page, select] = useState("Overview"),
		[more, menu] = useState(false),
		[hours, period] = useState(24),
		[month, billing] = useState(today()),
		[filters, filter] = useState(blank),
		[auto, live] = useState(true),
		[search, term] = useState("");
	const money = finance.includes(page),
		all = ["Live logs", "Traces", "Incidents"].includes(page),
		tx = page === "Transactions";
	function change(patch: Partial<Filters>) {
		filter({ ...filters, page: 0, ...patch });
	}
	function go(next: string, patch: Partial<Filters> = {}) {
		select(next);
		filter({ ...blank, ...patch });
		term(patch.search || "");
		menu(false);
		window.scrollTo(0, 0);
	}
	const q = useQuery({
		queryKey: [page, hours, month, filters],
		queryFn: () => load(page, hours, month, filters),
		enabled: !["Settings", "Conversations", "Members"].includes(page),
		refetchInterval:
			auto && !money
				? page === "AI usage"
					? 300000
					: page === "Live logs"
						? 30000
						: 60000
				: false,
	});
	const d = q.data;
	function nav(name: string) {
		const Icon = icons[pages.indexOf(name)];
		return (
			<button
				type="button"
				key={name}
				aria-current={page === name ? "page" : undefined}
				onClick={() => go(name)}
			>
				<Icon size={17} />
				{name}
			</button>
		);
	}
	function pane(d: Snapshot) {
		if (page === "Overview") return <Overview d={d} go={go} hours={hours} />;
		if (page === "Infrastructure")
			return (
				<>
					<Panel title="Request flow">
						<div className="flow">
							{["API", "Cloud Tasks", "Worker", "Gemini"].map((v) => (
								<span key={v}>
									{v}
									<ChevronRight />
								</span>
							))}
						</div>
					</Panel>
					<Panel title="Runtime status">
						<Services data={d} />
					</Panel>
				</>
			);
		if (page === "AI usage") return <AI d={d} />;
		if (page === "Spending" || page === "Merchants")
			return <Finance page={page} d={d} go={go} />;
		if (page === "Reports" || page === "Statements")
			return (
				<Documents
					key={page + month}
					d={d}
					reports={page === "Reports"}
					month={month}
					refresh={() => q.refetch()}
				/>
			);
		if (tx) return <Transactions d={d} />;
		return (
			<Panel
				title={
					page === "Incidents"
						? "Grouped failures"
						: page === "Traces"
							? "Trace explorer"
							: "Operational events"
				}
			>
				<Events go={go} items={d.events} incidents={page === "Incidents"} />
			</Panel>
		);
	}
	const choices = tx
		? {
				source: ["isracard", "leumi", "apple-pay"],
				state: ["confirmed", "provisional", "review"],
				category: [],
				merchant: [],
			}
		: {
				service: ["api", "portal", "worker"],
				outcome: [
					"ok",
					"failed",
					"fallback",
					"recovered",
					"degraded",
					"pending",
					"review",
					"retry",
					"stalled",
					"rejected",
				],
				severity: ["INFO", "WARNING", "ERROR"],
				stage: [],
				skill: [],
			};
	const linked = ["Overview", "Live logs", "Spending", "Reports"];
	return (
		<>
			<aside>
				<div className="brand">
					<svg aria-hidden="true" viewBox="0 0 128 128">
						<path
							d="M27 47a22 22 0 0 1 22-22h30a24 24 0 0 1 24 24v17a24 24 0 0 1-24 24H56l-24 16a3 3 0 0 1-5-3z"
							fill="#2dd4bf"
						/>
						<path d="M47 42l18-6 18 6v13q0 16-18 24-18-8-18-24z M65 46a6 6 0 0 0-3 11v9h6v-9a6 6 0 0 0-3-11" fill="#102129" />
					</svg>
					Potasman
				</div>
				<nav>
					<small>Operations</small>
					{pages.slice(0, 7).map(nav)}
					<small>Finance</small>
					{finance.map(nav)}
				</nav>
				<div className="bottom">
					{nav("Members")}
					{nav("Settings")}
					<div className="owner">
						<strong>PA</strong>
						<div>
							Personal<small>Workspace owner</small>
						</div>
					</div>
				</div>
			</aside>
			<main>
				<div className="top">
					<div>
						<Globe size={15} />
						{currentWorkspace.label} <ChevronRight size={14} />
						{money ? "Finance" : "Operations"}
					</div>
					<div>
						<Clock3 size={14} />
						Asia/Jerusalem{" "}
						<span className="pill">
							{preview ? "Synthetic data" : "Private"}
						</span>
					</div>
				</div>
				<motion.div
					key={page}
					className="content"
					initial={{ opacity: 0 }}
					animate={{ opacity: 1 }}
					transition={{ duration: 0.15 }}
				>
					<header className="heading">
						<div>
							<h1>{page}</h1>
							<small>
								{d ? `Updated ${clock(d.timestamp)}` : "Potasman workspace"}
								{!money && auto && d ? " · Auto-refresh on" : ""}
							</small>
						</div>
						{!["Settings", "Conversations", "Members"].includes(page) && (
							<div className="tools">
								{money ? (
									<input
										type="month"
										aria-label="Billing month"
										max={today()}
										value={month}
										onChange={(e) => {
											if (e.target.value) {
												billing(e.target.value);
												change({});
											}
										}}
									/>
								) : (
									<select
										aria-label="Time range"
										value={hours}
										onChange={(e) => {
											period(Number(e.target.value));
											change({});
										}}
									>
										{[0.25, 1, 6, 24, 168, 720].map((h, i) => (
											<option key={h} value={h}>
												{
													[
														"Last 15 minutes",
														"Last hour",
														"Last 6 hours",
														"Last 24 hours",
														"Last 7 days",
														"Last 30 days",
													][i]
												}
											</option>
										))}
									</select>
								)}
								{!money && (
									<button
										type="button"
										aria-label={auto ? "Pause refresh" : "Resume refresh"}
										onClick={() => live(!auto)}
									>
										{auto ? <Pause size={15} /> : <Play size={15} />}
									</button>
								)}
								<button
									type="button"
									aria-label="Refresh"
									onClick={() => q.refetch()}
								>
									<RefreshCw
										size={16}
										className={q.isFetching ? "animate-spin" : ""}
									/>
								</button>
							</div>
						)}
					</header>
					{page === "Conversations" && (
						<Conversations trace={filters.search} go={go} />
					)}
					{page === "Members" && <Members />}
					{page === "Settings" && <PrivacyPanel />}
					{page === "Settings" && (
						<Panel title="Workspace preferences">
							<div className="inputs">
								<label>
									<input
										type="checkbox"
										checked={auto}
										onChange={() => live(!auto)}
									/>{" "}
									Refresh visible operations automatically
								</label>
								<p>English · Jerusalem time · Dark appearance</p>
							</div>
						</Panel>
					)}
					{(all || tx) && (
						<form
							className="filters"
							onSubmit={(e) => {
								e.preventDefault();
								const patch = Object.fromEntries(new FormData(e.currentTarget));
								change({ ...patch, search });
							}}
						>
							<input
								aria-label="Search"
								pattern={tx ? undefined : "[a-f0-9]{32}"}
								title={
									tx ? undefined : "Enter a 32-character trace or operation ID"
								}
								placeholder={tx ? "Find a merchant" : "Trace or operation ID"}
								value={search}
								onChange={(e) => term(e.target.value)}
							/>
							{Object.entries(choices).map(([k, opts]) =>
								opts.length ? (
									<select
										key={k}
										aria-label={k}
										value={filters[k as keyof Filters]}
										onChange={(e) => change({ [k]: e.target.value })}
									>
										<option value="">All · {k}</option>
										{opts.map((v: string) => (
											<option key={v}>{v}</option>
										))}
									</select>
								) : (
									<input
										key={k + String(filters[k as keyof Filters])}
										name={k}
										aria-label={k}
										defaultValue={filters[k as keyof Filters]}
										placeholder={k}
									/>
								),
							)}
							<button type="submit" className="primary">
								Apply
							</button>
							<button type="button" onClick={() => go(page)}>
								Reset
							</button>
						</form>
					)}
					{q.isError && (
						<p className="notice">
							Could not refresh. Check your access and try again.{" "}
							<button type="button" onClick={() => q.refetch()}>
								Retry
							</button>
						</p>
					)}
					{q.isLoading && (
						<p role="status" className="empty">
							Loading workspace…
						</p>
					)}
					{d?.paused && (
						<p className="notice">Assistant paused · Read-only access</p>
					)}
					{d?.partial && (
						<p className="notice">
							Partial results · Narrow the period or refresh to check coverage.
						</p>
					)}
					{d && pane(d)}
					{(all || tx) && d && (
						<div className="tools">
							<button
								type="button"
								disabled={!filters.page}
								onClick={() => change({ page: filters.page - 1 })}
							>
								Previous
							</button>
							Page {filters.page + 1}
							<button
								type="button"
								disabled={!d.more}
								onClick={() => change({ page: filters.page + 1 })}
							>
								Next
							</button>
						</div>
					)}
				</motion.div>
			</main>
			<nav className="mobile">
				{linked.map(nav)}
				<button type="button" onClick={() => menu(true)}>
					<Ellipsis />
					More
				</button>
			</nav>
			{more && (
				<Drawer title="Potasman" close={() => menu(false)}>
					<nav>{pages.map(nav)}</nav>
				</Drawer>
			)}
		</>
	);
}
createRoot(document.getElementById("root") as HTMLElement).render(
	<QueryClientProvider client={client}>
		<MotionConfig reducedMotion="user">
			<App />
		</MotionConfig>
	</QueryClientProvider>,
);
