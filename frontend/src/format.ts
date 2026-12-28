export const clock = (t: string) =>
	new Date(t).toLocaleTimeString("en-GB", { timeZone: "Asia/Jerusalem" });
export const shekel = (agorot: number) =>
	new Intl.NumberFormat("en-IL", { style: "currency", currency: "ILS" }).format(
		agorot / 100,
	);
