import { useQuery, useMutation } from "@tanstack/react-query";
import { RefreshCw, ShieldCheck } from "lucide-react";
import { request } from "./data";
import { Panel } from "./panels";
import "./members.css";

type Member = {
	id: string;
	epoch: number;
	name: string;
	status: string;
	language: string;
	accepted: number | null;
	active: boolean;
	calls: number;
	search: number;
	usd: number;
};
type Directory = { enabled: boolean; people: Member[] };
const url = "/v1/dashboard/conversations/members";
export function useRoster() {
	return useQuery({
		queryKey: ["members"],
		queryFn: async (): Promise<Directory> => {
			if (import.meta.env.DEV)
				return {
					enabled: true,
					people: ["Dana", "נועם", "Ari"].map((name, i) => ({
						name,
						id: String(i + 1).repeat(32),
						epoch: 1,
						status: ["active", "pending", "suspended"][i],
						language: i === 1 ? "he" : "en",
						accepted: i === 0 ? 1788023100 : null,
						active: i === 0,
						calls: [32, 0, 5][i],
						search: [9, 0, 1][i],
						usd: [0.12, 0, 0.02][i],
					})),
				};
			return request<Directory>(url);
		},
		refetchInterval: 10000,
		retry: false,
	});
}
export function Members() {
	const q = useRoster();
	const action = useMutation({
		mutationFn: (data: { member: string; epoch: number; action: string }) =>
			request(url, data),
		onSuccess: () => q.refetch(),
	});
	const rows = q.data?.people ?? [];
	return (
		<Panel
			title="Household access"
			action={
				<button
					type="button"
					aria-label="Refresh members"
					onClick={() => q.refetch()}
				>
					<RefreshCw size={17} />
				</button>
			}
		>
			<div className="memberIntro">
				<ShieldCheck size={20} />
				<div>
					Invite privately with <code>/invite</code> in Telegram. Compare the
					code privately before approving.
					<small>
						Only members with current consent appear in Conversations. Usage
						estimates cover this billing month.
					</small>
				</div>
			</div>
			{q.isError ? (
				<p className="notice" role="alert">
					Access list unavailable.
				</p>
			) : q.isLoading ? (
				<p className="empty">Loading members…</p>
			) : !q.data?.enabled ? (
				<p className="empty">Household access is disabled.</p>
			) : !rows.length ? (
				<p className="empty">No invitations claimed yet.</p>
			) : (
				rows.map((m) => (
					<article key={m.id} className="memberRow">
						<div>
							<strong dir="auto">{m.name}</strong>{" "}
							<code>{m.id.slice(0, 6)}</code>{" "}
							<span className="memberState" data-active={m.active}>
								{m.status}
							</span>
							<small>
								{m.language === "he" ? "Hebrew" : "English"} ·{" "}
								{m.accepted
									? "Agreed " +
										new Date(m.accepted * 1000).toLocaleDateString("en-GB", {
											timeZone: "Asia/Jerusalem",
										})
									: "No active consent"}
							</small>
						</div>
						<div>
							<b>
								{m.calls} calls · {m.search} searches
							</b>
							<small>Estimated ${m.usd.toFixed(3)}</small>
						</div>
						<div className="memberActions">
							{(m.status === "pending"
								? ["Approve", "Reject"]
								: m.status === "suspended"
									? ["Reactivate", "Remove"]
									: m.active || m.status === "consent"
										? ["Suspend", "Remove"]
										: []
							).map((label) => (
								<button
									type="button"
									key={label}
									disabled={import.meta.env.DEV || action.isPending}
									onClick={() => {
										if (
											window.confirm(
												label +
													" " +
													m.name +
													"?" +
													(label === "Remove"
														? " Confirm in Telegram to revoke access and erase history. Ledger and PDFs will remain."
														: label === "Suspend"
															? " This erases shared history."
															: ""),
											)
										)
											action.mutate({
												member: m.id,
												epoch: m.epoch,
												action: label.toLowerCase(),
											});
									}}
								>
									{label}
								</button>
							))}
						</div>
					</article>
				))
			)}
			{action.isError && (
				<p className="notice" role="alert">
					Change unavailable. Check assistant status and refresh members.
				</p>
			)}
			{action.isSuccess && (
				<p className="notice" role="status">
					Request queued. Access updates after processing.
				</p>
			)}
		</Panel>
	);
}
