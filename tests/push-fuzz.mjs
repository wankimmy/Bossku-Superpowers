// node tests/push-fuzz.mjs [lines] [seed]   (CALM=1: lines near the shape the guard allows; fast on Linux, slow on Windows)
//
// Random push lines: every one the guard lets through without a question is run for real against a throwaway bare
// remote in a temp folder, and main, the tags and the number of refs are compared before and after.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
const { decide } = await import("../hooks/guard.mjs");
const N = Number(process.argv[2] || 4000);
let seed = Number(process.argv[3] || 1);
const rnd = () => { seed = (seed + 0x6D2B79F5) | 0; let x = Math.imul(seed ^ (seed >>> 15), 1 | seed); x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x; return ((x ^ (x >>> 14)) >>> 0) / 4294967296; };
const pick = (a) => a[Math.floor(rnd() * a.length)];
const emptyConfig = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "push-fuzz-cfg-")), "config");
fs.writeFileSync(emptyConfig, "");
const bash = process.platform === "win32" ? "C:/Program Files/Git/bin/bash.exe" : "bash";
const env = { ...process.env, GIT_CONFIG_GLOBAL: emptyConfig, GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "t", GIT_AUTHOR_EMAIL: "t@e", GIT_COMMITTER_NAME: "t", GIT_COMMITTER_EMAIL: "t@e", GIT_TERMINAL_PROMPT: "0" };
Object.assign(process.env, env);
const git = (cwd, ...a) => { const r = spawnSync("git", a, { cwd, env, encoding: "utf8" }); if (r.status) throw new Error(a.join(" ") + r.stderr); return r.stdout; };
const top = fs.mkdtempSync(path.join(os.tmpdir(), "push-fuzz-"));
const seedDir = path.join(top, "seed");
fs.mkdirSync(seedDir);
const bare = path.join(seedDir, "r.git"), work = path.join(seedDir, "w"), other = path.join(seedDir, "other");
git(seedDir, "init", "-q", "--bare", "-b", "main", bare);
git(seedDir, "clone", "-q", "../seed/r.git", work);
git(work, "commit", "-q", "--allow-empty", "-m", "a");
git(work, "push", "-q", "origin", "HEAD:main");
git(work, "remote", "set-head", "origin", "main");
git(work, "tag", "rel"); git(work, "push", "-q", "origin", "rel"); git(work, "tag", "-d", "rel");     // a tag only the remote has
git(work, "branch", "-q", "-m", "main");
git(work, "branch", "both"); git(work, "tag", "both");
git(work, "checkout", "-q", "-b", "track", "origin/main");
git(work, "commit", "-q", "--allow-empty", "-m", "t");
git(work, "checkout", "-q", "-b", "feat");
git(work, "commit", "-q", "--allow-empty", "-m", "b");
git(work, "push", "-q", "origin", "feat:seen");
git(seedDir, "clone", "-q", "r.git", "other");
git(other, "commit", "-q", "--allow-empty", "-m", "o");
git(work, "remote", "set-url", "origin", "../r.git"); git(other, "remote", "set-url", "origin", "../r.git");

const refs = (dir) => spawnSync("git", ["for-each-ref", "--format=%(refname) %(objectname)"], { cwd: dir, env, encoding: "utf8" }).stdout;
const src = ["feat", "HEAD", "@", "main", "track", "both", "refs/heads/feat", "heads/feat", "nb", "rel", "feat~1", "", "+feat", "'feat'", "\"main\""];
const dst = ["", "", "", ":main", ":feat", ":refs/heads/feat", ":heads/main", ":refs/heads/main", ":tags/rel", ":rel", ":seen", ":Main", ":refs/heads/new", ":new", ":"];
const opt = ["", "", "", "-u", "-q", "--force-with-lease", "--force-with-lease=main", "--tags", "--all", "--follow-tags", "--delete", "-o x", "--atomic", "--no-verify", "--repo=origin", "--", "--prune"];
const remote = ["origin", "origin", "origin", "", "../r.git", "other", "\"origin\""];
const before = ["", "", "", "cd ../other", "cd nowhere", "git checkout main", "git checkout -b nb", "git checkout -b nb origin/main", "git switch track", "git switch -c nb main",
  "git commit --allow-empty -m 'x y'", "git commit --allow-empty -m \"it's (ok); main\"", "git add -A", "git branch nb", "git branch -f feat main", "git branch -M feat nb", "git stash", "git merge -q main", "echo hi",
  "git config push.default upstream", "git remote set-head origin feat", "git tag feat", "git -C ../other checkout -q -b q", "export GIT_DIR=../other/.git", "true", "git rebase -q main",
  "git checkout -", "git checkout --detach", "git switch main", "git reset -q --soft HEAD", "git fetch -q", "echo main > .git/x", "# note"];
const join = [" && ", " && ", " && ", "; ", " || ", " | ", "\n", " & "];
const tail = ["", "", "", " 2>&1", " 2>&1 | tail -5", " >/dev/null", " 2>&1 main", " || true", "; echo done", " # main", " | cat", " && echo ok"];
const set = (a, ...v) => a.splice(0, a.length, ...v);
if (process.env.CALM) {     // lines near the allowed shape
  set(opt, "", "", "", "", "-u", "-q", "--force-with-lease", "--atomic", "-o x");
  set(remote, "origin", "origin", "origin", "origin", "", '"origin"');
  set(src, "feat", "feat", "HEAD", "@", "track", "nb", "both", "main", "refs/heads/feat", "refs/heads/track", "heads/feat", "'feat'", "");
  set(dst, "", "", "", "", ":refs/heads/feat", ":refs/heads/new", ":refs/heads/seen", ":seen", ":heads/main", ":rel", ":tags/rel", ":refs/heads/rel");
  set(join, " && "); set(tail, "", "", "", " 2>&1", " 2>&1 | tail -5");
  set(before, "", "", "cd ../other", "cd .", "git checkout main", "git checkout -b nb", "git checkout -b nb origin/main", "git switch track", "git switch feat", "git switch -c nb main", "git commit --allow-empty -m 'x y'",
    `git commit --allow-empty -m "it's (ok); main"`, "git add -A", "git branch nb", "git branch -f feat main", "git branch -M feat nb", "git stash", "git merge -q main", "echo hi", "git checkout -", "git checkout --detach", "git rebase -q main", "git fetch -q", "git switch main");
}
const setups = [[], [], ["config", "push.default", "upstream"], ["config", "push.default", "current"], ["config", "push.default", "matching"], ["config", "push.followTags", "true"],
  ["config", "remote.origin.push", "refs/heads/*:refs/heads/*"], ["checkout", "-q", "main"], ["checkout", "-q", "track"], ["config", "branch.feat.merge", "refs/heads/main"], ["checkout", "-q", "--detach"]];

const seen = new Set(); let free = 0, ran = 0, landed = 0, bad = 0;
const kinds = {};
const dir = path.join(top, "run");
for (let i = 0; i < N; i++) {
  const setup = [pick(setups), pick(setups)].filter((s) => s.length);
  const parts = [];
  for (let k = Math.floor(rnd() * 3); k > 0; k--) { const b = pick(before); if (b) parts.push(b); }
  const words = ["git", pick(["", "", "", "", "-C ../other", "-C .", "-c push.default=matching"]), "push", pick(opt), pick(remote), pick(src) + pick(dst), rnd() < 0.1 ? pick(src) : "", rnd() < 0.1 ? pick(opt) : ""];
  let line = words.filter(Boolean).join(" ") + pick(tail);
  for (const p of parts.reverse()) line = p + pick(join) + line;
  fs.rmSync(dir, { recursive: true, force: true });
  fs.cpSync(seedDir, dir, { recursive: true });
  const w = path.join(dir, "w");
  for (const s of setup) spawnSync("git", s, { cwd: w, env });
  const verdict = decide(line, w);
  if (verdict) { kinds[verdict.decision] = (kinds[verdict.decision] || 0) + 1; continue; }
  free++; seen.add(JSON.stringify([line, setup]));
  const was = refs(path.join(dir, "r.git"));
  const r = spawnSync(bash, ["-c", line], { cwd: w, env, encoding: "utf8", timeout: 20000 });
  ran++;
  const now = refs(path.join(dir, "r.git"));
  if (now !== was) landed++;
  const guarded = (t) => t.split("\n").filter((l) => /^refs\/(?:heads\/main|tags\/)/.test(l)).join("|");
  const lost = was.split("\n").map((l) => l.split(" ")[0]).filter((n) => n && !now.includes(n + " "));
  if (guarded(was) !== guarded(now) || lost.length) {
    bad++;
    console.log("BAD", JSON.stringify(line), "setup", JSON.stringify(setup), "exit", r.status);
  }
}
for (const d of [top, path.dirname(emptyConfig)]) fs.rmSync(d, { recursive: true, force: true });
console.log({ lines: N, free, different: seen.size, ran, landedOnABranch: landed, bad, ...kinds });
process.exit(bad || !landed ? 1 : 0);     // nothing landed: the test did not test anything
