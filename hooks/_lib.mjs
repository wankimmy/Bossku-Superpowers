// Shared helpers for BosskuAI plugin hooks. Every hook is fail-open: any internal
// error exits 0 so a hook bug can never wedge a session.
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Reads one JSON message and stops when it is complete, after `wait` ms without new data, or after `limit` ms in all. Waiting for the end of the
// input instead would hold the hook until the host kills it whenever the host keeps the pipe open.
export function readStdinJson(wait = 3000, limit = 6000) {
  return new Promise((resolve) => {
    const chunks = [];
    let timer;
    const parse = () => JSON.parse(Buffer.concat(chunks).toString("utf8").replace(/^\uFEFF/, ""));
    const done = (value) => {
      clearTimeout(timer);
      clearTimeout(overall);
      process.stdin.removeAllListeners("data").removeAllListeners("end").on("error", () => {});
      process.stdin.pause();
      process.stdin.unref?.();
      resolve(value && typeof value === "object" ? value : {});
    };
    const finish = () => { try { done(parse()); } catch { done({}); } };
    const arm = () => { clearTimeout(timer); timer = setTimeout(finish, wait); };
    let closed = false;     // the last character that is not white space was a `}`
    arm();
    const overall = setTimeout(finish, limit);
    process.stdin.on("error", finish).on("end", finish).on("data", (chunk) => {
      chunks.push(chunk);
      arm();
      const last = chunk.toString("latin1").trimEnd().slice(-1);
      if (last) closed = last === "}";
      if (closed) try { done(parse()); } catch { /* more to come */ }
    });
  });
}

// Use native executables outside the hook and payload working directories.
export function which(bin, workspace, { platform = process.platform, dir } = {}) {
  const win = platform === "win32";
  const paths = win ? path.win32 : path.posix;
  const absolute = (p) => paths.isAbsolute(p) && (!win || paths.parse(p).root.length > 1);
  if (!absolute(bin) && paths.basename(bin) !== bin) return null;
  const roots = [process.cwd(), workspace, dir].filter(Boolean).map((p) => {
    let root;
    try { root = fs.realpathSync.native(p); } catch { root = paths.resolve(p); }
    // Hosts can launch in a subdirectory. A sibling bin/ in the same checkout
    // is just as untrusted as a binary next to the edited file.
    for (let dir = root; ; dir = paths.dirname(dir)) {
      if (fs.existsSync(paths.join(dir, ".git"))) root = dir;
      if (dir === paths.dirname(dir)) break;
    }
    return root;
  });
  const outside = (file) => roots.every((root) => {
    const rel = paths.relative(root, file);
    return paths.isAbsolute(rel) || rel === ".." || rel.startsWith(".." + paths.sep);
  });
  const name = win && !paths.extname(bin) ? bin + ".exe" : bin;
  if (win && paths.extname(name).toLowerCase() !== ".exe") return null;
  const candidates = absolute(name) ? [name] : (process.env.PATH || "").split(paths.delimiter)
    .map((dir) => dir.replace(/^"|"$/g, "")).filter(absolute).map((dir) => paths.join(dir, name));
  for (const candidate of candidates) {
    try {
      if (!outside(candidate)) continue;
      const file = fs.realpathSync.native(candidate);
      if (!outside(file) || !fs.statSync(file).isFile()) continue;
      if (win && paths.extname(file).toLowerCase() !== ".exe") continue;
      if (!win) fs.accessSync(file, fs.constants.X_OK);
      return file;
    } catch { /* missing or inaccessible candidate */ }
  }
  return null;
}

// The closure lives for one hook invocation. A changed command directory must
// get its own lookup because it also changes which PATH entries are trusted.
export function executableLookup(workspace, { platform = process.platform } = {}) {
  const cache = new Map();
  return (bin, dir) => {
    const key = JSON.stringify([bin, dir]);
    if (!cache.has(key)) cache.set(key, which(bin, workspace, { platform, dir }));
    return cache.get(key);
  };
}

export function emit(obj) {
  process.stdout.write(JSON.stringify(obj));
}

export function isOff(name) {
  const v = process.env[name];
  return v === "off" || v === "0" || v === "false";
}

// Split a shell command line into segments on &&, ||, ;, | and a lone & (not the &
// of 2>&1, <& or &>) so each simple command is judged on its own (a safe
// `git status && git reset --hard` still contains a destructive segment).
export function segments(cmd) {
  return String(cmd)
    .replace(/\r?\n/g, " ; ")
    .split(/\s*(?:&&|\|\||;|\||(?<![<>&])&(?![>&]))\s*/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function toPosix(p) {
  return String(p || "").replace(/\\/g, "/");
}

// The event log: one JSON line per gate decision in ~/.bosskuai/events.jsonl, so `bossku stats` can show what the
// gates did and whether a hook crashed (every hook fails open, so without this nobody would know). Same schema as
// bossku/events.py. Metadata only: no prompt, reply, command line or file path. Written only for a real session
// (the payload carries a session id), which keeps hand-run and test payloads out of the log. Never throws.
// Off switch: BOSSKU_EVENTS=off. BOSSKU_EVENTS_FILE names another file (tests).
const EVENTS_MAX_BYTES = 1_000_000;

// The project as a 12-hex key, so stats can be read per project without a path in the log. Equal to project_key()
// in bossku/events.py: the absolute path with forward slashes, no trailing slash, lowercased.
export function projectKey(cwd) {
  if (!cwd) return "";
  const norm = toPosix(path.resolve(String(cwd))).replace(/\/+$/, "").toLowerCase();
  return crypto.createHash("sha256").update(norm, "utf8").digest("hex").slice(0, 12);
}

// An error's text without what it may quote: the log holds no file path and no piece of a prompt, a reply or a
// command. A JSON or file error quotes its input, so anything in quotes goes, then anything that looks like a path.
export function errorText(e) {
  const text = e && e.message ? `${e.name || "Error"}: ${e.message}` : String(e);
  return text
    .replace(/(["'`])(?:(?!\1)[^\n]){0,400}\1/g, "<text>")
    .replace(/(?:[A-Za-z]:)?[\\/][^\s'"]+/g, "<path>")
    .slice(0, 200);
}

export function logEvent(input, hook, event, extra = {}) {
  try {
    if (isOff("BOSSKU_EVENTS")) return;
    const session = String((input && (input.session_id || input.conversation_id)) || "");
    if (!session) return;
    const file = process.env.BOSSKU_EVENTS_FILE || path.join(os.homedir(), ".bosskuai", "events.jsonl");
    fs.mkdirSync(path.dirname(file), { recursive: true });
    try {
      if (fs.statSync(file).size > EVENTS_MAX_BYTES) fs.renameSync(file, file + ".1"); // one older file is kept
    } catch {
      /* no file yet */
    }
    const line = JSON.stringify({ v: 1, ts: new Date().toISOString(), hook, event, session, project: projectKey(input.cwd), ...extra });
    fs.appendFileSync(file, line + "\n"); // one write per event, so two hooks at once do not cut each other's line
  } catch {
    /* a logging problem never breaks a hook */
  }
}

export function ext(filePath) {
  const p = toPosix(filePath).toLowerCase();
  if (p.endsWith(".blade.php")) return "blade.php";
  const base = p.split("/").pop() || "";
  if (base === "dockerfile" || base === "makefile") return base;
  const i = base.lastIndexOf(".");
  return i >= 0 ? base.slice(i + 1) : "";
}

// True when this module is the script node was started with. realpath on both sides
// so a junction or symlink invocation still counts, and a look-alike name
// (probe-guard.mjs importing guard.mjs) does not.
export function isMain(importMetaUrl) {
  try {
    const argv1 = process.argv[1];
    if (!argv1) return false;
    const self = fileURLToPath(importMetaUrl);
    return argv1 === self || fs.realpathSync.native(argv1) === fs.realpathSync.native(self);
  } catch {
    return false;
  }
}

// Folder that holds hooks/ and scripts/: the plugin env var when the host sets it,
// else derived from the calling module so settings.json installs get a real path too.
export function pluginRoot(importMetaUrl) {
  const env = process.env.CLAUDE_PLUGIN_ROOT;
  return toPosix(env || path.resolve(path.dirname(fileURLToPath(importMetaUrl)), ".."));
}

// Every spelling of a path, lowercased with forward slashes: as given, and resolved through links and
// 8.3 short names (a TEMP folder is often C:\Users\ADMINI~1\..., a file path usually is not).
function spellings(p) {
  const abs = path.resolve(p);
  let real = abs;
  try {
    real = fs.realpathSync.native(abs);
  } catch {
    /* does not exist (any more): the plain spelling only */
  }
  return [...new Set([abs, real].map((s) => toPosix(s).replace(/\/+$/, "").toLowerCase()))];
}

function within(p, dir) {
  const dirs = spellings(dir);
  return spellings(p).some((a) => dirs.some((d) => a === d || a.startsWith(d + "/")));
}

// Files that are not part of any project: Claude Code's own config folder (workflow scripts, memory, plans),
// the OS temp folder and Orca's per-chat visuals folder (ORCA_CHAT_SCRATCH_DIR). The hooks give them no syntax
// check, no lint and no "unverified edit". Narrow on purpose: /add-dir folders and sibling repos still count,
// and so does a session that works inside one of those folders itself (cwd under the same root).
export function isScratch(file, cwd) {
  try {
    if (!file || !path.isAbsolute(file)) return false;
    const here = cwd && path.isAbsolute(cwd) ? cwd : "";
    const roots = [path.join(os.homedir(), ".claude"), os.tmpdir()];
    const chat = process.env.ORCA_CHAT_SCRATCH_DIR || "";
    if (path.isAbsolute(chat)) roots.push(chat);
    return roots.some((root) => within(file, root) && !(here && within(here, root)));
  } catch {
    return false; // fail open: treat it as a normal file
  }
}
