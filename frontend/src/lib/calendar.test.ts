import { describe, expect, it } from "vitest";
import { addDays, addMonths, monthGrid, startOfWeek, weekDays } from "./calendar";

describe("calendar maths", () => {
  it("starts weeks on Monday", () => {
    expect(startOfWeek("2026-12-01")).toBe("2026-11-30"); // a Tuesday
    expect(startOfWeek("2026-11-30")).toBe("2026-11-30");
    expect(startOfWeek("2026-12-06")).toBe("2026-11-30"); // the Sunday
    expect(weekDays("2026-12-01")).toHaveLength(7);
  });

  it("adds days and months across boundaries", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2024-02-28", 2)).toBe("2024-03-01");
    expect(addMonths("2026-12-15", 1)).toBe("2027-01-01");
    expect(addMonths("2026-03-31", -1)).toBe("2026-02-01");
  });

  it("builds six whole weeks that contain the month", () => {
    const grid = monthGrid("2026-12-15");
    expect(grid).toHaveLength(42);
    expect(grid[0]).toBe("2026-11-30");
    expect(grid).toContain("2026-12-31");
    expect(grid).toContain("2026-12-01");
  });
});
