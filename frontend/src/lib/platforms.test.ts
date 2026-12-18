import { describe, expect, it } from "vitest";
import { checkPost } from "./platforms";

describe("checkPost", () => {
  it("allows a short post", () => {
    expect(checkPost("Twitter", "hello", 0)).toEqual([]);
  });
  it("counts characters over the limit", () => {
    const [problem] = checkPost("Twitter", "x".repeat(285), 0);
    expect(problem?.text).toMatch(/5 characters over the 280 limit/);
  });
  it("needs media for Instagram", () => {
    expect(checkPost("Instagram", "hi", 0)[0]?.text).toMatch(/need an image or video/);
    expect(checkPost("Instagram", "hi", 1)).toEqual([]);
  });
  it("limits the number of files", () => {
    expect(checkPost("Twitter", "hi", 5)[0]?.text).toMatch(/allows 4 files/);
  });
});
