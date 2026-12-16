// BosskuAI destructive-command guard. PreToolUse on Bash | PowerShell.
//
// Denies the small set of commands that destroy uncommitted work, wipe data, or
// take down the runtime the agent is executing in, and tells the model to hand
// the command to the user with recovery steps instead of routing around it.
// Everything else is allowed (fail-open). Off switch: BOSSKU_GUARD=off.
//
// Manual test:
//   echo '{"tool_name":"Bash","tool_input":{"command":"git reset --hard"}}' | node hooks/guard.mjs
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { emit, errorText, isMain, isOff, logEvent, readStdinJson, segments, toPosix, executableLookup } from "./_lib.mjs";

// `git -C dir -c k=v --no-pager <verb>`: global options sit between git and the verb and hide it from RULES.
const GIT_GLOBAL = /\bgit((?:\s+(?:-C\s+(?:"[^"]*"|'[^']*'|\S+)|-c\s+(?:"[^"]*"|'[^']*'|\S+)|--no-pager|--git-dir(?:=|\s+)\S+|--work-tree(?:=|\s+)\S+|-P|--paginate))+)\s+/gi;

const TEMP_HINTS = [
  /(^|\/)tmp(\/|$)/i,
  /(^|\/)temp(\/|$)/i,
  /\$tmpdir/i,
  /scratchpad/i,
  /node_modules/i,
  /(^|\/)(dist|build|\.cache|\.next|\.nuxt|coverage)(\/|$)/i,
];

// `git restore` discards the working tree unless --staged/-S is the only target.
const restoreDiscards = (seg) =>
  /\bgit\s+restore\b/i.test(seg) && (!/\s(--staged|-S)(\s|$)/.test(seg) || /\s(--worktree|-W)(\s|$)/.test(seg));

// `git branch -D x`, `-d -f`, `-df`, `--delete --force`: delete + force in any order. Plain `-d` (merged only) is fine.
const branchForceDeletes = (seg) =>
  /\bgit\s+branch\b/i.test(seg) &&
  (/\s-[a-zA-Z]*D/.test(seg) ||
    (/\s(--delete|-[a-zA-Z]*d[a-zA-Z]*)(\s|$)/.test(seg) && /\s(--force|-[a-zA-Z]*f[a-zA-Z]*)(\s|$)/.test(seg)));

// `words` marks a rule judged only on the words the shell runs (wordDeny), so a search or a note about it passes.
// `perm` is the matching `permissions.deny` string(s) in ~/.claude/settings.json (the second layer).
// judge() ignores it; tests/hooks.test.mjs checks each one is covered by its own rule.
export const RULES = [
  // git: uncommitted work and history
  // the flag can follow other arguments: `git reset -q --hard`, `git reset HEAD~1 --hard`
  { re: /\bgit\s+reset\b[^]*\s--(hard|merge)\b/i, why: "destroys uncommitted changes", perm: ["Bash(git reset --hard:*)"] },
  // --force-with-lease / --force-if-includes are the safe forms; -f in any short cluster, --force and a +refspec are not
  { re: /\bgit\s+push\b[^]*(\s--force(?![-\w])|\s-[a-zA-Z]*f[a-zA-Z]*\b|\s["']?\+\S)/i, why: "overwrites remote history (use --force-with-lease if the user wants it)", perm: ["Bash(git push -f:*)"] },
  { re: /\bgit\s+clean\b[^]*(\s-[a-zA-Z]*f|\s--force\b)/i, why: "permanently deletes untracked files", perm: ["Bash(git clean -f:*)"] },
  { re: /\bgit\s+checkout\s+(?:[^\s-]\S*\s+)?(?:--|\.\/?)(\s|$)/i, why: "discards working-tree changes" },
  { re: /\bgit\s+(checkout|switch)\b[^]*\s(-f|--force|--discard-changes)(\s|$)/i, why: "discards working-tree changes" },
  { re: { test: restoreDiscards }, why: "discards working-tree changes (git restore --staged is fine)" },
  { re: { test: branchForceDeletes }, why: "force-deletes a branch and its unmerged commits" },
  { re: /\bgit\s+stash\s+(drop|clear)\b/i, why: "destroys stashed work" },
  { words: true, re: /\bgit\s+filter-(branch|repo)\b(?!\s+(?:--help|-h|--dry-run)\b)/i, why: "rewrites the whole history" },
  { words: true, re: /\bgit\s+reflog\s+(expire|delete)\b(?!\s+(?:--help|-h|--dry-run|-n)\b)/i, why: "deletes the reflog, the last way back to lost commits" },
  { words: true, re: /\bgit\s+gc\b[^]*\s--prune(=(now|all))(?![\w.-])/i, why: "deletes unreachable commits at once" },
  // runtime the agent may be executing inside
  { re: /\bdocker(-compose|\s+compose)\s+(down|stop|restart|rm|kill)\b/i, why: "stops or removes the running stack, possibly the one this session runs in", perm: ["Bash(docker compose down:*)", "Bash(docker-compose down:*)"] },
  { re: /\bdocker(?:\s+(?:--context|--host|-H|-c)(?:=|\s+)\S+)*\s+(system|volume|container|image)\s+prune\b/i, why: "prunes Docker state", perm: ["Bash(docker system prune:*)"] },
  { re: /\bdocker(?:\s+(?:--context|--host|-H|-c)(?:=|\s+)\S+)*\s+volume\s+rm\b/i, why: "deletes a Docker volume" },
  { re: /\bdocker(?:\s+(?:--context|--host|-H|-c)(?:=|\s+)\S+)*\s+(stop|kill)\b/i, why: "stops a running container" },
  { re: /\bdocker(?:\s+(?:--context|--host|-H|-c)(?:=|\s+)\S+)*\s+(container\s+)?rm\s+(?:[^]*\s)?(-[a-zA-Z]*f[a-zA-Z]*|--force)(?![\w-])/i, why: "force-removes a container" },
  { re: /(^|\s)(shutdown|reboot|halt|poweroff)(\s|$)/i, why: "restarts or halts the host" },
  { re: /\bsystemctl\s+(stop|restart|disable|mask)\b/i, why: "stops or disables a system service" },
  { re: /\b(kill\s+-9|kill\s+-KILL|pkill|killall|taskkill)\b/i, why: "force-kills processes" },
  { re: /\bStop-(Process|Service|Computer)\b|\bRestart-(Computer|Service)\b/i, why: "stops processes or services" },
  // data
  { re: /\bartisan\s+(migrate:fresh|migrate:reset|db:wipe)\b/i, why: "wipes the project database", perm: ["Bash(php artisan migrate:fresh:*)", "Bash(php artisan db:wipe:*)"] },
  { re: /\bprisma\s+migrate\s+reset\b|\brails\s+db:(drop|reset)\b|\bdrizzle-kit\s+drop\b/i, why: "drops the project database" },
  { re: /\b(drop\s+(database|schema|table)|truncate\s+table)\b/i, why: "destructive SQL" },
  { re: /\bflushall\b|\bflushdb\b/i, why: "wipes Redis" },
  // disk
  { re: /\bmkfs(\.\w+)?\b|\bdd\s+[^]*\bof=\/dev\//i, why: "formats or overwrites a device" },
  { re: /\b(chmod|chown)\s+-[a-zA-Z]*R[a-zA-Z]*\s+[^]*\s\/(\s|$)/i, why: "recursive permission change on /" },
];

// Clean-up of the shared test container (`<project>-check` and its compose containers) is the agent's own job, so the
// Docker rules above let it pass: stop, kill and rm, on this machine's Docker, every name spelled out. A container can
// be made again. A volume holds data, so `docker volume rm` and `rm -v` stay refused.
const CHECK_NAME = /^[\w.-]*[\w.]-check(?:-[\w.]+-\d+)?$/i;
function checkCleanup(line, whole) {
  if (/DOCKER_(?:HOST|CONTEXT)|\bcontext\s+use\b/i.test(whole)) return false;     // another machine's Docker
  const words = line.trim().split(/\s+/).filter((w) => !/^(?:[12]?>\/dev\/null|2>&1)$/.test(w));
  if (words.length > 60 || words.shift().toLowerCase() !== "docker") return false;
  if (/^container$/i.test(words[0] || "")) words.shift();
  if (!/^(?:stop|kill|rm)$/i.test(words.shift() || "")) return false;
  const names = words.filter((w, i) => !/^(?:-f|--force|-t|--time)$/.test(w) && !(/^\d+$/.test(w) && /^(?:-t|--time)$/.test(words[i - 1])));
  return names.length > 0 && names.every((w) => CHECK_NAME.test(w));
}

// Judged on the whole command line, not per segment: the pipe is the point.
const WHOLE_LINE_RULES = [
  { re: /\b(curl|wget|irm|iwr|Invoke-(WebRequest|RestMethod))\b[^]*\|\s*(sudo\s+)?(bash|sh|zsh|iex|Invoke-Expression|powershell|pwsh)\b/i, why: "pipes a remote script into a shell (supply-chain risk)" },
];

// Legitimate but consequential: the work leaves this machine, reaches users, or changes live infrastructure. AGENTS.md
// says a push to main, a merge, a PR and a release wait for the user's go-ahead, so the host asks instead of refusing
// (a skill's `allowed-tools` cannot skip it). A push to a PR branch runs (see pushAsk). A deny rule above wins over these. Off switch for an approved autonomous loop:
// BOSSKU_GUARD_ASK=off.
//
// Ask rules read the command the shell runs, word by word (see commands() and parseCommand() below): the program at
// the start of each simple command and its subcommand words, with options and their values in between allowed
// (`kubectl -n prod delete`, `gh -R o/r pr merge`). Quoted text, a heredoc body or a `grep` pattern that mentions
// `git push` is not a push. `--dry-run` and `--help` never ask.
const WRITE_METHOD = /^(?:POST|PUT|PATCH|DELETE)$/i;
// REST endpoints where a write merges, moves a branch, cuts a release, starts a deploy or changes the repository's
// settings or branch protection.
const API_TARGET = /(?:^|\/)(?:merges?|git\/refs|releases|dispatches|deployments|protection)(?:[/?]|$)|\/repository\/(?:branches|tags)(?:[/?]|$)|^\/?repos\/[^/]+\/[^/?]+\/?$/i;
const GRAPHQL_WRITE = /\b(?:merge\w*|enable\w*AutoMerge|delete\w*|updateRefs?|createRef|archiveRepository|transferRepository|closePullRequest|createPullRequest)\s*\(/i;

// `gh api` / `glab api` calls that merge, move a ref, publish a release, dispatch a workflow or delete. Reading, and
// writes such as resolving a review thread or a comment, stay quiet.
function apiWrite(p) {
  let method = null;
  let fields = false;
  for (let k = 0; k < p.args.length; k++) {
    const w = p.args[k];
    const m = /^(?:-X|--method)(?:=?(.+))?$/.exec(w);
    if (m) method = m[1] !== undefined ? m[1] : p.args[k + 1] || "";
    else if (/^(?:-[fF]|--(?:raw-)?field|--input)(?:=|$)|^-[fF]\S/.test(w)) fields = true;
  }
  if (method !== null && /^DELETE$/i.test(method)) return true;
  // the endpoint is a path, not a header value such as `Accept: application/vnd.github+json`
  const endpoint = p.seq.slice(1).find((w) => /^\/?[\w.-]+\//.test(w) || w.toLowerCase() === "graphql") || "";
  if (endpoint.toLowerCase() === "graphql") return /\bmutation\b/i.test(p.args.join(" ")) && GRAPHQL_WRITE.test(p.args.join(" "));
  const writes = method !== null ? WRITE_METHOD.test(method) : fields;   // gh and glab POST when fields are given
  return writes && API_TARGET.test(endpoint);
}

const vercelProd = (p) => !/^(?:build|pull|env|dev|logs|inspect|ls|list)$/i.test(p.seq[0] || "") && (
  hasFlag(p, /^--prod$|^--target=production$/i) || (hasFlag(p, /^--target$/) && p.seq.some((w) => w.toLowerCase() === "production")));

export const ASK_RULES = [
  { tools: ["git"], paths: [["subtree", "push"]], why: "pushes commits to a remote" },
  { tools: ["gh"], paths: [["pr", "create"], ["pr", "merge"]], why: "opens or merges a pull request" },
  { tools: ["glab"], paths: [["mr", "create"], ["mr", "merge"]], why: "opens or merges a merge request" },
  { tools: ["gh"], paths: [["repo", "delete"], ["repo", "archive"], ["repo", "rename"], ["release", "create"], ["release", "delete"], ["release", "upload"], ["workflow", "run"]], why: "changes a GitHub repository or release, or starts a workflow" },
  { tools: ["gh"], paths: [["repo", "create"]], when: (p) => hasFlag(p, /^--push$/), why: "creates a repository and pushes to it" },
  { tools: ["gh", "glab"], paths: [["api"]], when: apiWrite, why: "writes through the GitHub or GitLab API (a merge, a ref, a release, a dispatch or a delete)" },
  { tools: ["npm", "pnpm", "bun", "cargo", "poetry", "uv", "hatch", "flit"], paths: [["publish"]], why: "publishes a package" },
  { tools: ["yarn"], paths: [["publish"], ["npm", "publish"]], why: "publishes a package" },
  { tools: ["twine"], paths: [["upload"]], why: "publishes a package" },
  { tools: ["gem"], paths: [["push"]], why: "publishes a package" },
  { tools: ["npx", "bunx", "pnpx"], paths: [["semantic-release"], ["release-it"]], why: "publishes a release" },
  { tools: ["docker", "podman"], paths: [["push"], ["image", "push"], ["compose", "push"]], why: "publishes an image" },
  { tools: ["docker-compose"], paths: [["push"]], why: "publishes an image" },
  { tools: ["docker", "podman"], paths: [["build"], ["buildx", "build"], ["image", "build"]], when: (p) => hasFlag(p, /^--push$/), why: "publishes an image" },
  { tools: ["eas"], paths: [["submit"], ["update"]], why: "submits an app to a store or pushes an over-the-air update to users" },
  { tools: ["eas"], paths: [["build"]], when: (p) => hasFlag(p, /^--auto-submit/), why: "submits an app to a store" },
  { tools: ["fastlane"], paths: [["deliver"], ["supply"], ["pilot"]], why: "submits an app to a store" },
  { tools: ["vercel"], when: vercelProd, why: "deploys to production" },
  { tools: ["vercel"], paths: [["promote"]], why: "deploys to production" },
  { tools: ["netlify"], paths: [["deploy"]], when: (p) => hasFlag(p, /^--prod(?:=|$)/), why: "deploys to production" },
  { tools: ["firebase", "fly", "flyctl", "serverless", "sls"], paths: [["deploy"]], why: "deploys to production" },
  { tools: ["wrangler"], paths: [["deploy"], ["publish"], ["pages", "deploy"], ["pages", "publish"]], why: "deploys to production" },
  { tools: ["railway"], paths: [["up"]], why: "deploys to production" },
  { tools: ["terraform", "tofu"], paths: [["apply"], ["destroy"]], why: "changes or destroys live infrastructure" },
  { tools: ["pulumi"], paths: [["up"], ["destroy"]], why: "changes or destroys live infrastructure" },
  { tools: ["cdk"], paths: [["deploy"], ["destroy"]], why: "changes or destroys live infrastructure" },
  { tools: ["kubectl"], paths: [["delete"]], why: "deletes live infrastructure" },
  { tools: ["helm"], paths: [["uninstall"], ["delete"]], why: "removes a live release" },
  { tools: ["aws"], paths: [["s3", "rm"], ["s3", "rb"], [/^[\w-]+$/, /^(?:delete|terminate)-/i]], why: "deletes cloud resources" },
  { tools: ["gcloud", "az"], when: (p) => p.seq.some((w) => /^delete(?:-|$)/i.test(w)), why: "deletes cloud resources" },
];

// In front of the verb: `sudo`, `env FOO=1`, `nohup`, `time`, an option, or the verb's own folder (/bin/rm).
const WRAP = "(?:(?:sudo|env|command|nohup|time|exec)\\s+|-\\S+\\s+|\\w+=\\S*\\s+)*(?:[\\w.:~-]*[\\\\/])*";
const RM_RE = new RegExp(`^${WRAP}(rm|Remove-Item|ri|rd|rmdir|del|erase)\\b(.*)$`, "i");
const FIND_RE = new RegExp(`^${WRAP}find\\s+(.*?)\\s-(?:delete|exec\\s+(?:\\S*[\\\\/])?rm)\\b`, "i");
// `bash -c '...'`, `pwsh -Command "..."`, `cmd /c ...`: the quoted body is a command line of its own.
const NESTED = new RegExp(`^${WRAP}(?:bash|sh|zsh|dash|ksh|powershell|pwsh|cmd)(?:\\.exe)?\\s(?:[^]*?\\s)?(?:-[a-z]*c|-command|\\/c)\\s+([^]*)$`, "i");
const unquote = (t) => t.replace(/["']/g, ""); // all quotes, so "$HOME"/x and '~'/x expand like "$HOME/x"

function rmTargets(seg) {
  // rm -r <targets>, Remove-Item -Recurse <targets>, rd /s /q <target>, del /s /q
  const m = seg.match(RM_RE);
  if (!m) return null;
  const verb = m[1].toLowerCase();
  const rest = m[2];
  // Remove-Item has no other parameter that starts with r, so -r, -rec and -Recurse all mean recursive.
  const psRecurse = /(^|\s)-r[a-z]*(\s|:|$)/i.test(rest);
  const recursive =
    (verb === "rm" && (/(^|\s)-[a-zA-Z]*r[a-zA-Z]*(\s|$)/i.test(rest) || /--recursive/.test(rest))) ||
    ((verb === "remove-item" || verb === "ri") && psRecurse) ||
    ((verb === "rd" || verb === "rmdir" || verb === "del" || verb === "erase") && (/\/s/i.test(rest) || psRecurse));
  if (!recursive) return null;
  return rest
    .split(/\s+/)
    .filter((t) => t && !t.startsWith("-") && !/^\/[sq]$/i.test(t))
    .map(unquote);
}

// find <paths> [tests] -delete | -exec rm: the paths are what gets wiped. `find . -name x -delete` stays inside the project.
function findTargets(seg) {
  const m = seg.match(FIND_RE);
  if (!m) return null;
  const words = m[1].split(/\s+/).filter(Boolean);
  const at = words.findIndex((t) => /^[-(!]/.test(t));
  const paths = at < 0 ? words : words.slice(0, at);
  return paths.filter((t) => !(at >= 0 && t === ".")).map(unquote);
}

const HOME = toPosix(os.homedir()).replace(/\/+$/, "");
// ~, $HOME, ${HOME}, $USERPROFILE, $env:USERPROFILE, $env:HOME, %USERPROFILE% at the start of a path
const HOME_TOKEN = /^(?:~|\$\{?(?:HOME|USERPROFILE)\}?|\$env:(?:USERPROFILE|HOME)|%USERPROFILE%)(?=\/|$)/i;
const under = (p, dir) => !!dir && p.toLowerCase().startsWith(dir.toLowerCase() + "/");
// A folder that is a protected root or a home itself: /etc, /usr, C:/Windows, /home, C:/Users, and one user's folder
// directly below the last three. Never a project, so "inside cwd" means nothing there.
const ROOT_DIR = /^(\/(bin|boot|dev|etc|lib|lib64|opt|proc|root|sbin|sys|usr|var)|[a-zA-Z]:\/(Windows|Program Files|ProgramData)|(\/(home|Users)|[a-zA-Z]:\/Users)(\/[^/]+)?)$/i;
const broad = (p) => p.length < 2 || /^[a-zA-Z]:$/.test(p) || p.toLowerCase() === HOME.toLowerCase() || ROOT_DIR.test(p);
const TMP = toPosix(os.tmpdir()).replace(/\/+$/, "");

function dangerousTarget(t, cwd) {
  let n = toPosix(t).replace(/\/+$/, "");
  if (n === "" || n === "/" || n === "~" || n === "." || n === ".." || n === "*" || n === "/*" || n === "~/*") return true;
  const c = toPosix(cwd).replace(/\/+$/, "");
  const viaHome = HOME_TOKEN.test(n);
  if (viaHome && HOME) n = n.replace(HOME_TOKEN, HOME);
  if (viaHome && (n === HOME || n === HOME + "/*")) return true;
  if (/^\$(HOME|USERPROFILE|APPDATA|LOCALAPPDATA)\/?$/i.test(n)) return true;
  if (/^[a-zA-Z]:\/?$/.test(n)) return true;
  if (/(^|\/)\.git$/.test(n)) return true;
  if (/^\.\.\//.test(n)) return true;
  // A `..` after the start can climb out of the project (or out of a temp dir), so an absolute path with one is never allowed.
  if ((viaHome || /^\/|^[a-zA-Z]:\//.test(n)) && /\/\.\.(\/|$)/.test(n)) return true;
  // A project path spelled with ~ or $HOME is the project, but only when cwd is strictly under home.
  if (viaHome && under(n, c) && under(c, HOME)) return false;
  const absolute = /^\//.test(n) || /^[a-zA-Z]:\//.test(n);
  // The project (and the OS temp folder) usually sit under /home, /Users or C:/Users, so they are allowed before
  // those roots are refused. Neither is allowed when it is a home or system folder itself (`cd ~ && rm -rf ~/x`).
  if (absolute && under(n, c) && !broad(c)) return false;
  if (absolute && under(n, TMP) && !broad(TMP)) return false;
  // Only what is inside the temp folder is scratch: on Linux it is /tmp itself, which matches the hints below.
  if (absolute && (n.toLowerCase() === TMP.toLowerCase() || /^\/(tmp|temp)$/i.test(n))) return true;
  if (/^(\/(bin|boot|dev|etc|lib|lib64|opt|proc|root|sbin|sys|usr|var|home|Users))(\/|$)/i.test(n)) return true;
  if (/^[a-zA-Z]:\/(Windows|Program Files|Users)(\/|$)/i.test(n)) return true;
  if (absolute) {
    if (TEMP_HINTS.some((re) => re.test(n))) return false;
    if (under(n, c)) return false;
    return true; // absolute path outside the project and not a temp dir
  }
  return false;
}

// Files that hold credentials. Example, sample and template copies of .env are meant to be committed, and so is
// dotenv-vault's encrypted .env.vault; `.env.d.ts` and `.env.mjs` are source code that reads env vars.
const ENV_NOT_SECRET = /\.(?:example|sample|template|dist|defaults?|vault|[cm]?[jt]sx?|py|rb|php|go|rs|sh|md)$/i;
// A credential whatever is inside.
const SECRET_NAME = /^(?:id_(?:rsa|dsa|ecdsa|ed25519)|[^/]+\.(?:p12|pfx|jks)|secrets\.json|credentials\.json|creds\.md|[._]netrc|\.pgpass)$/i;
// A credential only when the content says so: a public CA bundle or a Keynote .key is fine, a private key is not.
const SECRET_BY_CONTENT = [
  { name: /\.(?:pem|key)$/i, content: /PRIVATE KEY-----/, unreadable: true },
  // `_authToken=${NPM_TOKEN}` reads the token from the environment: that file is meant to be committed.
  { name: /^\.(?:npmrc|pypirc)$/i, content: /_auth(?:Token)?\s*=\s*(?!\$\{?\w)\S|^\s*password\s*[=:]\s*(?!\$\{?\w)\S/im, unreadable: false },
];

function readHead(file) {
  try {
    const fd = fs.openSync(file, "r");
    try {
      const buf = Buffer.alloc(64 * 1024);
      return buf.toString("latin1", 0, fs.readSync(fd, buf, 0, buf.length, 0));
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return null;
  }
}

// `read(file)` returns the file's text or null; by default the file is read from the current folder.
export function isSecretFile(file, read = readHead) {
  const posix = toPosix(file).replace(/\/+$/, "");
  const base = posix.split("/").pop() || "";
  if (/^\.env(?:\..+)?$/i.test(base)) return !ENV_NOT_SECRET.test(base);
  if (SECRET_NAME.test(base) || /(?:^|\/)\.aws\/credentials$/i.test(posix)) return true;
  if (/\.keystore$/i.test(base)) return base.toLowerCase() !== "debug.keystore"; // Android's shared debug key
  const rule = SECRET_BY_CONTENT.find((r) => r.name.test(base));
  if (!rule) return false;
  const text = read(file);
  return text === null ? rule.unreadable : rule.content.test(text);
}

// git's own answer as text, or null on any failure (no git, not a repo, timeout).
// One budget per hook call keeps all lookups inside the 10 s hook timeout.
function budgetedGit(workspace, totalMs = 6000) {
  const lookup = executableLookup(workspace);
  const end = Date.now() + totalMs;
  return (args, cwd) => {
    const left = end - Date.now();
    if (left < 250) return null;
    try {
      const executable = lookup("git", cwd);
      if (!executable) return null;
      return execFileSync(executable, ["-c", "core.fsmonitor=false", ...args], {
        cwd, encoding: "utf8", timeout: Math.min(2500, left), maxBuffer: 256 * 1024 * 1024,
        stdio: ["ignore", "pipe", "ignore"], windowsHide: true,
      });
    } catch {
      return null;
    }
  };
}
const nulList = (text) => text.split("\0").filter(Boolean);

// Git Bash spells C:\x as /c/x (Cygwin as /cygdrive/c/x); Node on Windows would read that as \c\x on this drive.
export function nativePath(p) {
  if (process.platform !== "win32") return p;
  const m = toPosix(p).match(/^(?:\/cygdrive)?\/([a-zA-Z])(?:\/(.*))?$/);
  return m ? `${m[1].toUpperCase()}:/${m[2] || ""}` : p;
}
const resolveDir = (base, p) => path.resolve(base, nativePath(HOME_TOKEN.test(p) && HOME ? p.replace(HOME_TOKEN, HOME) : p));

// `cd x`, `cd /d x`, `Set-Location -Path x`, `pushd x`: the folder, or null when it cannot be known (`cd "$(...)"`).
const CD_RE = /^(?:cd|chdir|pushd|Set-Location|sl)$/i;
function cdTarget(words) {
  for (const raw of words) {
    if (/^\d*[<>]|^&>/.test(raw)) break; // a redirection ends the arguments
    if (raw === "-") return null; // `cd -`: the previous folder
    if (/^(?:\/d|-(?:Path|LiteralPath|L|P|e|@)|--)$/i.test(raw)) continue;
    if (!HOME_TOKEN.test(raw) && /[$`%]/.test(raw)) return null;
    return raw;
  }
  return "~";
}

// Where git would run for this segment: the folder from `cd` earlier on the line, then `git -C x`. `--git-dir` and
// `--work-tree` are passed through as they are. `base` is the folder ls-files paths are relative to: the work tree
// when the command runs outside it, else the folder git runs in.
function gitContext(words, dir) {
  const pre = [];
  let workTree = null;
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    const opt = /^--(git-dir|work-tree)(?:=(.*))?$/s.exec(w);
    if (w === "-c" || w === "--namespace" || w === "--config-env") { i++; continue; }
    if (w === "-C" && words[i + 1]) dir = resolveDir(dir, words[++i]);
    else if (opt && (opt[2] !== undefined || words[i + 1])) {
      const value = nativePath(opt[2] !== undefined ? opt[2] : words[++i]);
      pre.push(`--${opt[1]}=${value}`);
      if (opt[1] === "work-tree") workTree = path.resolve(dir, value);
    }
  }
  const inside = workTree && (dir === workTree || dir.toLowerCase().startsWith(workTree.toLowerCase() + path.sep));
  return { dir, pre, base: workTree && !inside ? workTree : dir };
}

// `git add` and `git commit` that would put a credential file into history. Only files that become tracked count:
// a file the repo already tracks is not a new leak, and a fixture that is already committed stays editable.
function secretCommit(verb, args, globals, dir, inspect) {
  const git = (args, cwd) => {
    const text = inspect(args, cwd);
    if (typeof text !== "string") throw new Error("incomplete Git inspection");
    return text;
  };
  if (verb === "add") {
    const opts = [];
    const specs = [];
    let endOfOpts = false;
    for (const w of args) {
      if (!endOfOpts && w === "--") endOfOpts = true;
      else if (!endOfOpts && w.startsWith("-")) opts.push(w);
      else specs.push(w);
    }
    const has = (long, short) => opts.some((o) => o === long || (short && new RegExp(`^-[a-zA-Z]*${short}[a-zA-Z]*$`).test(o)));
    if (has("--dry-run", "n")) return null;
    // -u stages tracked files only; -p, -i and -e only edit hunks of tracked files.
    if (!has("--all", "A") && (has("--update", "u") || has("--patch", "p") || has("--interactive", "i") || has("--edit", "e"))) return null;
    if (dir === null) throw new Error("unknown Git directory");
    const ctx = gitContext(globals, dir);
    const readHere = (f) => readHead(path.resolve(ctx.base, nativePath(f)));
    const named = specs.filter((s) => !/[*?[]/.test(s) && isSecretFile(s, readHere));
    if (named.length) {
      // ls-files prints paths relative to the folder it runs in, so compare in that form.
      const rel = (s) => toPosix(path.relative(ctx.dir, path.resolve(ctx.dir, nativePath(s))));
      const tracked = new Set(nulList(git([...ctx.pre, "ls-files", "-z", "--", ...named], ctx.dir)).map(toPosix));
      const fresh = named.filter((s) => !tracked.has(rel(s)));
      if (fresh.length) return { files: fresh, staged: false };
    }
    if (!specs.length && !has("--all", "A")) return null; // bare `git add` adds nothing
    const force = has("--force", "f");
    const list = [...ctx.pre, "ls-files", "--others", ...(force ? [] : ["--exclude-standard"]), "-z", "--", ...(specs.length ? specs : [":/"])];
    const hits = nulList(git(list, ctx.dir)).filter((f) => isSecretFile(f, readHere));
    return hits.length ? { files: hits, staged: false } : null;
  }
  if (verb === "commit") {
    // A commit message, option value or filename can itself be "--dry-run".
    for (let i = 0; i < args.length && args[i] !== "--"; i++) {
      if (args[i] === "--dry-run") return null;
      if (/^(?:-[a-zA-Z]*[mFCct]|--(?:message|file|reuse-message|reedit-message|template|author|date|cleanup|fixup|squash|trailer|pathspec-from-file))$/.test(args[i])) i++;
    }
    if (dir === null) throw new Error("unknown Git directory");
    const ctx = gitContext(globals, dir);
    // diff --name-only prints paths from the repo root, and `:path` reads that path from the index.
    const readStaged = (f) => git([...ctx.pre, "cat-file", "-p", `:${f}`], ctx.dir);
    const added = nulList(git([...ctx.pre, "diff", "--cached", "--name-only", "--diff-filter=A", "-z"], ctx.dir));
    const hits = added.filter((f) => isSecretFile(f, readStaged));
    return hits.length ? { files: hits, staged: true } : null;
  }
  return null;
}

// After `cd <to>`: the new folder, or null (unknown) when `to` cannot be known or is relative to an unknown folder.
function moveTo(here, to) {
  if (to === null) return null;
  const expanded = HOME_TOKEN.test(to) && HOME ? to.replace(HOME_TOKEN, HOME) : to;
  if (here === null && !path.isAbsolute(nativePath(expanded))) return null;
  return resolveDir(here || process.cwd(), to);
}

// `cwd` is the project, used to judge deletes. `dir` is where the commands run after a `cd` on the line, used only
// for git lookups; null means the target directory is unknown. `git` runs git (a
// parameter so tests can stand in for it).
export function judge(command, cwd, git = budgetedGit(cwd), dir = cwd) {
  return rawDeny(command, cwd) || wordDeny(command, cwd, git, dir === undefined ? process.cwd() : dir);
}

function rawDeny(command, cwd) {
  const whole = String(command || "");
  for (const rule of WHOLE_LINE_RULES) {
    if (rule.re.test(whole)) return { rule: whole.trim().slice(0, 160), why: rule.why };
  }
  for (const seg of segments(command)) {
    const bare = seg.replace(GIT_GLOBAL, "git "); // RULES see the verb; rmTargets keeps the raw text
    const cleanup = checkCleanup(bare, whole);
    for (const rule of RULES) {
      if (!cleanup && !rule.words && rule.re.test(bare)) return { rule: seg, why: rule.why };
    }
    const targets = rmTargets(seg) || findTargets(seg);
    if (targets) {
      const bad = targets.find((t) => dangerousTarget(t, cwd));
      if (bad) return { rule: seg, why: `recursive delete of ${JSON.stringify(bad)} (outside the project or a protected path)` };
    }
    const nested = seg.match(NESTED);
    if (nested) {
      const body = nested[1].replace(/^["']/, "").replace(/["']$/, "");
      const hit = rawDeny(body, cwd);
      if (hit) return { rule: seg, why: hit.why };
    }
  }
  return null;
}

// The simple commands of a command line, each as its words. Splits at unquoted ; & && || | ( ) { } and line breaks; a
// quoted string is one word without its quotes. Heredoc bodies are input, not commands, so they are dropped; `$(...)`
// and backtick bodies run even inside double quotes, so they come back as commands of their own. One pass, so a long
// line costs linear time.
const HEREDOC = /(<<-?[ \t]*(["']?)([\w.-]+)(?![\w.-])\2)([^\n]*)\n([^]*?)\n[ \t]*\3[ \t]*\r?(?=\n|$)/g;
// Characters a backslash escapes outside quotes. Before anything else (`C:\tools\git.exe`) it is a Windows path separator.
const ESCAPABLE = new Set([..."\"'\\$`;&|()<>{} \t"]);
// Where each `(` closes, found in one pass, so unbalanced input stays linear.
function closers(text) {
  const close = new Map();
  const open = [];
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "(") open.push(i);
    else if (text[i] === ")" && open.length) close.set(open.pop(), i);
  }
  return close;
}
export function commands(line, depth = 0) {
  const nested = [];
  const raw = String(line);
  // A heredoc fed to a shell (`bash <<EOF`, `ssh host <<EOF`) is a script after all. Past 64 heredoc starts the
  // bodies are left in place: slower to read wrongly than to search for terminators that are not there.
  const heredocs = (raw.match(/<</g) || []).length;
  const text = heredocs > 64 ? raw : raw.replace(HEREDOC, (match, head, q, tag, rest, body, offset, all) => {
    // the command that owns the `<<` is the last one on its line; `cat <<EOF | bash` feeds a shell too
    const before = all.slice(all.lastIndexOf("\n", offset) + 1, offset).split(/[;&|(]/).pop().split(/\s+/).filter(Boolean);
    const program = programName(before.find((w) => !PREFIX_WORDS.has(w.toLowerCase()) && !/^[A-Za-z_]\w*=/.test(w)) || "");
    const piped = /\|\s*(?:sudo\s+)?(?:bash|sh|zsh|dash|ksh|pwsh|powershell)\b/.test(rest);
    if (SHELLS.has(program) || program === "ssh" || piped) nested.push(body);
    return head + rest;
  });
  const out = [];
  const close = closers(text);
  let words = [];
  let word = "";
  let inWord = false;
  let quote = null;
  let braces = 0;   // `{` opened inside a word (${VAR}, repos/{owner}) closes inside it
  const endWord = () => {
    if (inWord) words.push(word);
    word = "";
    inWord = false;
    braces = 0;
  };
  const endCommand = () => {
    endWord();
    if (words.length) out.push(words);
    words = [];
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote === "'") {
      if (c === "'") quote = null;
      else word += c;
      continue;
    }
    // a line continuation (bash `\`, PowerShell backtick) joins the lines
    if ((c === "\\" || (c === "`" && quote === null)) && (text[i + 1] === "\n" || (text[i + 1] === "\r" && text[i + 2] === "\n"))) {
      i += text[i + 1] === "\r" ? 2 : 1;
      continue;
    }
    // `#` at the start of a word is a comment up to the end of the line
    if (c === "#" && quote === null && !inWord) {
      const nl = text.indexOf("\n", i);
      i = (nl < 0 ? text.length : nl) - 1;
      continue;
    }
    if (c === "$" && text[i + 1] === "(") {
      const end = close.get(i + 1) ?? -1;
      if (end > 0) {
        nested.push(text.slice(i + 2, end));
        word += text.slice(i, end + 1);
        inWord = true;
        i = end;
        continue;
      }
    }
    if (c === "`") {
      const end = text.indexOf("`", i + 1);
      if (end > 0) {
        nested.push(text.slice(i + 1, end));
        word += text.slice(i, end + 1);
        inWord = true;
        i = end;
        continue;
      }
    }
    if (quote === '"') {
      if (c === '"') quote = null;
      else if (c === "\\" && /["\\$`]/.test(text[i + 1] || "")) word += text[++i];
      else word += c;
      continue;
    }
    if (c === "'" || c === '"') {
      quote = c;
      inWord = true;
    } else if (c === "\\" && ESCAPABLE.has(text[i + 1])) {
      word += text[++i];
      inWord = true;
    } else if ((c === "{" && inWord) || (c === "}" && braces > 0)) {
      braces += c === "{" ? 1 : -1;
      word += c;
    } else if (c === "\n" || c === ";" || c === "(" || c === ")" || c === "{" || c === "}" || c === "|") {
      endCommand();
    } else if (c === "&") {
      if (text[i + 1] === ">" || text[i - 1] === ">" || text[i - 1] === "<") {
        word += c; // &> >& <& are redirections
        inWord = true;
      } else endCommand();
    } else if (/\s/.test(c)) {
      endWord();
    } else {
      word += c;
      inWord = true;
    }
  }
  endCommand();
  // a quote still open at the end is not bash (nothing would run); PowerShell and cmd read `"C:\x\"`, `"`"` and
  // `@'...'@` differently, so read it once more with the quotes as plain characters.
  if (quote !== null && depth < 3) nested.push(text.replace(/["']/g, " "));
  if (depth < 3) for (const body of nested) out.push(...commands(body, depth + 1));
  return out;
}

// Words that can stand before the program: `sudo`, `env A=1`, `nohup`, `time`, shell keywords after a `;`.
const PREFIX_WORDS = new Set(["sudo", "doas", "env", "nohup", "exec", "command", "builtin", "time", "nice", "then", "do", "else", "elif", "if", "while", "until", "!"]);
// npx package names and short aliases of the same CLIs
const ALIAS = { "netlify-cli": "netlify", ntl: "netlify", "aws-cdk": "cdk", "firebase-tools": "firebase", vc: "vercel" };
const programName = (w) => { const n = toPosix(w).split("/").pop().replace(/\.(?:exe|cmd|bat)$/i, "").toLowerCase(); return ALIAS[n] || n; };

// One simple command as { tool, args, seq, value }: the program (no folder, no .exe or .cmd), the words after it, and
// its subcommand words with options left out. `value[i]` marks a word right after an option written without `=`:
// it may be that option's value, so a subcommand may also start after it (`kubectl -n prod delete`).
function parseCommand(words) {
  let i = 0;
  let prefixed = false;
  for (; i < words.length; i++) {
    const w = words[i];
    if (PREFIX_WORDS.has(w.toLowerCase())) prefixed = true;
    else if (/^\$[\w:]+$/.test(w) && words[i + 1] === "=") i++;   // PowerShell `$out = git push`
    else if (!/^[A-Za-z_]\w*=/.test(w) && !(prefixed && w.startsWith("-"))) break;
  }
  if (i >= words.length) return null;
  const args = words.slice(i + 1);
  const seq = [];
  const value = [];
  let afterOption = false;
  for (const w of args) {
    if (w.length > 1 && w.startsWith("-")) {
      afterOption = !w.includes("=");
      continue;
    }
    seq.push(w);
    value.push(afterOption);
    afterOption = false;
  }
  return { tool: programName(words[i]), words: words.slice(i), args, seq, value };
}
function hasFlag(p, re) {
  return p.args.some((w) => w.length > 1 && w.startsWith("-") && re.test(w));
}
function hasPath(p, path) {
  const starts = [0];
  for (let k = 0; k < p.seq.length && p.value[k]; k++) starts.push(k + 1);
  return starts.some((s) =>
    path.every((m, j) => {
      const w = p.seq[s + j];
      return w !== undefined && (typeof m === "string" ? w.toLowerCase() === m : m.test(w));
    }));
}

const SHELLS = new Set(["bash", "sh", "zsh", "dash", "ksh", "powershell", "pwsh"]);
// argv words handed to exec keep their word boundaries when re-read as a command line.
const shq = (w) => (/^[\w@%+=:,./-]+$/.test(w) ? w : `'${w.replace(/'/g, `'\\''`)}'`);
// options that take a separate value, per wrapper, so the wrapped program is found exactly.
const VALUE_OPTS = { xargs: /^-[aEILnPsd]$/, timeout: /^-[sk]$/, watch: /^-[nd]$/, npx: /^-(?:p|c|-package|-call)$/, bunx: /^-p$/, pnpx: /^$/, uvx: /^-(?:-from|-with|p|-python)$/, wsl: /^-(?:d|u|-distribution|-user|-cd)$/,
  ssh: /^-[bcDEeFIiJLlmOoopQRSWw]$/ };
const RUNS = { pnpm: ["dlx", "exec"], yarn: ["dlx", "exec"], npm: ["exec", "x"], bun: ["x"], uv: ["run"], poetry: ["run"], pipx: ["run"], pdm: ["run"], hatch: ["run"], bundle: ["exec"] };
// Index of the first argument after the options (and `skip` positionals), using the tool's own value options.
function firstArg(p, skip = 0) {
  const takes = VALUE_OPTS[p.tool] || /^$/;
  for (let k = 0; k < p.args.length; k++) {
    const w = p.args[k];
    if (w === "--") return k + 1 < p.args.length ? k + 1 : -1;
    if (w.length > 1 && w.startsWith("-")) { if (takes.test(w)) k++; continue; }
    if (skip-- > 0) continue;
    return k;
  }
  return -1;
}
// The command line inside `bash -c '...'`, `pwsh -Command "..."`, `cmd /c ...`, `eval ...`, `find -exec ... ;`,
// `xargs ...`, `timeout 10 ...` or `watch ...`, or null.
function innerLine(p) {
  if (SHELLS.has(p.tool)) {
    const at = p.args.findIndex((w) => /^-[a-z]*c$|^-command$|^<<<$/i.test(w));   // also a here-string: bash <<< '...'
    if (at < 0 || p.args[at + 1] === undefined) return null;
    // pwsh -Command reads every word after it as the command
    return /^(?:pwsh|powershell)$/.test(p.tool) ? p.args.slice(at + 1).join(" ") : p.args[at + 1];
  }
  if (p.tool === "cmd") {
    const at = p.args.findIndex((w) => /^\/[ck]$/i.test(w));
    return at >= 0 ? p.args.slice(at + 1).join(" ") : null;
  }
  if (p.tool === "find") {
    // find ... -exec cmd {} ;  (also -execdir, -ok, -okdir)
    const at = p.args.findIndex((w) => /^-(?:exec|execdir|ok|okdir)$/.test(w));
    if (at < 0) return null;
    const end = p.args.findIndex((w, k) => k > at && (w === ";" || w === "+"));
    return p.args.slice(at + 1, end < 0 ? undefined : end).map(shq).join(" ");
  }
  if (["xargs", "timeout", "npx", "bunx", "pnpx", "uvx", "wsl"].includes(p.tool)) {
    const k = firstArg(p, p.tool === "timeout" ? 1 : 0);
    if (k < 0) return null;
    // npx vercel@latest --prod runs `vercel`
    const words = p.args.slice(k);
    words[0] = /^(?:npx|bunx|pnpx|uvx)$/.test(p.tool) ? words[0].replace(/(?<=.)@[^/@]*$/, "") : words[0];
    return words.map(shq).join(" ");
  }
  if (p.tool === "watch" || p.tool === "ssh") {
    // both hand the rest of the words, joined with spaces, to a shell
    const k = firstArg(p, p.tool === "ssh" ? 1 : 0);
    return k < 0 ? null : p.args.slice(k).join(" ");
  }
  // `python -m twine`, `pnpm dlx vercel`, `bundle exec fastlane`, `uv run twine`
  if (/^(?:python3?|py)$/.test(p.tool)) {
    const at = p.args.indexOf("-m");
    return at >= 0 && p.args[at + 1] ? p.args.slice(at + 1).map(shq).join(" ") : null;
  }
  if (RUNS[p.tool] && RUNS[p.tool].includes((p.seq[0] || "").toLowerCase())) {
    const at = p.args.indexOf(p.seq[0]);
    const rest = p.args.slice(at + 1);
    return rest.length ? rest.map(shq).join(" ").replace(/^-- /, "") : null;
  }
  if (p.tool === "yarn" && p.seq.length) return p.args.map(shq).join(" ");   // yarn runs a package's bin by name
  // `aws-vault exec prod -- terraform apply`, `op run -- npm publish`, `doppler run -- ...`, `dotenv -- ...`
  const dashdash = p.args.indexOf("--");
  if (!["git", "kubectl", "gh", "glab"].includes(p.tool) && dashdash >= 0 && p.args[dashdash + 1]) return p.args.slice(dashdash + 1).map(shq).join(" ");
  return ["eval", "invoke-expression", "iex"].includes(p.tool) && p.args.length ? p.args.join(" ") : null;
}

// The user's rule of 16 Dec 2026: a push to a PR branch runs, a push to main asks. A push runs without a question only
// when every part of it can be verified: a plain command line (plainLine), a remote with one address and no push settings
// of its own, and targets that are ordinary branches. Everything else asks. `null` means verified.
const MAIN_NAME = /^(?:main|master|trunk|production|prod)$/i;
const PUSH_PLAIN_OPTS = /^(?:-[uqv]+|--(?:set-upstream|quiet|verbose|progress|no-progress|atomic|porcelain|force-with-lease|force-if-includes|no-tags|push-option=.*))$/;
// What git allows in a ref, less what a shell could still expand. `+` first is a force, `-` first an option.
const REF_NAME = /^(?![-+])(?!.*(?:\.\.|@\{|\/\/))[^\s~^:?*[\]\\$`'"(){}<>|;&]+$/;
// git verbs that leave configuration, aliases and remotes alone. checkout, switch and branch are handled by follow().
const CALM_VERBS = /^(?:add|commit|status|diff|log|show|rev-parse|fetch|pull|merge|rebase|checkout|switch|branch|stash|rm|mv|restore|cherry-pick|revert|push|describe|ls-files|blame)$/;

// A folder that every shell resolves as this reader does: no wildcard, no PowerShell drive such as `Env:`, and no bare
// name while CDPATH can send it elsewhere. A quoted one was replaced by plainLine, so it asks.
const plainFolder = (w) => /^(?:[A-Za-z]:[\\/]|[\\/]|\.{1,2}(?:[\\/]|$)|~[\\/]|\w)[^*?[\]:]*$/.test(w) && (/^(?:[A-Za-z]:|[\\/.~])/.test(w) || !process.env.CDPATH);

// The one shape that can be proven: an optional `cd <folder>`, then git commands that leave the settings alone (and
// `echo`), joined by `&&` only, so each runs in the same shell and only after the one before it worked. The end may be
// `2>&1`, with or without `| tail -5` or `| head -5`. This is a list of what is allowed, not of what is dangerous: a
// wrapper, a script, another program, a variable, `;`, `||`, a pipe or a redirection can change what the push sees.
function plainLine(text) {
  if (text.length > 20000) return false;
  // quoted text is data; the commit message `"$(cat <<'EOF' ... EOF)"` is the one substitution that only prints
  const unquoted = text.replace(/"\$\(cat <<-?[ \t]*(['"])(\w+)\1\n[^]*?\n[ \t]*\2\n?[ \t]*\)"|'[^']*'|"(?:[^"\\$`]|\\[^])*"/g, "Q");
  const bare = unquoted.trim().replace(/[ \t]+2>&1(?:[ \t]*\|[ \t]*(?:tail|head)(?:[ \t]+-(?:n[ \t]*)?\d+)?)?$/, "").replace(/&&/g, " ");
  if (/[(){}`$%"';|&<>\n]|(^|\s)#/.test(bare)) return false;
  return commands(unquoted).every((words, i, all) => {
    if (words[0] === "git") return CALM_VERBS.test(words[gitVerbAt(words.slice(1)) + 1] || "");
    return words[0] === "echo" || (words[0] === "cd" && i === 0 && words.length === 2 && plainFolder(words[1])) || (i === all.length - 1 && /^(?:tail|head)$/.test(words[0]));
  });
}

function pushAsk(p, at, ctx) {
  const unclear = (what, fix) => ({ why: `pushes to a remote, and ${what}`, kind: "push", fix });
  const globals = p.args.slice(0, at);
  const args = p.args.slice(at + 1).filter((w) => w !== "2>&1");   // plainLine allows no other redirection
  const refs = [];
  // Advice may only repeat a push that loses nothing when it is spelled out again.
  const bareArgs = args.every((w) => !w.startsWith("-") || /^(?:-[qv]+|--quiet|--verbose)$/.test(w)) && !globals.length && !ctx.went;
  for (let i = 0; i < args.length; i++) {
    if (/^(?:-o|--push-option)$/.test(args[i])) i++;
    else if (!/^-./.test(args[i])) refs.push(args[i]);
    else if (!PUSH_PLAIN_OPTS.test(args[i])) return unclear(`${args[i].split("=")[0]} can touch more than one branch or a tag`);
  }
  if (!ctx.git || ctx.dir === null) return unclear("the target could not be checked; run it as a plain `git push <remote> <branch>`");
  // `-C` included: the branch this line switched to is the one in this folder, not in that one.
  if (globals.length) return unclear("git options before `push` can change the folder or the target", "Use `cd <folder> && git push <remote> <branch>`");
  const { dir } = ctx;
  const git = (...a) => { const t = ctx.git(a, dir); return typeof t === "string" ? t.trim() : null; };
  const has = (ref) => git("rev-parse", "--verify", "--quiet", ref) !== null;

  // One read of every setting that can redirect a push. Sections and names are case-insensitive, the middle part is not.
  const settings = new Map();
  for (const entry of nulList(ctx.git(["config", "--null", "--get-regexp", "^(remote|branch|push|url)\\."], dir) || "")) {
    const cut = entry.indexOf("\n");
    const key = (cut < 0 ? entry : entry.slice(0, cut)).replace(/^[^.]+|[^.]+$/g, (w) => w.toLowerCase());
    settings.set(key, [...(settings.get(key) || []), cut < 0 ? "true" : entry.slice(cut + 1)]);
  }
  const get = (key) => settings.get(key)?.at(-1);
  const on = (key) => settings.has(key) && !/^(?:false|no|off|0|)$/i.test(get(key));

  const current = ctx.branch || (ctx.moved ? null : git("symbolic-ref", "--quiet", "--short", "HEAD"));
  const remote = refs.shift() || (current && (get(`branch.${current}.pushremote`) || get("remote.pushdefault") || get(`branch.${current}.remote`))) || "origin";
  if (settings.get(`remote.${remote}.url`)?.length !== 1) return unclear("the remote is not one this repository has set up");
  const address = get(`remote.${remote}.url`);
  if ((settings.get(`remote.${remote}.pushurl`) || []).some((u) => u !== address) || [...settings.keys()].some((k) => /^url\..*\.pushinsteadof$/.test(k))) return unclear("the remote pushes to another address");
  if (settings.has(`remote.${remote}.push`) || on(`remote.${remote}.mirror`) || on("push.followtags") || /^(?:on-demand|only)$/i.test(get("push.recursesubmodules") || "")) {
    return unclear("push settings in this repository can add other targets");
  }
  // The remote's default branch, as the last clone or `git remote set-head` saw it. A repository made with `git init` has none.
  const known = git("symbolic-ref", "--quiet", "--short", `refs/remotes/${remote}/HEAD`);
  if (!known) return unclear("its main branch is not known here", `Run this once, then push again: git remote set-head ${remote} --auto`);
  const isMain = (branch) => MAIN_NAME.test(branch) || known.toLowerCase() === `${remote}/${branch}`.toLowerCase();

  const mode = (get("push.default") || "simple").toLowerCase();
  if (!refs.length) {
    if (!current) return unclear("the current branch is not certain; name the branch");
    if (!/^(?:simple|current|upstream|tracking)$/.test(mode)) return unclear("push.default can send more than the current branch");
    refs.push("HEAD");
  }
  for (const ref of refs) {
    const [src, given, more] = ref.split(":");
    if (more !== undefined || !REF_NAME.test(src) || (given !== undefined && !REF_NAME.test(given))) return unclear(src ? "the target is not one plain branch name" : "it deletes a branch there");
    const head = /^(?:HEAD|@)$/.test(src);
    if (head && !current && !given) return unclear("the current branch is not certain; name the branch");
    const full = /^refs\/heads\//.test(src);
    const from = head ? current : src.replace(/^refs\/heads\//, "");
    // With push.default=upstream a source with no target goes to its upstream, which can be main.
    const follows = !given && /^(?:upstream|tracking)$/.test(mode);
    const upstream = follows && !ctx.made.has(from) ? get(`branch.${from}.merge`) : undefined;
    if (follows && !upstream) return unclear(`the upstream of ${from} is not certain`, `Write the target in full: git push ${remote} ${from}:refs/heads/${from}`);
    const target = given || upstream || (head ? `refs/heads/${from}` : src);
    const to = target.replace(/^refs\/heads\//, "");
    if (/^refs\//.test(to) || (!head && /^refs\//.test(from))) return unclear("the target is not a branch");
    if (isMain(to)) return { why: `pushes to ${to}, the main branch`, kind: "push-main", retry: bareArgs && refs.length === 1 && /^(?:main|master)$/.test(to) ? `git push ${remote} ${from === to ? to : `${src}:${to}`}` : "" };
    if (!head && !ctx.made.has(from) && !has(`refs/heads/${from}`)) return unclear(`${from} is not a branch here`);
    // a short name can also be a tag, which often starts a release
    if (!head && !full && has(`refs/tags/${from}`)) return unclear(`${from} is also a tag`);
    // git looks a short destination up on the remote, tags included, and nothing here shows what is there now
    if (given && !/^refs\/heads\//.test(given)) return unclear(`${to} may not be a branch there`, `Write the target in full: git push ${remote} ${src}:refs/heads/${to}`);
  }
  return null;
}

// Keeps ctx true for the next command on the line: `cd`, and git verbs that change the branch. `ctx.git` becomes null
// when a verb could have changed the settings or the tags, and then every later push asks.
function follow(p, ctx) {
  if (CD_RE.test(p.tool)) { ctx.dir = moveTo(ctx.dir, cdTarget(p.args)); ctx.went = true; return; }
  if (p.tool !== "git") return;
  const at = gitVerbAt(p.args);
  const verb = (p.args[at] || "").toLowerCase();
  if (!CALM_VERBS.test(verb)) ctx.git = null;
  if (!/^(?:checkout|switch|branch|rebase|stash)$/.test(verb)) return;
  ctx.moved = true;
  ctx.branch = null;
  const rest = p.args.slice(at + 1);
  const flag = rest.findIndex((w) => (verb === "checkout" && /^-[bB]$/.test(w)) || (verb === "switch" && /^(?:-[cC]|--create|--force-create)$/.test(w)));
  if (at !== 0) return;       // `git -C elsewhere ...` says nothing about this folder
  if (flag >= 0 && rest[flag + 1]) ctx.made.add(rest[flag + 1]);
  if (flag === 0 && rest.length <= 3) ctx.branch = rest[1] || null;     // `git checkout -b x [start]`
  else if (/^(?:checkout|switch)$/.test(verb) && rest.length === 1 && REF_NAME.test(rest[0]) && ctx.git && ctx.dir !== null
    && ctx.git(["rev-parse", "--verify", "--quiet", `refs/heads/${rest[0]}`], ctx.dir) !== null) ctx.branch = rest[0];
}

// Index of the git verb: after the global options and their values.
function gitVerbAt(args) {
  let k = 0;
  for (; k < args.length && args[k].length > 1 && args[k].startsWith("-"); k++) if (GIT_VALUE_OPTS.test(args[k])) k++;
  return k;
}

// The first command that should wait for the user's go-ahead (ASK_RULES, pushAsk), looking inside `bash -c` bodies too,
// or null. Call it only after judge() found nothing to deny. Without `ctx` no repository can be read, so a push asks.
export function askFor(command, depth = 0, ctx = { git: null, dir: null }) {
  ctx.made ??= new Set();
  if (ctx.git && !plainLine(String(command))) ctx.git = null;
  let other = null;
  for (const words of commands(command)) {
    const p = parseCommand(words);
    if (!p) continue;
    if (p.tool === "git" && (!hasFlag(p, /^--(?:dry-run|help)$/) || hasFlag(p, /^--no-dry-run$/))) {
      const at = gitVerbAt(p.args);
      if ((p.args[at] || "").toLowerCase() === "push" && !p.args.slice(at + 1).some((w) => /^-[a-zA-Z]*n[a-zA-Z]*$/.test(w))) {
        const hit = pushAsk(p, at, ctx);
        if (hit) return { rule: p.words.join(" ").slice(0, 200), ...hit };
      }
    }
    follow(p, ctx);
    if (!other && !hasFlag(p, /^--(?:dry-?run(?:=(?!none$|false$).*)?|help)$/i)) {
      for (const rule of ASK_RULES) {
        if (!rule.tools.includes(p.tool)) continue;
        if (rule.paths && !rule.paths.some((path) => hasPath(p, path))) continue;
        if ((rule.when && !rule.when(p)) || (rule.unless && rule.unless(p))) continue;
        other = { rule: p.words.join(" ").slice(0, 200), why: rule.why };
        break;
      }
    }
    const inner = depth < 3 ? innerLine(p) : null;
    if (inner) {
      // another shell, another machine, or words put together at run time: a push in there always asks
      const hit = askFor(inner, depth + 1);
      const shown = hit && { ...hit, rule: p.words.join(" ").slice(0, 200) };
      if (/^push/.test(hit?.kind || "")) return shown;
      other ??= shown;
    }
  }
  return other;
}

// git global options that take the next word as their value; every other option before the verb stands alone.
const GIT_VALUE_OPTS = /^(?:-C|-c|--git-dir|--work-tree|--namespace|--config-env)$/;
// Programs that run the command after them: `timeout 5 rm`, `nice -n 10 rm`, `stdbuf -o0 rm`, `xargs rm`.
const RUN_WRAPPERS = new Set([...PREFIX_WORDS, "ionice", "stdbuf", "timeout", "setsid", "chrt", "taskset", "unbuffer", "xargs", "flock", "caffeinate", "nocorrect", "noglob"]);
const DELETERS = new Set(["rm", "remove-item", "ri", "rd", "rmdir", "del", "erase"]);

// The deny rules once more, on the words the shell runs (the second pass after judge()'s raw-text one): quotes and
// backslashes are gone, git global options are skipped, and a delete behind a run wrapper is found. A rule must match
// at the program word, and a word that held spaces counts as one opaque argument, so quoted text that mentions a
// command is not that command.
function wordDeny(command, cwd, git, dir, depth = 0) {
  let unknown = null;
  for (const words of commands(command)) {
    const p = parseCommand(words);
    if (!p) continue;
    if (CD_RE.test(p.tool)) dir = moveTo(dir, cdTarget(p.args));
    let run = [p.tool, ...p.args];
    if (p.tool === "git") {
      let k = 1;
      for (; k < run.length && run[k].length > 1 && run[k].startsWith("-"); k++) if (GIT_VALUE_OPTS.test(run[k])) k++;
      try {
        const secrets = secretCommit(run[k]?.toLowerCase(), run.slice(k + 1), run.slice(1, k), dir, git);
        if (secrets) {
          const { files, staged } = secrets;
          const shown = files.slice(0, 3).join(", ") + (files.length > 3 ? ` (+${files.length - 3} more)` : "");
          const fix = staged ? "unstage with `git rm --cached <file>` and add it to .gitignore" : "add it to .gitignore";
          return { rule: words.join(" "), why: `would commit credential file(s) ${shown}; ${fix}, or let the user run it if the file holds no secret` };
        }
      } catch {
        unknown ??= { decision: "ask", rule: words.join(" "), kind: "staging-unknown", why: "Git staging could not be checked; manually review the files before approving" };
      }
      run = ["git", ...run.slice(k)];
    }
    const line = run.map((w) => (/\s/.test(w) ? "ARG" : w.replace(/\\/g, ""))).join(" ");
    const cleanup = checkCleanup(line, String(command));
    for (const rule of RULES) {
      if (cleanup) break;
      const hit = rule.re instanceof RegExp ? rule.re.exec(line)?.index === 0 : p.tool === "git" && rule.re.test(line);
      if (hit) return { rule: words.join(" ").slice(0, 200), why: rule.why };
    }
    // the delete program may sit behind wrappers and their options: `timeout 5 rm -rf /`, `sudo -u x rm -rf /etc`
    const wrapped = RUN_WRAPPERS.has(programName(words[0]));
    for (let k = 0; k < words.length && (k === 0 || wrapped); k++) {
      const name = programName(words[k]);
      if (!DELETERS.has(name) && name !== "find") continue;
      const tail = [name, ...words.slice(k + 1)].join(" ");
      const targets = name === "find" ? findTargets(tail) : rmTargets(tail);
      const bad = targets && targets.find((t) => dangerousTarget(t, cwd));
      if (bad) return { rule: words.join(" ").slice(0, 200), why: `recursive delete of ${JSON.stringify(bad)} (outside the project or a protected path)` };
      break;
    }
    const inner = depth < 3 ? innerLine(p) : null;
    const hit = inner && wordDeny(inner, cwd, git, dir, depth + 1);
    if (hit?.decision === "ask") unknown ??= hit;
    else if (hit) return hit;
  }
  return unknown;
}

export const DENY_ADVICE =
  "Do not work around this. Give the user the exact command plus the recovery steps " +
  "(stash first, --force-with-lease, backup, dry run) and let them run it in their own terminal. " +
  "Off switch for a deliberate session: BOSSKU_GUARD=off.";
export const ASK_ADVICE =
  "A push to main, a merge, a publish and a deploy wait for the user's go-ahead. Approve to run it. If no one can answer this " +
  "prompt, stop and give the user the exact command instead of working around it. " +
  "Off switch for an approved autonomous loop: BOSSKU_GUARD_ASK=off.";

// In bypass mode Claude Code documents a prompt only for a `permissions.ask` rule in settings. These are the rules the
// installer adds (ASK_RULES in bossku/hooks.py is the same list as `Bash(...)`; tests/hooks.test.mjs compares them).
export const SETTINGS_ASK = ["git push * main", "git push * master", "git push *:main", "git push *:master", "git push * refs/tags/*", "git push * --delete *"];
const globRe = (g) => new RegExp(`^${g.split("*").map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[^]*")}$`);
// The rules that are in the user's settings now: a plugin-only install has none.
const MANAGED = { win32: "C:/Program Files/ClaudeCode/managed-settings.json", darwin: "/Library/Application Support/ClaudeCode/managed-settings.json" }[process.platform] || "/etc/claude-code/managed-settings.json";
function installedAsk() {
  try {
    if (fs.existsSync(MANAGED) && JSON.parse(fs.readFileSync(MANAGED, "utf8")).allowManagedPermissionRulesOnly) return [];
    const file = path.join(process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude"), "settings.json");
    const ask = JSON.parse(fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "")).permissions?.ask;
    return SETTINGS_ASK.filter((g) => Array.isArray(ask) && ask.includes(`Bash(${g})`)).map(globRe);
  } catch {
    return [];
  }
}
// Will every push on this line get the card from those rules?
function cardShows(tool, command, rules) {
  const pushes = segments(command).map((s) => s.trim()).filter((s) => /\bgit\b/i.test(s) && /\bpush\b/i.test(s));
  return tool === "Bash" && pushes.length > 0 && pushes.every((s) => rules.some((re) => re.test(s)));
}

// What the guard decides for one shell command: { decision: "deny" | "ask", rule, why, reason } or null. Every host
// adapter (Claude Code, Codex, Cursor, OpenCode) calls this, so the rules stay in one place.
export function decide(command, cwd) {
  if (!command || isOff("BOSSKU_GUARD")) return null;
  const hit = judge(command, cwd);
  if (hit?.decision === "ask") return { ...hit, reason: `BosskuAI guard: ${hit.why}.` };
  if (hit) return { decision: "deny", ...hit, reason: `BosskuAI guard denied: ${hit.rule}  (${hit.why}). ${DENY_ADVICE}` };
  if (isOff("BOSSKU_GUARD_ASK")) return null;
  const ask = askFor(command, 0, { git: budgetedGit(cwd), dir: cwd === undefined ? process.cwd() : cwd });
  if (ask) return { decision: "ask", ...ask, reason: `BosskuAI guard: ${ask.rule}  (${ask.why}). ${ask.fix ? ask.fix + ". " : ""}${ASK_ADVICE}` };
  return null;
}

// Codex and OpenCode 1 cannot ask from a hook (an "ask" fails open in Codex), so an ask rule refuses there and says how
// to go ahead.
export const CODEX_ASK_ADVICE =
  "A push to main, a merge, a publish and a deploy wait for the user's go-ahead, and this tool cannot ask from a hook, so this was " +
  "refused. Give the user the exact command to run, or, for an approved autonomous loop, they can set " +
  "BOSSKU_GUARD_ASK=off.";

// The text for a host that can only refuse: a deny keeps its reason, an ask says it was refused for want of a prompt.
export function refusal(verdict) {
  if (verdict.decision === "ask" && verdict.kind === "staging-unknown") return verdict.reason + " This host cannot request approval; review and run the command manually.";
  return verdict.decision === "ask" ? `BosskuAI guard: ${verdict.rule}  (${verdict.why}). ${CODEX_ASK_ADVICE}` : verdict.reason;
}

// The hook's reply for one host, or null to stay silent. `host` comes from `--host <name>` on the command line:
// claude (PreToolUse, the default), codex (PreToolUse, Bash matcher), cursor (beforeShellExecution).
// `seen` is told the verdict (the main script logs it); the reply itself stays a pure function of the input.
export function reply(host, input, seen = () => {}) {
  if (host === "cursor") {
    // Cursor blocks on an empty or invalid reply, so every path answers.
    const verdict = decide(String(input.command || ""), input.cwd);
    if (verdict) seen(verdict);
    if (!verdict) return { permission: "allow" };
    return { permission: verdict.decision, user_message: verdict.reason, agent_message: verdict.reason };
  }
  const tool = input.tool_name || "";
  const command = (input.tool_input || {}).command || "";
  if (!/^(Bash|PowerShell)$/.test(tool) || typeof command !== "string" || !command) return null;
  const verdict = decide(command, input.cwd);
  if (!verdict) return null;
  seen(verdict);
  // A push that needs the user but would get no card in bypass mode is sent back to be spelled out.
  if (host === "claude" && input.permission_mode === "bypassPermissions" && /^push/.test(verdict.kind || "")) {
    const rules = installedAsk();
    if (!cardShows(tool, command, rules)) {
      const how = verdict.retry && cardShows("Bash", verdict.retry, rules)
        ? `Run exactly this, on its own, with the Bash tool, so the user gets the confirm card: ${verdict.retry}`
        : verdict.fix || "If it is meant for a PR branch, run it as a plain `git push <remote> <branch>`. Otherwise no confirm card can be shown for it "
          + "in bypass mode, so give the user this exact command to run themselves.";
      return { hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: `BosskuAI guard: this ${verdict.why}. ${how}` } };
    }
  }
  const codexAsk = host === "codex" && verdict.decision === "ask";
  return {
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: codexAsk ? "deny" : verdict.decision,
      permissionDecisionReason: codexAsk ? refusal(verdict) : verdict.reason,
    },
  };
}

// What the event log keeps of a verdict: the rule's reason without the command, the file names or the paths it may
// carry (a verdict's `rule` is the command itself, and two reasons name files).
export function ruleLabel(why) {
  const text = String(why || "");
  if (/^would commit credential file/.test(text)) return "would commit a credential file";
  if (/^recursive delete of /.test(text)) return "recursive delete outside the project or of a protected path";
  if (/^pushes to /.test(text)) return /the main branch$/.test(text) ? "pushes to the main branch" : "pushes to a remote, target not a plain PR branch";
  return text.slice(0, 120);
}

if (isMain(import.meta.url)) {
  const at = process.argv.indexOf("--host");
  const host = at > 0 ? String(process.argv[at + 1] || "").toLowerCase() : "claude";
  let input = {};
  try {
    input = await readStdinJson();
    const out = reply(host, input, (verdict) => logEvent(input, "guard", verdict.decision, { rule: ruleLabel(verdict.why), host }));
    if (out) emit(out);
  } catch (e) {
    logEvent(input, "guard", "error", { message: errorText(e), host });
    if (host === "cursor") emit({ permission: "allow" });   // fail open, but with a reply Cursor accepts
  }
  process.exit(0);
}
