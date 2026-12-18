// Fails when src/api/schema.d.ts does not match ../docs/openapi.json (CI runs this).
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "smms-api-"));
const out = join(dir, "schema.d.ts");
try {
  execFileSync("pnpm", ["exec", "openapi-typescript", "../docs/openapi.json", "-o", out], {
    stdio: "ignore",
    shell: true,
  });
  const fresh = readFileSync(out, "utf8").replace(/\r\n/g, "\n");
  const committed = readFileSync("src/api/schema.d.ts", "utf8").replace(/\r\n/g, "\n");
  if (fresh !== committed) {
    console.error("src/api/schema.d.ts is out of date. Run: pnpm run api:generate");
    process.exit(1);
  }
  console.log("API client types are up to date.");
} finally {
  rmSync(dir, { recursive: true, force: true });
}
