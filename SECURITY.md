# Security Policy

Bossku Superpower is a local workspace layer. It can influence how AI coding tools read, write, and reason about a project, so treat configuration changes as code changes.

## Report a Vulnerability

Open a private security advisory or contact the maintainer through GitHub.

## Safety Notes

- Review the hook commands `bossku install` writes (see Hooks below).
- Do not store secrets in project memory (`.bossku/memory/` or your Obsidian vault).
- Do not paste production credentials into skill files, memory files, or examples.
- Treat MCP/tool integrations as privileged. Keep them least-privilege.
- Validate generated code with tests, review, and security checks.

## Hooks

`bossku install` turns hooks on by default; they are not opt-in. Each one is a short command added to the agent's own config: Claude Code (`~/.claude/settings.json`), Cursor (`~/.cursor/hooks.json`), Codex (`~/.codex/hooks.json`) and OpenCode (`~/.config/opencode/plugins/bossku-sync.js`). For Codex it also sets `[features] hooks = true` in `~/.codex/config.toml` unless you set it to `false`; a file that is not valid TOML is left as it is. Open those files to see exactly what runs.

Remove them with `bossku hooks uninstall` (`--tools` picks a subset). The Claude Code stop gate is the Node `hooks/stop-gate.mjs` on a default install, switched off with `BOSSKU_STOP_GATE=off`; `BOSSKU_VERIFY_GATE=0` switches off the Python verify gate, which is the Stop hook only after `bossku install --no-harness`.

Other things `bossku install` writes for Claude Code, all removable the same way or with `--no-harness` / `--no-agents`:

- **Node hooks** in `~/.claude/settings.json`: a `PreToolUse` guard that reads each shell command to refuse destructive ones (and runs read-only `git ls-files` / `git diff --cached` / `git cat-file`, and reads the first 64 KB of a named `.pem`, `.key`, `.npmrc` or `.pypirc` file, before a `git add` or `git commit`, to refuse one that would track a credential file), a `PostToolUse` check that reads the file the agent just wrote, a `SessionStart` reminder, and a `Stop` gate that reads the end of the session transcript (the same script runs on `SubagentStop` and reads the subagent's own transcript). Each command runs a script from your checkout of this repo (`hooks/`) and ends in `--bossku-harness`. Switches are in [`hooks/README.md`](hooks/README.md).
- **Event log**: these hooks, and the Python stop and learn hooks, append one line of metadata per decision to `~/.bosskuai/events.jsonl`: the hook, what it decided, the rule's reason, the session id and a 12-character hash of the project folder. No prompt, reply, command line or file path is written, and nothing is sent anywhere. `bossku stats` reads it, `BOSSKU_EVENTS=off` stops it, and `bossku uninstall --purge` deletes it.
- **The same guard in Codex, Cursor and OpenCode**: a `PreToolUse` hook in `~/.codex/hooks.json`, a `beforeShellExecution` hook in `~/.cursor/hooks.json` and the plugin `~/.config/opencode/plugins/bossku-guard.js`. Each runs `hooks/guard.mjs` from your checkout on the shell command, with the same reads as the Claude Code guard: read-only `git ls-files`, `git diff --cached` and `git cat-file` before a `git add` or `git commit`, and the first 64 KB of a named `.pem`, `.key`, `.npmrc` or `.pypirc` file to see whether it holds a credential. `bossku hooks uninstall` removes them.
- **`permissions.deny` entries** in the same file (`git reset --hard`, `git clean -f`, `git push -f`, `migrate:fresh`, `db:wipe`, `docker compose down`, `docker-compose down`, `docker system prune`), kept next to your own entries. `bossku hooks uninstall` removes only ours. They hold even if the guard is off.
- **`permissions.ask` entries** in the same file for a push to `main` or `master`, a tag push and a remote branch delete, so the confirm card also shows in bypass mode. Added and removed the same way.
- **Subagent contracts** copied from `agents/` to `~/.claude/agents` (seven files), and the same seven written in each tool's format to `~/.codex/agents`, `~/.config/opencode/agents`, `~/.cursor/agents` and Devin's `agents` folder (`%APPDATA%\devin\agents` on Windows, `~/.config/devin/agents` elsewhere), only for a tool whose config folder already exists. A same-named file you wrote (without the Bossku signature) is never overwritten; `bossku uninstall` removes only ours. To choose the OpenCode models, install reads whether `~/.local/share/opencode/auth.json` (under `XDG_DATA_HOME` when that is set) or your OpenCode config (`~/.config/opencode/opencode.json` / `.jsonc`) names an `ollama-cloud` or `anthropic` provider (and which one your default `model` uses): it loads those files only to check for those names, and nothing from it is stored, copied or printed.

Reading another tool's session data: the Claude Code `SessionStart` and `UserPromptSubmit` hooks look for a Codex task that stopped on its usage limit in the same folder. They read `~/.codex/state_*.sqlite` and the last 2 MB of that thread's rollout file, read-only. They show Claude one line at session start, and after you say "continue" a brief of at most 2,000 characters (your request, the plan, file names, the last three commands and Codex's last message) with common secret shapes blanked out (a pattern list, not a guarantee). The brief stays in the chat and is never saved to the vault or the notes. The only file written is `~/.bosskuai/resume-state.json` (thread ids and times). Set `BOSSKU_RESUME=off` to stop both hooks from opening Codex's files; `bossku resume` still works when you run it yourself.
