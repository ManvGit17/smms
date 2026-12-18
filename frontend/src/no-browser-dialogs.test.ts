import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(name) && !name.endsWith(".test.ts") && !name.endsWith(".test.tsx") && !name.endsWith(".d.ts") ? [full] : [];
  });
}

describe("the interface never uses the browser's own dialogs or full reloads", () => {
  const files = sourceFiles(path.resolve(import.meta.dirname));
  it("has no alert(), confirm(), prompt() or location.reload()", () => {
    const hits = files.flatMap((f) =>
      readFileSync(f, "utf8")
        .split("\n")
        .map((line, i) => ({ f, i: i + 1, line }))
        .filter(({ line }) => /(^|[^.\w])(window\.)?(alert|confirm|prompt)\s*\(|location\.reload\s*\(/.test(line))
        .map(({ f: file, i, line }) => `${path.relative(process.cwd(), file)}:${i}: ${line.trim()}`),
    );
    expect(hits).toEqual([]);
  });
  it("has no inline style strings and no internal story codes", () => {
    const hits = files.flatMap((f) => {
      const text = readFileSync(f, "utf8");
      return [/style="/.test(text) ? `${f}: inline style attribute` : "", /\bUS-\d{3}\b/.test(text) ? `${f}: story code` : ""].filter(Boolean);
    });
    expect(hits).toEqual([]);
  });
});
