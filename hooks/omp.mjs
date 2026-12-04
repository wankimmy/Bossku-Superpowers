// BosskuAI adapter for OMP (oh-my-pi), loaded as an OMP extension.
//
// OMP has no hook config like Claude Code or Codex, so this one extension does their jobs:
//   1. Guard: every bash call goes through guard.mjs (the same rules as Claude and Codex). An "ask" is refused,
//      because Orca auto-approves OMP's prompts. No tool may write to the control plane: the shared rules folder
//      (`rulesDir`) and the agent config folders (~/.omp/agent, ~/.claude, ~/.codex, ~/.bosskuai, ~/.ssh).
//   2. Spend cap: adds up the cost of each reply (replyCost). Warns at `warnCost`; at `maxCost` it blocks every
//      further tool call and stops the session. OMP knows a model's price only from ~/.omp/agent/models.yml.
//   3. Shared memory: adds `bossku memory-brief` for the session folder to the system prompt, so OMP starts with the
//      same vault notes as Claude and Codex.
//
// Settings: ~/.omp/agent/bossku.json {"rulesDir", "protect": [], "warnCost": 2, "maxCost": 8, "bossku": "<exe>"}.
// Install: ~/.omp/agent/extensions/bossku.ts containing `export { default } from "<file URL of this file>";`.
// Off switches: BOSSKU_GUARD=off (guard), BOSSKU_SPEND_CAP=off (cap), BOSSKU_OMP_BRIEF=off (memory brief).
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { isOff, toPosix } from "./_lib.mjs";
import { decide, isSecretFile, refusal } from "./guard.mjs";

const DEFAULTS = { rulesDir: "", protect: [], warnCost: 2, maxCost: 8, bossku: "bossku" };

export function loadConfig(home = os.homedir()) {
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(home, ".omp", "agent", "bossku.json"), "utf8"));
    return { ...DEFAULTS, ...(raw && typeof raw === "object" ? raw : {}) };
  } catch {
    return { ...DEFAULTS };
  }
}

const expandHome = (p, home) => String(p).replace(/^~(?=$|[\\/])/, home);

export function protectedRoots(cfg, home = os.homedir()) {
  const roots = [
    cfg.rulesDir,
    path.join(home, ".omp", "agent"),
    path.join(home, ".claude"),
    path.join(home, ".codex"),
    path.join(home, ".bosskuai"),
    path.join(home, ".ssh"),
    ...(Array.isArray(cfg.protect) ? cfg.protect : []),
  ];
  return [...new Set(roots.filter((r) => typeof r === "string" && r.trim()).map((r) => path.resolve(expandHome(r, home))))];
}

// Lower-case forward-slash spellings of a folder: C:/x, /c/x (Git Bash), ~/x, $HOME/x, %USERPROFILE%/x.
function spellings(root, home) {
  const abs = toPosix(root).replace(/\/+$/, "").toLowerCase();
  const out = new Set([abs]);
  const drive = abs.match(/^([a-z]):\/(.*)$/);
  if (drive) out.add(`/${drive[1]}/${drive[2]}`);
  const h = toPosix(home).replace(/\/+$/, "").toLowerCase();
  if (abs === h || abs.startsWith(h + "/")) {
    const rel = abs.slice(h.length); // "" or "/.claude"
    for (const prefix of ["~", "$home", "${home}", "%userprofile%", "$env:userprofile"]) out.add(prefix + rel);
  }
  return [...out];
}

function within(file, root) {
  const a = toPosix(path.resolve(file)).toLowerCase();
  const b = toPosix(root).replace(/\/+$/, "").toLowerCase();
  return a === b || a.startsWith(b + "/");
}

// Commands and code that can change files. A protected folder named next to one of these is refused.
const WRITES =
  /(>|\b(?:rm|mv|cp|tee|truncate|dd|touch|mkdir|rmdir|chmod|chown|ln|install|rsync|unzip|tar|sed|perl|awk|python3?|py|node|bun|deno|ruby|php|powershell|pwsh|cmd|bash|sh|zsh|git|set-content|add-content|out-file|new-item|remove-item|move-item|copy-item|rename-item|writefile\w*|appendfile\w*|open|write_text|write_bytes|unlink|rmtree|copyfile|move)\b)/i;

function mentionedRoot(text, roots, home) {
  const t = toPosix(String(text || "")).toLowerCase();
  return roots.find((r) => spellings(r, home).some((s) => t.includes(s))) || null;
}

const READ_ONLY_TOOLS = new Set(["read", "grep", "glob", "find", "ls", "lsp", "web_search", "fetch", "todo", "ask", "inspect_image"]);
const CODE_FIELDS = ["command", "code", "script"];

function pathsIn(value, depth = 0, out = []) {
  if (depth > 3 || out.length > 50) return out;
  if (typeof value === "string") {
    if (/[\\/]|^~/.test(value) && value.length < 1024 && !/\n/.test(value)) out.push(value);
  } else if (Array.isArray(value)) {
    for (const v of value) pathsIn(v, depth + 1, out);
  } else if (value && typeof value === "object") {
    for (const [k, v] of Object.entries(value)) if (!CODE_FIELDS.includes(k)) pathsIn(v, depth + 1, out);
  }
  return out;
}

const SECRET_STORES = /(?:^|\/)(?:auth\.json|agent\.db(?:-wal|-shm)?|credentials\.json|\.credentials\.json)$/i;

// The verdict for one OMP tool call: { block: true, reason } or null.
export function toolVerdict(toolName, input, cwd, cfg, home = os.homedir()) {
  if (isOff("BOSSKU_GUARD")) return null;
  const name = String(toolName || "").toLowerCase();
  const args = input && typeof input === "object" ? input : {};
  const roots = protectedRoots(cfg, home);
  const here = cwd || process.cwd();

  if (name === "bash") {
    const command = String(args.command || "");
    const verdict = decide(command, args.cwd || here);
    if (verdict) return { block: true, reason: refusal(verdict) };
  }
  for (const field of CODE_FIELDS) {
    const text = args[field];
    if (typeof text !== "string" || !text) continue;
    const root = mentionedRoot(text, roots, home);
    if (root && WRITES.test(text)) {
      return { block: true, reason: `BosskuAI guard denied: this ${name} call names the protected folder ${toPosix(root)} next to a command that can change files. OMP never edits the shared rules or agent config. Give the user the exact change to make instead.` };
    }
  }
  for (const raw of pathsIn(args)) {
    const file = path.resolve(here, expandHome(raw, home));
    if (SECRET_STORES.test(toPosix(file)) || isSecretFile(file)) {
      return { block: true, reason: `BosskuAI guard denied: ${toPosix(raw)} holds credentials. Never read, print or move tokens or keys.` };
    }
    if (READ_ONLY_TOOLS.has(name)) continue;
    const root = roots.find((r) => within(file, r));
    if (root) {
      return { block: true, reason: `BosskuAI guard denied: ${toPosix(raw)} is inside the protected folder ${toPosix(root)}. OMP never edits the shared rules or agent config. Give the user the exact change to make instead.` };
    }
  }
  return null;
}

// Adds up the cost of each reply in one session.
export class SpendMeter {
  constructor(warnCost, maxCost) {
    this.warnCost = Number(warnCost) || 0;
    this.maxCost = Number(maxCost) || 0;
    this.total = 0;
    this.warned = false;
    this.capped = false;
  }

  // Returns "warn" or "cap" the first time a limit is crossed, else null.
  add(cost) {
    const c = Number(cost);
    if (!Number.isFinite(c) || c <= 0) return null;
    this.total += c;
    if (this.maxCost > 0 && !this.capped && this.total >= this.maxCost) {
      this.capped = true;
      return "cap";
    }
    if (this.warnCost > 0 && !this.warned && this.total >= this.warnCost) {
      this.warned = true;
      return "warn";
    }
    return null;
  }
}

// The USD cost of one reply. OMP's own figure when it has one; otherwise tokens x the model's price per 1M tokens
// (OMP's Ollama provider counts tokens but always reports $0, so the price comes from ~/.omp/agent/models.yml).
export function replyCost(message, model) {
  const usage = message?.usage || {};
  const reported = Number(usage.cost?.total);
  if (Number.isFinite(reported) && reported > 0) return reported;
  const price = model?.cost;
  if (!price || (message?.model && model?.id && message.model !== model.id)) return 0;
  const part = (tokens, perMillion) => (Number(tokens) > 0 && Number(perMillion) > 0 ? (Number(tokens) * Number(perMillion)) / 1e6 : 0);
  return part(usage.input, price.input) + part(usage.output, price.output) + part(usage.cacheRead, price.cacheRead) + part(usage.cacheWrite, price.cacheWrite);
}

export function memoryBrief(cwd, cfg, run = execFileSync) {
  if (isOff("BOSSKU_OMP_BRIEF")) return "";
  try {
    const text = run(cfg.bossku || "bossku", ["memory-brief", "--project", cwd], {
      encoding: "utf8", timeout: 15000, stdio: ["ignore", "pipe", "ignore"], windowsHide: true,
    });
    return String(text || "").trim().slice(0, 12000);
  } catch {
    return "";
  }
}

const money = (n) => `$${n.toFixed(2)}`;

function notify(ctx, text, level) {
  try {
    ctx?.ui?.notify?.(text, level);
  } catch {
    // no UI in print mode
  }
}

export default function bosskuOmp(pi) {
  const cfg = loadConfig();
  const meter = new SpendMeter(cfg.warnCost, cfg.maxCost);
  const capOn = !isOff("BOSSKU_SPEND_CAP");
  let brief = null;

  pi.on("tool_call", async (event, ctx) => {
    if (capOn && meter.capped) {
      return { block: true, reason: `BosskuAI spend cap: this session has used ${money(meter.total)} of Ollama credit (limit ${money(meter.maxCost)}). Stop and report what is done; the user can start a new session.` };
    }
    return toolVerdict(event.toolName, event.input, ctx?.cwd, cfg) || undefined;
  });

  pi.on("message_end", async (event, ctx) => {
    const msg = event?.message;
    if (!capOn || !msg || msg.role !== "assistant") return;
    const hit = meter.add(replyCost(msg, ctx?.model));
    if (hit === "warn") notify(ctx, `BosskuAI spend: ${money(meter.total)} used this session (warns at ${money(meter.warnCost)}, stops at ${money(meter.maxCost)}).`, "warning");
    if (hit === "cap") {
      notify(ctx, `BosskuAI spend cap reached: ${money(meter.total)} of ${money(meter.maxCost)}. Tools are blocked and the session stops.`, "error");
      try {
        ctx?.abort?.();
      } catch {
        // the tool block still holds
      }
    }
  });

  pi.on("before_agent_start", async (event, ctx) => {
    if (brief === null) brief = memoryBrief(ctx?.cwd || process.cwd(), cfg);
    if (!brief) return undefined;
    return { systemPrompt: [...(event.systemPrompt || []), `# Shared vault memory (BosskuAI)\n\n${brief}`] };
  });
}
