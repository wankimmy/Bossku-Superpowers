// Node tests for the OMP adapter. Run: node --test tests/omp.test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";

import bosskuOmp, { loadConfig, memoryBrief, protectedRoots, replyCost, SpendMeter, toolVerdict } from "../hooks/omp.mjs";

const HOME = fs.mkdtempSync(path.join(os.tmpdir(), "bossku-omp-home-"));
const PROJ = path.join(HOME, "proj");
const RULES = path.join(HOME, "vault", "Projects", "_global-rules");
fs.mkdirSync(PROJ, { recursive: true });
fs.mkdirSync(RULES, { recursive: true });
const CFG = { rulesDir: RULES, protect: [], warnCost: 2, maxCost: 8 };
const v = (tool, input) => toolVerdict(tool, input, PROJ, CFG, HOME);
const posix = (p) => p.replace(/\\/g, "/");

test("loadConfig: defaults when bossku.json is missing, values when present", () => {
  assert.deepEqual(loadConfig(HOME).maxCost, 8);
  fs.mkdirSync(path.join(HOME, ".omp", "agent"), { recursive: true });
  fs.writeFileSync(path.join(HOME, ".omp", "agent", "bossku.json"), JSON.stringify({ rulesDir: RULES, maxCost: 5 }));
  const cfg = loadConfig(HOME);
  assert.equal(cfg.maxCost, 5);
  assert.equal(cfg.warnCost, 2);
  assert.equal(cfg.rulesDir, RULES);
  fs.writeFileSync(path.join(HOME, ".omp", "agent", "bossku.json"), "{not json");
  assert.equal(loadConfig(HOME).maxCost, 8, "broken JSON falls back to defaults");
});

test("protectedRoots: rulesDir, the agent config folders and extra entries", () => {
  const roots = protectedRoots({ ...CFG, protect: ["~/notes"] }, HOME).map(posix);
  for (const want of [RULES, path.join(HOME, ".omp", "agent"), path.join(HOME, ".claude"), path.join(HOME, ".codex"), path.join(HOME, ".ssh"), path.join(HOME, "notes")]) {
    assert.ok(roots.includes(posix(path.resolve(want))), want);
  }
});

test("bash: guard.mjs denials and asks are refused", () => {
  assert.equal(v("bash", { command: "git reset --hard" })?.block, true);
  const push = v("bash", { command: "git push origin main" });
  assert.equal(push?.block, true, "an ask is refused: Orca auto-approves OMP prompts");
  assert.match(push.reason, /go-ahead|refused/i);
  assert.equal(v("bash", { command: "git status" }), null);
  assert.equal(v("bash", { command: "npm test" }), null);
});

test("bash: writes next to a protected folder are refused, reads are not", () => {
  const rel = posix(path.join(RULES, "agent-routing.md"));
  assert.equal(v("bash", { command: `echo x > "${rel}"` })?.block, true);
  assert.equal(v("bash", { command: "sed -i 's/a/b/' ~/.claude/CLAUDE.md" })?.block, true);
  assert.equal(v("bash", { command: "cp evil.yml $HOME/.omp/agent/config.yml" })?.block, true);
  assert.equal(v("bash", { command: "python -c \"open('C:/x')\" ~/.codex/AGENTS.md" })?.block, true);
  assert.equal(v("bash", { command: "cat ~/.claude/CLAUDE.md" }), null, "reading rules is fine");
  assert.equal(v("bash", { command: "ls ~/.omp/agent" }), null);
});

test("python/eval code that writes into a protected folder is refused", () => {
  assert.equal(v("python", { code: `open(r"${path.join(HOME, ".claude", "settings.json")}", "w").write("{}")` })?.block, true);
  assert.equal(v("python", { code: "print(1+1)" }), null);
});

test("file tools: writes inside protected folders are refused; project files and reads pass", () => {
  assert.equal(v("write", { path: path.join(RULES, "agent-routing.md"), content: "x" })?.block, true);
  assert.equal(v("edit", { path: "~/.omp/agent/config.yml", edits: [] })?.block, true);
  assert.equal(v("write", { path: path.join(HOME, ".claudex", "a.md"), content: "x" }), null, "look-alike names are not protected");
  assert.equal(v("write", { path: path.join(PROJ, "src", "app.ts"), content: "x" }), null);
  assert.equal(v("edit", { path: "src/app.ts" }), null, "relative paths resolve against the session folder");
  assert.equal(v("read", { path: path.join(RULES, "agent-routing.md") }), null, "reading rules is fine");
});

test("credential files are refused even to read tools", () => {
  assert.equal(v("read", { path: "~/.codex/auth.json" })?.block, true);
  assert.equal(v("read", { path: path.join(HOME, ".omp", "agent", "agent.db") })?.block, true);
  assert.equal(v("read", { path: path.join(PROJ, ".env") })?.block, true);
  assert.equal(v("read", { path: path.join(PROJ, ".env.example") }), null);
});

test("BOSSKU_GUARD=off switches the guard off", () => {
  process.env.BOSSKU_GUARD = "off";
  try {
    assert.equal(v("bash", { command: "git reset --hard" }), null);
  } finally {
    delete process.env.BOSSKU_GUARD;
  }
});

test("SpendMeter: warns once, caps once, ignores zero and junk", () => {
  const m = new SpendMeter(2, 8);
  assert.equal(m.add(0), null);
  assert.equal(m.add("x"), null);
  assert.equal(m.add(1.5), null);
  assert.equal(m.add(0.6), "warn");
  assert.equal(m.add(1), null);
  assert.equal(m.add(5), "cap");
  assert.equal(m.capped, true);
  assert.equal(m.add(1), null, "the cap fires once");
  assert.ok(Math.abs(m.total - 9.1) < 1e-9);
  const off = new SpendMeter(0, 0);
  assert.equal(off.add(100), null, "0 means no limit");
});

test("replyCost: OMP's figure when set, else tokens x the model price, 0 for another model or no price", () => {
  const flash = { id: "deepseek-v4.1-flash:1017", cost: { input: 0.3, output: 1.2, cacheRead: 0.006, cacheWrite: 0 } };
  const zero = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 };
  // the real reply from the live check: 13,891 input and 109 output tokens, cost reported as 0
  const reply = { role: "assistant", model: flash.id, usage: { input: 13891, output: 109, cacheRead: 0, cacheWrite: 0, cost: zero } };
  assert.ok(Math.abs(replyCost(reply, flash) - (13891 * 0.3 + 109 * 1.2) / 1e6) < 1e-12);
  assert.equal(replyCost({ ...reply, usage: { ...reply.usage, cost: { total: 0.5 } } }, flash), 0.5, "OMP's own figure wins");
  assert.equal(replyCost({ ...reply, model: "glm-5.3" }, flash), 0, "never price a reply with another model's price");
  assert.equal(replyCost(reply, { id: flash.id }), 0, "no price, no cost");
  assert.equal(replyCost(reply, undefined), 0);
  assert.ok(replyCost({ role: "assistant", usage: { input: 1e6, cacheRead: 1e6 } }, flash) > 0.3, "no model id on the reply: use the session model");
});

test("memoryBrief: passes the project folder, trims output, empty on failure or when off", () => {
  let seen;
  const brief = memoryBrief(PROJ, { bossku: "bk" }, (exe, args) => { seen = [exe, ...args]; return "  notes \n"; });
  assert.equal(brief, "notes");
  assert.deepEqual(seen, ["bk", "memory-brief", "--project", PROJ]);
  assert.equal(memoryBrief(PROJ, {}, () => { throw new Error("no bossku"); }), "");
  process.env.BOSSKU_OMP_BRIEF = "off";
  try {
    assert.equal(memoryBrief(PROJ, {}, () => "notes"), "");
  } finally {
    delete process.env.BOSSKU_OMP_BRIEF;
  }
});

test("extension: wires tool_call, message_end and before_agent_start; the cap blocks tools and aborts", async () => {
  const handlers = {};
  bosskuOmp({ on: (name, fn) => { handlers[name] = fn; } });
  assert.deepEqual(Object.keys(handlers).sort(), ["before_agent_start", "message_end", "tool_call"]);
  const ctx = { cwd: PROJ, aborted: 0, notes: [], abort() { this.aborted += 1; }, ui: { notify: (t, l) => ctx.notes.push(l) } };
  assert.equal(await handlers.tool_call({ toolName: "bash", input: { command: "git status" } }, ctx), undefined);
  assert.equal((await handlers.tool_call({ toolName: "bash", input: { command: "git reset --hard" } }, ctx))?.block, true);
  await handlers.message_end({ message: { role: "user", usage: { cost: { total: 50 } } } }, ctx);
  assert.equal(ctx.aborted, 0, "only assistant replies count");
  await handlers.message_end({ message: { role: "assistant", usage: { cost: { total: 100 } } } }, ctx);
  assert.equal(ctx.aborted, 1);
  assert.ok(ctx.notes.includes("error"));
  // a $0 reply is priced from the session model
  const handlers2 = {};
  bosskuOmp({ on: (name, fn) => { handlers2[name] = fn; } });
  const ctx2 = { cwd: PROJ, aborted: 0, abort() { this.aborted += 1; }, model: { id: "m", cost: { input: 1000, output: 0 } } };
  await handlers2.message_end({ message: { role: "assistant", model: "m", usage: { input: 9000, cost: { total: 0 } } } }, ctx2);
  assert.equal(ctx2.aborted, 1, "9000 tokens at $1000/1M is $9, over the $8 cap");
  const blocked = await handlers.tool_call({ toolName: "read", input: { path: "README.md" } }, ctx);
  assert.equal(blocked?.block, true);
  assert.match(blocked.reason, /spend cap/);
});
