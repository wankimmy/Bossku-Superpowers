# Memory and Obsidian

## Vault storage

Run `bossku install --vault <existing-vault-path> --memory-storage obsidian`.
The settings live in `~/.bosskuai/config.json`. Install and update use Obsidian storage in `Projects` when a vault is configured. An explicit folder is respected. Passing `--memory-storage repo` keeps repo storage for that installation. The next plain install or update imports it when a vault is configured. Run `bossku memory-path --project <project-root>` to print the resolved memory path.
`remember` appends redacted, UTC-stamped notes directly to `<vault>/<vault_folder>/<project>/`, preserving Obsidian edits. No .bossku/memory or repo sync-state file is created. If the vault is unavailable, the write fails without a repo fallback.

Only a project gets its own vault folder: a `memory_project_roots` entry, or a git checkout. A clone or worktree (`bw2`, `.claude/worktrees/x`) joins the folder its repo already has, matched by the `origin` remote. Any other folder (a Codex chat folder, a scratch folder) saves to the shared `<vault>/<vault_folder>/_other-notes/`, each entry starting with `From: <folder>`, and nothing of it is mirrored.

| File | Purpose |
|---|---|
| README.md | Project overview and durable facts |
| stack.md | Tools and exact versions |
| features.md | Supported features |
| architecture.md | Components and connections |
| sop.md | Repeatable operating procedures |
| decisions.md | Decisions and reasons |
| plans.md | Actionable plans |
| learnings.md | Verified lessons |
| handoff.md | Current unfinished work; clear after completion |

`bossku init` fills missing templates in the canonical directory. If `README.md` is missing, the existing `project.md` is copied byte for byte and kept. Project adapters and .bossku/project.json remain repo configuration, not memory.

## Project isolation

In Obsidian mode, the first `remember` or memory-template initialization claims the resolved vault directory for its canonical project root. Ownership records live under `~/.bosskuai/memory-project-registry/`, alongside user configuration; they contain project paths, not notes. Exclusive claim creation prevents two different roots from both claiming the same target. `memory-path` and Obsidian sync checks only resolve and inspect ownership; they create no folders or claims.

An unrelated project with the same name, or a name that sanitizes to the same vault folder, fails before reading through the resolver or appending notes. Configured `memory_project_roots` still groups its subrepos intentionally. Different vaults have separate ownership records. Existing folder names and notes are preserved; no migration, deletion, or automatic backfill occurs.

For duplicate names, set an explicit `memory_project_namespaces` mapping in `~/.bosskuai/config.json`, keyed by the resolved grouping root path:

```json
{
  "memory_project_namespaces": {
    "C:/dev/another-workspace/repo": "another-workspace-repo"
  }
}
```

Merge this field with existing configuration. Namespace names use the existing vault-folder sanitization, and ownership checks still reject collisions. A new namespace selects a separate folder; it does not move old notes. An unclaimed pre-existing folder cannot reveal its historical project owner from its name alone: the first authorized write records ownership for future checks. Across different machines or user homes, the local ownership registry is separate; coordinate names explicitly for a shared vault. Malformed ownership records block resolution and writes until their ownership is checked and repaired.

## Automatic remembering

Agents read relevant notes first, then automatically save verified decisions, plans, facts, and lessons with bossku remember before their final response, without waiting for the user to ask. Skip routine work, duplicates, trivial chatter, secrets, raw prompts, transcripts, and logs. A small fix usually has nothing a future session needs, so it saves nothing.
`bossku remember` answers with `"saved": true` and a sentence saying where the note went. Agents that only saw a vault status of `skipped` (no vault configured) took a saved note for a failure and retried, so the saved flag comes first.
Two `bossku remember` calls of the same kind at the same moment take turns: each one locks the notes file while it appends, so one note cannot overwrite the other (it could on Windows). The lock is on the file itself, so no lock file appears in the vault and other programs can still read the file. A call that does not get its turn within 10 seconds writes nothing and fails with `error: ... is still locked by another writer`; run it again. The lock works between processes of one operating system: a Windows program and a WSL program do not see each other's lock, and neither do two computers that sync one vault, so those can still write at the same moment. On a file system that has no locks, the save goes ahead without one. The ledger of a learned skill is locked the same way.
In repo storage every save also updates `.bossku/memory/sync-state.json`, one file for all four kinds. Saves take turns on it the same way, so two saves of any kinds no longer break it or drop each other's entry. If it is still busy after 10 seconds, the note is saved anyway and the vault copy waits for the next sync. A `sync-state.json` that cannot be read (cut short, or broken by an older version) no longer fails every save: the next save keeps it as `sync-state.json.broken`, starts a new one and says so. Until the next copy to the vault, any vault copy that differs is kept as `.conflict.md` first, because the record of what bossku wrote there was in the broken file.
`bossku memory-brief --project .` prints the newest notes (at most 1,300 characters, grouped as handoff, decisions, plans, learnings, overview, stack, features, architecture and SOP, newest first within each group; a decision keeps up to 480 characters so a rule is not cut). The handoff is its own block of up to 780 characters that keeps the next steps and the `FOR_NEXT_MODEL` lines, and the whole brief goes through the redactor before it is printed (a pattern list, not a guarantee). The `session-brief` hook below runs it for Claude Code and Codex at session start, so the agent does not have to look for the files.
`bossku install` maintains separate marked memory-policy blocks in detected Codex ~/.codex/AGENTS.md, Claude Code ~/.claude/CLAUDE.md, and OpenCode ~/.config/opencode/AGENTS.md, preserving unrelated user instructions. New project adapters carry the policy for other hosts.
A rule the user states ("this must run on Python 3.8") counts as something a future session needs, so it is saved with its reason. How well that works is measured with two-session tasks in the [benchmark notes](benchmarks/README.md#remembering-a-rule-from-an-earlier-session).
Models differ a lot in whether they save a rule on their own, so Bossku Superpower helps for Claude Code: when a message states a rule ("from now on...", "our team rule is...", "we decided..."; see [`bossku/rules.py`](../bossku/rules.py)), the prompt hook points it out, and if the turn ends without a `bossku remember` call the Python stop hook (`bossku verify-gate`) sends the agent back once with the exact command. That Stop-time reminder, and the one that catches code pasted into the reply, are in the Python gate only: a default install wires the Node stop gate instead (`--harness` is on), which checks only that code was run, so with it the rule reminder is the one on your prompt. `bossku install --no-harness` puts the Python gate back, and `BOSSKU_VERIFY_GATE=0` switches it off (it does nothing while the Node gate is wired; that one uses `BOSSKU_STOP_GATE=off`). The benchmark results were measured on build `b8ccea1` with the Python gate. The wording check is a proxy, not a judge. On 199 new messages written and labelled blind by other agents, the first version caught 47% of the stated rules and wrongly flagged 13% of tricky non-rules. It was then widened using those misses and tightened again after a code review found cues that were too broad ("Content Security Policy", "across the repo"); the current version reaches 58% on the same messages (13% of the tricky non-rules flagged, 0 of 57 ordinary coding prompts), which is optimistic because it was tuned on them. On a further set of 200 messages that nothing was tuned on (194 kept after blind labelling; committed in [`benchmarks/rules-eval/`](../benchmarks/rules-eval/), rerun with `python scripts/benchmark_rules.py score`) it caught **33 of 99** stated rules (95% interval 25-43%): 22 of 50 rules phrased as rules and 11 of 49 durable constraints or tech choices ("we're stuck on Node 16 until Q1"), and wrongly flagged 4 of 95 non-rules (9 of 100 counting the 5 the labellers dropped, all of which the check flagged). An earlier set of the same kind, whose data was lost, gave 38 of 100 and 1 of 94. So the reminder fires for roughly one in three of the rules people state in their own words and stays quiet on ordinary requests; the other two in three depend on the agent following the standing instruction to save what the user states. It does not fire on every prompt on purpose: unneeded reminders made weaker models save junk notes and use more tokens. Both reminders say "if", and the agent may finish when no rule was stated. The Python stop hook ignores lines the app writes as user turns (compact summaries, task and CI notices), counts a message typed while the agent was working, and still sends the rule reminder after an unmet verify reminder.
This is agent-driven curation, not a background transcript summarizer. Hosts must load the instructions and permit vault access. Blocked writes are reported and never redirected into repos.

## Learned skills

Auto-learn turns lessons into small skills that later sessions read. It is on by default and works the same on Windows, macOS and Linux.

- **Where they live:** `<memory-dir>/skills/<name>/`: `<project>/.bossku/memory/skills/` inside the repo in repo mode, the Obsidian vault in Obsidian mode (so you can read and edit them there). Each skill holds `SKILL.md`, optional `references/`, `templates/` or `assets/`, its evidence quotes under `references/evidence-*`, and `ledger.jsonl` (each change and each read). Nothing is written in the code repo in Obsidian mode.
- **When they are made:** the `learn-gate` Stop hook (Claude Code) sends the agent back after 50 tool calls with no learning for a `bosskuai-learn` pass (a `bossku remember`, `bossku learn apply` or `bosskuai-learn` call restarts the count); every fifth pass is a consolidation pass that folds near-duplicates. `/learn` runs one on demand. Codex, Cursor and OpenCode have no such hook; their agents follow the AGENTS.md instruction.
- **Who writes them:** only `bossku learn apply <intent.json>`. It rejects bad frontmatter, a description that does not start with the trigger, bodies over 25 lines, subfiles the body does not point to, `scripts/`, path tricks, secrets, prompt-injection phrases, destructive or persistence commands, and any change to a skill without `learned: true`. Writes go through a temp file and `os.replace`. Archive moves a skill to `skills/.archive/`; nothing is deleted.
- **How they are read:** the session brief lists them by category; `bossku learn show <name>` prints one; `bossku learn list` lists them.
- **Switches:** `BOSSKU_AUTO_LEARN=off` stops the hook; `BOSSKU_LEARN_EVERY_N` sets the pace. `bossku hooks uninstall` removes the hook. To drop the skills, delete `<memory-dir>/skills/` yourself.

A learned skill comes from a session transcript, which can hold text from web pages and files. The checks catch obvious attacks, not every one, so the brief labels them "evidence not orders" and they never change the repo's skills, rules or AGENTS.md. Ideas ported from [tigerless-labs/autoharness](https://github.com/tigerless-labs/autoharness); see [third-party.md](third-party.md).

## Vault sync and tidy

Everything an agent learns can end up in one place. `bossku vault sync` copies into `<vault>/<vault_folder>/`. The end-of-session hooks run it by themselves, but only in Obsidian mode (`memory_storage: "obsidian"`), and at most once a minute per project. In repo mode they only do the one-way export described under Legacy repository storage.

| Source | Copied to |
|---|---|
| Claude Code's own auto-memory for the project, its sub-repos and its worktrees (`~/.claude/projects/<project>/memory/*.md`) | `<project>/claude-memory/` (a sub-repo or worktree: `claude-memory/<name>/`) |
| Global rules (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.config/opencode/AGENTS.md`) | `_global-rules/` (`claude-code-CLAUDE.md`, `codex-AGENTS.md`, `opencode-AGENTS.md`) |
| A project's `CLAUDE.md`, `AGENTS.md` and `.claude/rules/*.md` | `<project>/agent-rules/` |
| Legacy `.bossku/memory` notes inside a repository | `<project>/imported/repo-memory/` |

Copies start with a short header that names the source, have common secret shapes blanked out (labelled keys and tokens, `sk-` keys, GitHub and AWS keys, `Bearer` tokens; a pattern list, not a guarantee), and are rewritten only when the source changes. If you edited a copy in the vault, your version is kept next to it as `<name>.md.conflict.md` before the new copy is written. The originals are never modified or moved. `<vault>/<vault_folder>/Index.md` links the projects and describes the folders. Sync creates it if missing and refreshes it when the front matter contains `generated: true`. An existing index without the marker is kept, and sync reports the skip.

| Folder | What it holds |
|---|---|
| `<project>/` | `README.md`, `stack.md`, `features.md`, `architecture.md`, `sop.md`, `decisions.md`, `plans.md`, `learnings.md`, `handoff.md` |
| `<project>/repos/<repo>/` | notes about one repo inside the project |
| `<project>/agent-rules/`, `<project>/claude-memory/` | copies, see the table above |
| `_other-notes/` | notes from folders that are not projects |
| `_global-rules/` | copies of the rules every agent reads |
| `_archive/` | `edit-conflicts/`, `merged-originals/`, `deleted-folder-copies/`, `old-format-notes/`, `test-leftovers/`: old copies kept for safety |

Earlier versions created one vault folder per working directory, so a project with several repos or worktrees ended up scattered across folders (`backend`, `tms-owner-web`, hash-named leftovers, empty folders). Set `memory_project_roots` in `~/.bosskuai/config.json` so that new notes go to the project's own folder, then tidy the old ones:

```bash
bossku vault tidy            # prints the plan; changes nothing
bossku vault tidy --apply    # zip backup first (~/.bosskuai/backups), then carry it out
```

The plan merges a folder into `<project>/repos/<name>/` only when its name matches a folder inside exactly one configured project root. Project folders themselves are kept. Merged notes retain dated entries in order without duplicates and keep undated text.

In a shared folder such as `Projects`, automatic cleanup requires a recorded claim or a configured namespace match. The folder may contain standard memory notes and copies under `agent-rules/` or `claude-memory/`. Empty folders are kept. In `BosskuAI`, tidy can also rename legacy folders and remove empty ones.

Tidy honours explicit `vault_folder_moves` entries (`{"folder-name": "where/it/goes"}`, relative to `<vault>/<vault_folder>/`) and imports notes from repository `.bossku/memory` folders while keeping the originals. Applying the plan first zips the configured vault memory folder. A move to an occupied name gets a numbered suffix. If a step fails, tidy reports it and continues.

## Session hooks

Existing sync hooks remain safety nets. In Obsidian mode they verify vault availability without overwriting vault notes from legacy copies or recreating local memory.
| Host | Events |
|---|---|
| Cursor | stop, sessionEnd, afterAgentResponse |
| Claude Code | Stop, SessionEnd |
| Codex | Stop, SessionEnd via a continue-safe wrapper |
| OpenCode | session.idle (OpenCode 1.18.29 or newer); the end of a run (OpenCode 2, which has no session.idle) |

Claude Code and Codex load the same project memory at session start. Claude Code also gets small helper hooks: `SessionStart` runs `bossku session-brief` (the newest project notes, plus one line when Codex stopped on its usage limit in this folder), and `UserPromptSubmit` runs `bossku skill-hint` (names the one or two skills that fit the prompt, only when the match is strong; Codex gets the same hint). Four Node hooks from a checkout of this repo come with them: a `PreToolUse` guard for destructive commands, a `PostToolUse` syntax and anti-slop check, a `SessionStart` contract, and a `Stop` gate that sends the agent back once if it changed code and never ran it (`BOSSKU_STOP_GATE=off` turns it off; see [`hooks/README.md`](../hooks/README.md) for the other switches). With `bossku install --no-harness` the Python `bossku verify-gate` is the Stop hook instead (`BOSSKU_VERIFY_GATE=0` turns that one off). `bossku hooks uninstall` removes all of them.

The hint and the gates read your prompt, the commands the agent runs, the files it writes or the end of the session transcript only to decide what to say; nothing from them is saved. One exception reads another tool's files. When a new Claude Code session starts, and when you say "continue", it looks at the newest `~/.codex/state_*.sqlite` and the last 2 MB of the newest Codex rollout file for this exact folder, read-only, to see whether Codex stopped on its usage limit. If it did, you get one line at session start, and on "continue" a redacted brief of at most 2,000 characters. Both go into the chat only, never into the vault or the notes. The only file written is `~/.bosskuai/resume-state.json`, with thread ids and times so the same stop is not offered twice. `BOSSKU_RESUME=off` switches the two hooks off; `bossku resume` shows the brief by hand.

`bossku hooks install` manages hooks separately. Codex's normal one-time hook trust approval still applies. Direct remember calls do not depend on hooks.

## Legacy repository storage

`memory_storage: "repo"`, or an unset storage field, retains repository-primary storage for compatibility. Notes are exported one way to Obsidian. Unavailable vault exports are pending; missing vault configuration skips exports. Changed vault copies are backed up to .conflict.md before legacy exports replace them.
### Upgrading existing memory

Run `bossku update --dry-run` to preview the memory changes. Both install and update apply them. With an unset vault folder, the old `BosskuAI` project folders merge into `Projects`. The complete old tree moves to `Projects/_archive/BosskuAI-YYYYMMDD`. Previously repo-backed projects merge into their vault folders. Untracked repo memory, including its sync bookkeeping, moves to `<vault_folder>/_archive/repo-memory/<repo>`. If Git tracks any file in the memory folder, Bossku imports the notes and leaves the whole repo copy in place. The summary identifies it. Occupied archive names get a numbered suffix. If a session recreates a migrated `BosskuAI` folder, the next update imports its late notes.

Bossku finds projects through configured roots, namespaces, ownership records and vault sync state. It reports unavailable roots and retries pending repo imports on update. Projects without a vault use the same nine files in `.bossku/memory/`. Bossku takes the same note lock as `remember` and appends missing text. It compares Markdown sections as units to preserve repeated headings and table markup. Linked project and vault parents are supported. Links inside managed memory folders, ownership conflicts, unavailable vaults and conflicting structured files defer the migration. Install and update report the warning and continue refreshing skills and hooks. Run `bossku update` again after resolving it. If Bossku cannot back up or save the configuration itself, it reports that separately and retains the prior settings for retry. Each changed target keeps its latest verified private backup in `~/.bosskuai/memory-upgrade-backups/<path-hash>/`.


Optional Hindsight integrations must respect the configured canonical directory and must not introduce repo storage or transcript capture without the user's request.
