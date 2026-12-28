import { it, expect } from "vitest";
import { clock, shekel } from "./format";
it("uses Jerusalem daylight saving and signed agorot", () => {
	expect(clock("2026-07-01T10:00:00Z")).toBe("13:00:00");
	expect(shekel(-755)).toContain("7.55");
});
