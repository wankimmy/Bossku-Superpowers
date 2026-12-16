// BosskuAI session context. SessionStart on startup | resume | clear | compact.
//
// Report project context at startup. The global rules and prompt hook carry the task guidance.
import fs from "node:fs";
import path from "node:path";
import { pluginRoot, readStdinJson } from "./_lib.mjs";

// `bossku init` writes .bossku/DESIGN.md with this status line until the designer contract fills it in.
const STUB = /^Status: STUB\b/m;

// The first real design file, so an unfilled stub never hides the project's own DESIGN.md or design/DESIGN.md.
// With only a stub, say so: { rel, stub: true }. Keep the file list equal to DESIGN_FILES in bossku/init_project.py.
function designFile(cwd) {
  let stub = null;
  for (const rel of [".bossku/DESIGN.md", "DESIGN.md", "design/DESIGN.md"]) {
    const p = path.join(cwd, rel);
    try {
      if (!fs.statSync(p).isFile()) continue;
      if (!STUB.test(fs.readFileSync(p, "utf8").slice(0, 2000))) return { rel, stub: false };
      stub = stub || rel;
    } catch {
      /* next */
    }
  }
  return stub ? { rel: stub, stub: true } : null;
}

try {
  const input = await readStdinJson();
  const cwd = input.cwd || process.cwd();
  const root = pluginRoot(import.meta.url);
  const design = designFile(cwd);
  const memory = fs.existsSync(path.join(cwd, ".bossku", "memory"));
  const lines = [
    "[BosskuAI harness active]",
    `- Follow global Bossku rules and the task skill. If the rules are missing, read "${root}/AGENTS.md" for the response prefix and gates.`,
    !design
      ? "- No DESIGN.md in this repo. Beyond a one-off page, have the designer create .bossku/DESIGN.md."
      : design.stub
        ? `- ${design.rel} is still an unfilled stub. Beyond a one-off page, have the designer fill it in.`
        : `- Design source of truth: ${design.rel}.`,
    `- UI checks: node "${root}/scripts/layout-check.mjs" <url> and node "${root}/scripts/shot.mjs" <url>.`,
    memory ? "- Legacy project memory: .bossku/memory." : "- Project memory path: see `bossku memory-path`.",
  ];
  process.stdout.write(lines.join("\n") + "\n");
} catch {
  /* fail open */
}
process.exit(0);
