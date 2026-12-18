import { describe, expect, it } from "vitest";
import { dayKey, formatBytes, instantToZoned, zonedToInstant } from "./format";

describe("zonedToInstant", () => {
  it("reads a wall-clock time in the given zone", () => {
    expect(zonedToInstant("2026-12-01T10:00", "Asia/Kolkata")).toBe("2026-12-01T04:30:00.000Z");
    expect(zonedToInstant("2026-12-01T10:00", "UTC")).toBe("2026-12-01T10:00:00.000Z");
    expect(zonedToInstant("2026-12-01T10:00", "America/New_York")).toBe("2026-12-01T15:00:00.000Z");
  });

  it("uses daylight saving time on the right side of the change", () => {
    expect(zonedToInstant("2026-07-01T10:00", "America/New_York")).toBe("2026-07-01T14:00:00.000Z");
    expect(zonedToInstant("2026-03-08T12:00", "America/New_York")).toBe("2026-03-08T16:00:00.000Z");
  });

  it("round-trips with instantToZoned", () => {
    for (const zone of ["Asia/Kolkata", "Europe/London", "Pacific/Auckland", "America/Los_Angeles"]) {
      const iso = zonedToInstant("2026-10-25T01:30", zone);
      expect(zonedToInstant(instantToZoned(iso, zone), zone)).toBe(iso);
    }
  });
});

describe("instantToZoned", () => {
  it("shows an instant as local text in the zone", () => {
    expect(instantToZoned("2026-12-01T04:30:00.000Z", "Asia/Kolkata")).toBe("2026-12-01T10:00");
  });
});

describe("dayKey", () => {
  it("names the calendar day in the zone, not in UTC", () => {
    expect(dayKey("2026-12-01T22:00:00Z", "Asia/Kolkata")).toBe("2026-12-02");
    expect(dayKey("2026-12-01T22:00:00Z", "UTC")).toBe("2026-12-01");
  });
});

describe("formatBytes", () => {
  it("scales", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});
