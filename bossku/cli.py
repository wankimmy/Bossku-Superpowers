from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bossku import __version__
from bossku.doctor import format_doctor_success, gather_doctor_issues, skill_listing_lines
from bossku.hooks import install_hooks, read_hook_stdin, limited_sync, start_sync_hook, uninstall_hooks
from bossku.brief import memory_brief, session_output
from bossku.gate import gate_decision
from bossku.hint import HOSTS, MAX_HINTS, _short, hook_output
from bossku.init_project import init_project
from bossku.learn import LearnError, apply_file, learn_gate_output, list_learned, show as learn_show
from bossku.install import install_user, uninstall_user, update_user
from bossku.memory import load_user_config, memory_directory, memory_project_root, remember, sync_project
from bossku.index import load_index, write_index
from bossku.paths import repo_root
from bossku.skills import (
    PROFILES,
    audit_skills,
    locate_skill,
    overdue_packs,
    pack_stocktake,
    rank_skills,
    select_skill_stack,
    _profile_skills,
    load_library_only,
    _routing_index,
)
from bossku.validate import validate_repo

def _utf8_output() -> None:
    """Skills contain arrows, dashes and quotes; a Windows pipe defaults to cp1252 and `skills show` would crash."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass   # not a real text stream (a test capture, a closed pipe): leave it alone


def main(argv: list[str] | None = None) -> int:
    _utf8_output()
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--root", type=Path, default=None, help="BosskuAI repo root")
    parent.add_argument("--home", type=Path, default=None, help="Override home for tests")
    # Subcommands accept the same flags, but an unset flag must not overwrite one given before the
    # subcommand (`bossku --home X remember ...` used to fall back to the real home).
    child = argparse.ArgumentParser(add_help=False)
    child.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="BosskuAI repo root")
    child.add_argument("--home", type=Path, default=argparse.SUPPRESS, help="Override home for tests")
    # Commands that report a result print JSON for scripts and agents, and a short summary only on a terminal.
    json_flag = argparse.ArgumentParser(add_help=False)
    json_flag.add_argument("--json", dest="as_json", action="store_true",
                           help="print the JSON result even on a terminal (it is always JSON when piped)")

    parser = argparse.ArgumentParser(prog="bossku", description="Bossku Superpower toolkit CLI (formerly BosskuAI)", parents=[parent])
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser("install", help="Install skills to user-level agent dirs", parents=[child, json_flag])
    p_install.add_argument("--profile", choices=list(PROFILES), default=None,
                           help="lean lists 29 skills with short descriptions and keeps the rest "
                                "reachable through bossku skills show; core is the minimal set; engineering is "
                                "everything except the marketing pack; full lists everything. "
                                "Default: the profile already installed, else lean")
    p_install.add_argument("--vault", type=str, default=None, help="Obsidian vault path")
    p_install.add_argument("--vault-folder", metavar="NAME",
                           help="folder for project memory inside the vault (fresh installs: Projects)")
    p_install.add_argument("--memory-storage", choices=["repo", "obsidian"], default=None,
                           help="primary memory storage (defaults to obsidian when a vault is configured)")
    _install_choices(p_install)

    p_init = sub.add_parser("init", help="Initialize project adapter", parents=[child, json_flag])
    p_init.add_argument("project", type=Path)
    p_init.add_argument("--portable", action="store_true")
    p_init.add_argument("--profile", choices=list(PROFILES), default="core")

    p_update = sub.add_parser("update", help="Refresh user-level skills from repo", parents=[child, json_flag])
    p_update.add_argument("--dry-run", action="store_true", help="preview the memory upgrade without writing files")
    _install_choices(p_update)
    p_doctor = sub.add_parser("doctor", help="Check install health", parents=[child])
    p_doctor.add_argument(
        "--project",
        type=Path,
        default=None,
        help="Also verify project AGENTS.md + CLAUDE.md adapters",
    )

    p_remember = sub.add_parser("remember", help="Save curated memory", parents=[child, json_flag])
    p_remember.add_argument("--kind", required=True, choices=["decision", "plan", "learning", "project"])
    p_remember.add_argument("--project", type=Path, default=Path("."), help="project root (default: current directory)")
    p_remember.add_argument("note")

    p_memory_path = sub.add_parser("memory-path", help="Resolve canonical project memory directory", parents=[child])
    p_memory_path.add_argument("--project", type=Path, default=Path("."))

    p_brief = sub.add_parser("memory-brief", help="Print the newest project notes in one short block", parents=[child])
    p_brief.add_argument("--project", type=Path, default=Path("."))
    p_brief.add_argument("--limit", type=int, default=1300, help="character budget for the brief")
    sub.add_parser("session-brief", help="Internal: SessionStart hook that puts the project notes in context",
                   parents=[child])
    p_sync = sub.add_parser("sync", help="Export project memory to Obsidian", parents=[child, json_flag])
    p_sync.add_argument("--project", type=Path, default=Path("."), help="project root (default: current directory)")

    p_sync_hook = sub.add_parser(
        "sync-hook",
        help="Internal: run from agent auto-sync hooks; reads project cwd from stdin JSON and syncs in the background",
        parents=[child],
    )
    p_sync_hook.add_argument("--project", type=Path, default=None)

    p_hooks = sub.add_parser(
        "hooks", help="Manage denser Obsidian auto-sync hooks (Claude Code, Cursor, Codex, OpenCode)", parents=[child]
    )
    p_hooks_sub = p_hooks.add_subparsers(dest="hooks_cmd", required=True)
    p_hooks_install = p_hooks_sub.add_parser("install", parents=[child, json_flag])
    p_hooks_install.add_argument(
        "--tools", type=str, default=None, help="comma-separated subset: claude_code,cursor,codex,opencode"
    )
    p_hooks_uninstall = p_hooks_sub.add_parser("uninstall", parents=[child, json_flag])
    p_hooks_uninstall.add_argument("--tools", type=str, default=None)

    p_vault = sub.add_parser("vault", help="Mirror agent memory and rules into the Obsidian vault, and tidy it", parents=[child])
    p_vault_sub = p_vault.add_subparsers(dest="vault_cmd", required=True)
    p_vault_sync = p_vault_sub.add_parser("sync", help="Mirror auto-memory, rules and legacy notes now", parents=[child, json_flag])
    p_vault_sync.add_argument("--project", type=Path, default=Path("."), help="project folder (default: here)")
    p_vault_tidy = p_vault_sub.add_parser("tidy", help="Show what a clean-up would do; --apply does it (zip backup first, nothing deleted)",
                                          parents=[child])
    p_vault_tidy.add_argument("--json", dest="as_json", action="store_true",
                              help="with --apply, end with the JSON result even on a terminal")
    p_vault_tidy.add_argument("--apply", action="store_true")

    p_tools = sub.add_parser("tools", help="See which optional tools are installed, and install the safe ones on request",
                             parents=[child])
    p_tools_sub = p_tools.add_subparsers(dest="tools_cmd", required=True)
    p_tools_list = p_tools_sub.add_parser("list", help="Every known tool with its status", parents=[child])
    p_tools_list.add_argument("--json", dest="as_json", action="store_true")
    p_tools_list.add_argument("--project", type=Path, default=None, help="project folder for per-project tools (default: here)")
    p_tools_install = p_tools_sub.add_parser(
        "install", help="Show the install plan for a tool; run it only with --yes", parents=[child])
    p_tools_install.add_argument("tool", help="tool id, see `bossku tools list`")
    p_tools_install.add_argument("--yes", action="store_true", help="run the plan (pip and npm tools only)")
    p_tools_install.add_argument("--project", type=Path, default=None, help="project folder for per-project tools (default: here)")

    p_find = sub.add_parser("skills", help="Skill utilities", parents=[child])
    p_find_sub = p_find.add_subparsers(dest="skills_cmd", required=True)
    p_find_cmd = p_find_sub.add_parser("find", parents=[child])
    p_find_cmd.add_argument("task")
    p_find_cmd.add_argument("--limit", type=int, default=None, help="shortlist size (default 5, or 3 with --brief)")
    p_find_cmd.add_argument("--brief", action="store_true",
                            help="print one line per selected skill (id, score, absolute SKILL.md path, what it is for) "
                                 "instead of the JSON")
    p_find_cmd.add_argument("--profile", choices=list(PROFILES), default=None,
                            help="limit automatic selection to an installed skill profile")
    p_show = p_find_sub.add_parser("show", help="Print a skill's SKILL.md (works for library skills the host does not list)",
                                   parents=[child])
    p_show.add_argument("skill_id")
    p_show.add_argument("--max-chars", type=int, default=16000,
                        help="cap the output; the header names the full file path (0 = no cap)")
    p_find_sub.add_parser("index", help="Rebuild skills/skill-index.json", parents=[child])
    p_stock = p_find_sub.add_parser(
        "stocktake", help="Age vendored packs against the review window", parents=[child]
    )
    p_stock.add_argument("--strict", action="store_true", help="exit 1 when a pack is overdue")
    p_stock.add_argument("--json", action="store_true", dest="as_json")
    p_audit = p_find_sub.add_parser(
        "audit", help="Measure skill context size and integrity", parents=[child]
    )
    p_audit.add_argument("--json", action="store_true", dest="as_json")

    p_resume = sub.add_parser(
        "resume", help="Show a brief of the Codex task that stopped on its usage limit in this folder (nothing is saved)",
        parents=[child])
    p_resume.add_argument("--project", type=Path, default=Path("."), help="folder to look in (default: here)")
    p_resume.add_argument("--debug", action="store_true",
                          help="print only the structure of the latest Codex records, never any text")

    sub.add_parser("verify-gate", help="Internal: Stop hook that sends the agent back to run its code once",
                   parents=[child])
    sub.add_parser("learn-gate", help="Internal: Stop hook that asks for a learn pass after N tool calls with no learning",
                   parents=[child])
    p_evidence = sub.add_parser("evidence", help="Print what the last turn of a transcript ran: edits, checks, state",
                                parents=[child])
    p_evidence.add_argument("--transcript", type=Path, required=True)
    p_packet = sub.add_parser("review-packet", parents=[child, json_flag],
                              help="Print what a review needs about the uncommitted change: files, risk flags and the diff")
    p_packet.add_argument("--project", type=Path, default=Path("."))
    p_packet.add_argument("--scope", default="", help="Comma-separated files or folders the change was planned to touch")
    p_packet.add_argument("--brief", type=Path, default=None, help="A brief whose numbered criteria go into the packet")
    p_packet.add_argument("--max-bytes", type=int, default=60_000, help="Size cap for the diff text")
    p_stats = sub.add_parser("stats", parents=[child, json_flag],
                             help="Show what the hooks did: blocks, passes, denials and hook errors")
    p_stats.add_argument("--days", type=int, default=7, help="How far back to look (0: everything)")
    p_stats.add_argument("--project", type=Path, default=None, help="Only events from this project folder")
    p_cite = sub.add_parser("cite-check", parents=[child, json_flag],
                            help="Check the path:line citations in a text against the project's files")
    p_cite.add_argument("file", nargs="?", type=Path, default=None, help="Text file to check (default: stdin)")
    p_cite.add_argument("--project", type=Path, default=Path("."))
    p_learn = sub.add_parser("learn", help="Learned skills: lessons from past sessions, kept with the project notes",
                             parents=[child])
    p_learn_sub = p_learn.add_subparsers(dest="learn_cmd", required=True)
    p_learn_apply = p_learn_sub.add_parser("apply", help="Validate and land a learn intent (JSON object or list)",
                                           parents=[child, json_flag])
    p_learn_apply.add_argument("intent", type=Path)
    p_learn_apply.add_argument("--project", type=Path, default=Path("."), help="project root (default: current directory)")
    p_learn_list = p_learn_sub.add_parser("list", help="The learned skills for this project", parents=[child, json_flag])
    p_learn_list.add_argument("--project", type=Path, default=Path("."))
    p_learn_show = p_learn_sub.add_parser("show", help="Print one learned skill (logs a use)", parents=[child])
    p_learn_show.add_argument("name")
    p_learn_show.add_argument("--project", type=Path, default=Path("."))
    p_hint = sub.add_parser("skill-hint", help="Internal: UserPromptSubmit hook that suggests skills for the prompt on stdin",
                            parents=[child])
    p_hint.add_argument("--host", choices=HOSTS, default="claude",
                        help="who reads the hint: Codex has no Skill tool, so every skill is named by its SKILL.md path")
    sub.add_parser("validate", help="Validate repository layout", parents=[child])
    p_uninstall = sub.add_parser("uninstall", help="Remove user-level BosskuAI skills", parents=[child, json_flag])
    p_uninstall.add_argument("--purge", action="store_true")

    args = parser.parse_args(argv)
    root = args.root
    home = args.home

    try:
        if args.command == "install":
            # A plain re-install keeps the profile already in config.json; only a new install starts at lean.
            kept = load_user_config(home).get("profile")
            profile = args.profile or (kept if kept in PROFILES else "lean")
            result = install_user(root=root, home=home, profile=profile, vault=args.vault,
                                  vault_folder=args.vault_folder,
                                  memory_storage=args.memory_storage,
                                  **({"replace_rules_copy": True} if args.replace_rules_copy else {}), **_choices(args))
            _emit(result, args.as_json, lambda r: _install_summary(
                r, "installed", profile, replace_asked=args.replace_rules_copy))
            return 1 if _hook_failed(result.get("hooks") or {}) else 0
        if args.command == "init":
            result = init_project(args.project, root=root, home=home, portable=args.portable, profile=args.profile)
            _emit(result, args.as_json, _init_summary)
            return 0
        if args.command == "update":
            if args.dry_run:
                result = update_user(root=root, home=home, dry_run=True)
                _emit(result, args.as_json, lambda r: "\n".join(r["memory_upgrade"]) or "Memory is up to date.")
                return 0
            choices = _choices(args)
            replace = args.replace_rules_copy
            result = (_update_with(root, home, choices, replace) if choices
                      else update_user(root=root, home=home, **({"replace_rules_copy": True} if replace else {})))
            _emit(result, args.as_json, lambda r: _install_summary(
                r, "updated", load_user_config(home).get("profile", "full"), replace_asked=replace))
            return 1 if _hook_failed(result.get("hooks") or {}) else 0
        if args.command == "doctor":
            return _doctor(root, home, getattr(args, "project", None))
        if args.command == "remember":
            result = remember(args.project, args.kind, args.note, home=home)
            _emit(result, args.as_json, lambda r: r["message"])
            return 0
        if args.command == "memory-path":
            print(json.dumps({"memory_dir": str(memory_directory(args.project, home=home)),
                              "project_root": str(memory_project_root(args.project, home=home))}, indent=2))
            return 0
        if args.command == "memory-brief":
            brief = memory_brief(args.project, home=home, limit=args.limit)
            print(brief if brief else "No project notes yet.")
            return 0
        if args.command == "session-brief":
            payload = session_output(read_hook_stdin(), home=home)
            if payload:
                print(json.dumps(payload))
            return 0
        if args.command == "sync":
            result = sync_project(args.project, home=home)
            _emit(result, args.as_json, _sync_summary)
            return 0
        if args.command == "sync-hook":
            # A host waits for its hook, so without a named project the sync starts on its own and this answers at once.
            result = limited_sync(args.project, home=home) if args.project else start_sync_hook(home=home)
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "hooks":
            tools = tuple(args.tools.split(",")) if args.tools else None
            if args.hooks_cmd == "install":
                # Wire the Node gates too, as `install` does: the saved --no-harness choice is kept, and a checkout that
                # cannot be found wires nothing (install_hooks never adds a second Stop gate next to the Node one).
                try:
                    checkout = repo_root(root)
                except FileNotFoundError:
                    checkout = None
                result = install_hooks(home=home, tools=tools, root=checkout,
                                       harness=load_user_config(home).get("harness", True) is not False)
            else:
                result = uninstall_hooks(home=home, tools=tools)
            _emit(result, args.as_json, lambda r: _hooks_summary(r, args.hooks_cmd))
            return 1 if _hook_failed(result) else 0
        if args.command == "vault":
            return _vault(args, home)
        if args.command == "tools":
            return _tools(args, home)
        if args.command == "skills":
            if args.skills_cmd == "find":
                profile = args.profile or load_user_config(home).get("profile", "full")
                data = _routing_index(root)   # hashes the skills once; both calls below reuse it
                limit = max(args.limit if args.limit is not None else (MAX_HINTS if args.brief else 5), 1)
                matches = rank_skills(args.task, root, limit=limit, data=data)
                # The lean profile lists a few skills but keeps the whole library one `show` away.
                # Library-only skills are listed nowhere and reachable from every profile the same way.
                available = None if profile == "lean" else set(_profile_skills(profile, root)) | load_library_only(root)
                selection = select_skill_stack(args.task, root, limit=limit, available=available, data=data)
                for row in selection["selected"]:
                    kind, path = locate_skill(row["skill_id"], root, home)
                    row["access"] = kind
                    row["path"] = str(path) if path else None
                    row["load_with"] = (f"bossku skills show {row['skill_id']}" if kind in {"library", "repo"}
                                        else "Skill tool, or read the path")
                if args.brief:
                    for row in selection["selected"]:
                        where = Path(row["path"]).as_posix() if row["path"] else "not found"
                        print(f"{row['skill_id']} (score {row['score']:.1f}): {_short(row['description'], 100)} -> {where}")
                    return 0
                stack = [(row["skill_id"], row["score"]) for row in selection["selected"]]
                sid = selection["primary"]
                score = stack[0][1] if stack else 0.0
                user_only = sorted(
                    {row["skill_id"] for row in selection["deferred"]
                     if row["reason"].startswith("requires user invocation")}
                )
                extra = (
                    {
                        "user_invoked": user_only,
                        "user_invoked_note": "Slash commands only: ask the user to run /<id>; "
                        "never load these through the Skill tool.",
                    }
                    if user_only
                    else {}
                )
                print(
                    json.dumps(
                        {
                            "skill_id": sid,
                            "score": score,
                            # Lexical matching is a fallback, not an oracle: say so when the
                            # top hit is weak or barely beats the next one, and read the
                            # shortlist instead of trusting skill_id.
                            "confident": selection["confident"],
                            "matches": [
                                {"skill_id": s, "score": round(v, 3)} for s, v in matches
                            ],
                            "recommended_stack": [
                                {"skill_id": s, "score": round(v, 3)} for s, v in stack
                            ],
                            "selection": selection,
                            "profile": profile,
                            "stack_note": (
                                "Selected primary and complements, with overlap and inventory checks. "
                                "Read selection reasons and descriptions; matches are search candidates."
                            ),
                            **extra,
                        },
                        indent=2,
                    )
                )
            elif args.skills_cmd == "show":
                kind, path = locate_skill(args.skill_id, root, home)
                if path is None:
                    print(f"error: no skill named {args.skill_id}", file=sys.stderr)
                    return 2
                body = path.read_text(encoding="utf-8")
                cap = args.max_chars
                clipped = bool(cap) and len(body) > cap
                print(f"# skill: {args.skill_id} ({kind}) path: {path}")
                print(body[:cap] if clipped else body)
                if clipped:
                    print(f"\n[output cut at {cap} of {len(body)} chars; read {path} for the rest]")
                return 0
            elif args.skills_cmd == "index":
                dest = write_index(root)
                print(json.dumps({"index": str(dest)}, indent=2))
            elif args.skills_cmd == "stocktake":
                return _stocktake(root, strict=args.strict, as_json=args.as_json)
            elif args.skills_cmd == "audit":
                return _skill_audit(root, as_json=args.as_json)
            return 0
        if args.command == "resume":
            from bossku.resume import build_brief, debug_report, find_codex_stop   # the hooks never need them

            folder = str(args.project.absolute())
            if args.debug:
                print("\n".join(debug_report(folder, home=home)))
                return 0
            stop = find_codex_stop(folder, home, ignore_continued=False)   # looking never marks the stop as handed over
            brief = build_brief(stop, folder) if stop else ""
            print(brief or "Nothing to resume.")
            return 0
        if args.command == "learn":
            if args.learn_cmd == "apply":
                result = apply_file(args.project, args.intent, home=home)
                _emit(result, args.as_json, _learn_summary)
                return 0 if result["ok"] else 1
            if args.learn_cmd == "list":
                rows = list_learned(args.project, home=home)
                _emit({"skills": rows}, args.as_json,
                      lambda r: "\n".join(f"[{s['category']}] {s['name']}: {s['description']}" for s in r["skills"])
                      or "No learned skills yet.")
                return 0
            try:
                print(learn_show(args.project, args.name, home=home))
            except LearnError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            return 0
        if args.command == "evidence":
            from bossku.evidence import summarize   # not at module scope: only this command needs it
            print(json.dumps(summarize(str(args.transcript)), indent=2))
            return 0
        if args.command == "review-packet":
            from bossku.packet import build_packet, render_packet   # not at module scope: only this command needs it
            scope = [part.strip() for part in args.scope.split(",") if part.strip()] or None
            packet = build_packet(args.project, scope=scope, brief=args.brief, max_diff_bytes=args.max_bytes)
            print(json.dumps(packet, indent=2) if args.as_json else render_packet(packet))
            return 0
        if args.command == "stats":
            from bossku.events import read_events, render as render_stats, summarize as summarize_events
            summary = summarize_events(read_events(home, days=args.days, project=args.project))
            print(json.dumps(summary, indent=2) if args.as_json else render_stats(summary, args.days, home))
            return 0
        if args.command == "cite-check":
            from bossku.cite import check_citations, render as render_cites
            text = args.file.read_text(encoding="utf-8", errors="replace") if args.file else sys.stdin.read()
            result = check_citations(text, args.project)
            print(json.dumps(result, indent=2) if args.as_json else render_cites(result))
            return 1 if result["bad"] else 0
        if args.command == "learn-gate":
            text = ""
            try:   # a hook never fails the user's session
                text = read_hook_stdin()
                result = learn_gate_output(text, home=home)
                if result:
                    print(json.dumps(result))
                    _log_hook(text, "learn-gate", "ask", home)
            except Exception as exc:  # noqa: BLE001
                _log_hook(text, "learn-gate", "error", home, message=type(exc).__name__)
            return 0
        if args.command in ("verify-gate", "skill-hint"):
            # Hooks never fail the user's session: exit code 2 would block the prompt or the stop, so any error is silent.
            text = ""
            try:
                text = read_hook_stdin()
                if args.command == "verify-gate":
                    decision = gate_decision(text)
                    result = {"decision": "block", "reason": decision[1]} if decision else {}
                    if decision:
                        _log_hook(text, "verify-gate", "block", home, kinds=[decision[0]])
                else:
                    result = hook_output(text, root=root, home=home, host=getattr(args, "host", "claude"))
                if result:
                    print(json.dumps(result))
            except Exception as exc:  # noqa: BLE001
                _log_hook(text, args.command, "error", home, message=type(exc).__name__)
            return 0
        if args.command == "validate":
            errors = validate_repo(root)
            if errors:
                for err in errors:
                    print(err, file=sys.stderr)
                return 1
            print("validate: ok")
            # A pack going stale is a prompt to review, not a broken repo: warn, stay green.
            stale = overdue_packs(root)
            if stale:
                print(
                    f"warning: {len(stale)} vendored pack(s) due for review "
                    f"({', '.join(stale)}); run `bossku skills stocktake`"
                )
            return 0
        if args.command == "uninstall":
            result = uninstall_user(root=root, home=home, purge=args.purge)
            _emit(result, args.as_json, _uninstall_summary)
            return 1 if _hook_failed(result.get("hooks_removed") or {}) else 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _install_choices(parser: argparse.ArgumentParser) -> None:
    """--claude/--agents/--harness/--fit-skill-list (and their --no- forms). Left unset, `install` and `update` keep the saved choice."""
    for flag, what in (("claude", "the skills in ~/.claude/skills (off when a Claude Code plugin serves them)"),
                       ("agents", "the subagent contracts in ~/.claude/agents"),
                       ("harness", "the Node gates and deny rules in ~/.claude/settings.json")):
        parser.add_argument(f"--{flag}", action=argparse.BooleanOptionalAction, default=None,
                            help=f"install {what}; default: keep the saved choice (on for a first install)")
    parser.add_argument("--fit-skill-list", action=argparse.BooleanOptionalAction, default=None,
                        help="raise skillListingBudgetFraction in ~/.claude/settings.json so Claude Code keeps every skill "
                             "description on a 1M-context model (never lowers it; costs context in every session); "
                             "--no-fit-skill-list stops doing that and leaves the value as it is; "
                             "default: keep the saved choice (off for a first install)")
    parser.add_argument("--replace-rules-copy", action="store_true",
                        help="replace an edited or older copy of AGENTS.md at the top of ~/.claude/CLAUDE.md, "
                             "~/.codex/AGENTS.md or ~/.config/opencode/AGENTS.md; "
                             "the old file is kept beside it as <name>.bossku-bak")


def _choices(args) -> dict:
    names = ("claude", "agents", "harness", "fit_skill_list")
    return {name: getattr(args, name) for name in names if getattr(args, name, None) is not None}


def _update_with(root: Path | None, home: Path | None, choices: dict, replace_rules_copy: bool = False) -> dict:
    """`bossku update` with a choice: the refresh update_user does (saved profile and checkout), plus the choice.

    The saved vault stays in the config; passing it here would count as an explicit --vault and switch storage."""
    cfg = load_user_config(home)
    if root is None and cfg.get("installed_from"):
        root = Path(cfg["installed_from"])
    return install_user(root=root, home=home, profile=cfg.get("profile", "full"),
                        **({"replace_rules_copy": True} if replace_rules_copy else {}), **choices)


def _vault(args, home) -> int:
    from collections import Counter

    from bossku import vault

    if args.vault_cmd == "sync":
        _emit(vault.sync(args.project, home=home, force=True), args.as_json, _sync_summary)
        return 0
    plan = vault.plan_tidy(home=home)
    if not plan:
        print("Nothing to tidy (or no vault is configured).")
        return 0
    counts = Counter(step["action"] for step in plan)
    for step in plan:
        print(f"{step['action']:20s} {step['source']}" + (f"\n{'':20s} -> {step['target']}" if step["target"] else "") + f"\n{'':20s}    ({step['why']})")
    print("\n" + ", ".join(f"{n} {a}" for a, n in sorted(counts.items())))
    if not args.apply:
        print("Nothing was changed. Run again with --apply: a zip backup is made first and no note is deleted.")
        return 0
    result = vault.apply_tidy(plan, home=home)
    _emit(result, args.as_json, _tidy_summary)
    return 0 if result.get("status") == "ok" else 1


def _tools(args, home=None) -> int:
    from bossku import tools

    project = getattr(args, "project", None)
    if args.tools_cmd == "list":
        rows = tools.status_table(project, home)
        if getattr(args, "as_json", False):
            print(json.dumps(rows, indent=2))
            return 0
        print(f"{'tool':20s} {'status':10s} {'how':12s} what it is for")
        for row in rows:
            print(f"{row['id']:20s} {'installed' if row['installed'] else 'missing':10s} {row['kind']:12s} {row['purpose']}")
        print("\nNothing is installed unless you run `bossku tools install <tool> --yes`.")
        return 0
    tool = tools.BY_ID.get(args.tool)
    if tool is None:
        print(f"unknown tool {args.tool!r}; known: {', '.join(tools.BY_ID)}", file=sys.stderr)
        return 2
    info = tools.describe(tool, project, home)
    print(f"{tool.title}: {'already installed' if info['installed'] else 'not installed'}. {tool.purpose}.")
    if tool.note:
        print(f"Note: {tool.note}")
    print("Plan:" if info["automatic"] else "Install by hand:")
    for step in info["install"]:
        print(f"  {step}")
    if not args.yes:
        print("\nNothing was run. Add --yes to run the plan." if info["automatic"] else "")
        return 0
    result = tools.run_install(tool, project=project)
    print(result["message"])
    return 0 if result["ok"] else 1


def _hook_failed(hooks: dict) -> bool:
    """True when any hook installer reported an error. The JSON still lists every tool; only the exit code changes."""
    return any(isinstance(v, dict) and v.get("status") == "error" for v in hooks.values())


def _learn_summary(result: dict) -> str:
    lines = [f"{r['action']} {r['name']}" for r in result.get("landed", [])]
    if not result.get("ok"):
        lines.append(f"rejected intent {result['rejected']['index']}: {result['rejected']['error']}")
    return "\n".join(lines) or "Nothing landed."


def _log_hook(text: str, hook: str, event: str, home: Path | None, **extra) -> None:
    """One line in the event log for a Python hook (bossku/events.py): metadata only, and never an error."""
    try:
        from bossku.events import log_event   # not at module scope: most commands never log
        payload = json.loads(text) if text.strip() else {}
        if isinstance(payload, dict):
            log_event(payload, hook, event, home=home, **extra)
    except Exception:  # noqa: BLE001 - the log must never break a hook
        pass


def _emit(result: dict, as_json: bool, summary) -> None:
    """Scripts and agents read the JSON; a person at a terminal who did not pass --json gets a short summary instead."""
    text = None
    if not as_json and sys.stdout.isatty():
        try:
            text = summary(result)
        except Exception:  # noqa: BLE001 - the work is done; a summary bug must not turn it into an error exit
            pass
    print(text if text is not None else json.dumps(result, indent=2))


_HOOK_NAMES = {"claude_code": "Claude Code", "claude_harness": "Claude Code safety gates", "cursor": "Cursor",
               "codex": "Codex", "opencode": "OpenCode"}
_HOOK_STATUS = {"installed": "set up", "already_installed": "already set up", "removed": "removed",
                "not_installed": "was not set up, nothing to remove", "skipped_no_node": "skipped"}


def _hook_lines(hooks: dict, indent: str = "  ") -> list[str]:
    lines = []
    for tool, info in hooks.items():
        if not isinstance(info, dict):
            continue
        status = info.get("status", "unknown")
        text = _HOOK_STATUS.get(status, status.replace("_", " "))
        if status == "skipped_not_found":
            text = f"skipped, nothing found at {info.get('path')}"
        note = info.get("message") or info.get("warning") or (info.get("features") or {}).get("warning")
        copies = info.get("copies_removed")
        if copies:   # said next to a warning too: the file was rewritten either way
            folded = f"{copies} duplicate hook cop{'y' if copies == 1 else 'ies'} removed"
            note = f"{note}; {folded}" if note else folded
        lines.append(f"{indent}{_HOOK_NAMES.get(tool, tool)}: {text}" + (f" ({note})" if note else ""))
    return lines


def _install_summary(r: dict, verb: str, profile: str, *, replace_asked: bool = False) -> str:
    lines = [f"Bossku is {verb} (skill profile: {profile}).",
             f"  Skills: {r['installed_count']} listed for your agents"
             + (f", and {r['library_count']} more one `bossku skills show <id>` away." if r["library_count"] else ".")]
    if not r["claude_count"]:
        lines.append("  Skills in ~/.claude/skills: left out (--no-claude).")
    if r["pruned_skills"]:
        lines.append(f"  Removed {len(r['pruned_skills'])} skills that Bossku no longer ships.")
    if r["agents_installed"]:
        lines.append(f"  Subagents: {len(r['agents_installed'])} contracts copied to ~/.claude/agents.")
    if r["agents_kept"]:
        lines.append(f"  Subagents left alone because the files are yours: {', '.join(r['agents_kept'])}.")
    if r["agents_removed"]:
        lines.append(f"  Subagents: {len(r['agents_removed'])} removed (--no-agents).")
    for host, got in sorted(r.get("host_agents", {}).items()):
        if host == "removed":
            if got:
                lines.append(f"  Subagents removed for {', '.join(sorted(got))} (--no-agents).")
            continue
        if got.get("installed"):
            lines.append(f"  Subagents for {host}: {len(got['installed'])} written.")
        if got.get("kept"):
            lines.append(f"  Subagents for {host} left alone because the files are yours: {', '.join(got['kept'])}.")
        for why in got.get("skipped", []):
            lines.append(f"  Subagents for {host} skipped: {why}.")
    if r["auto_memory_instructions"]:
        lines.append(f"  Memory and voice rules written to: {', '.join(r['auto_memory_instructions'])}")
    lines.extend("  " + item for item in r.get("memory_upgrade", []))
    lines += _rules_copy_lines(r.get("rules_copy"), replace_asked=replace_asked)
    fit = r.get("skill_listing")
    if fit:
        lines.append("  " + _fit_summary(fit))
    lines += ["  Hooks:", *_hook_lines(r["hooks"], "    ")]
    if _hook_failed(r["hooks"]):
        return "\n".join(lines + ["Next: fix the error above, then run `bossku hooks install`."])
    return "\n".join(lines + ["Next: cd your-project && bossku init ." if verb == "installed" else "Next: bossku doctor"])


def _rules_copy_lines(rc: dict | None, *, replace_asked: bool = False) -> list[str]:
    rc = rc or {}
    replace_asked = replace_asked or rc.get("replace_asked", False)
    if replace_asked and not rc.get("source_ok"):
        return ["  Rules copy not replaced: the Bossku AGENTS.md could not be used as the source."]
    lines = []
    if rc.get("refreshed"):
        lines.append(f"  Rules copy refreshed in: {', '.join(rc['refreshed'])}")
    if rc.get("adopted"):
        lines.append(f"  Rules copy is now kept current in: {', '.join(rc['adopted'])}")
    for item in rc.get("replaced", []):
        lines.append(f"  Rules copy replaced in {item['path']} (old file kept as {item['backup']}).")
    for item in rc.get("skipped", []):
        where, why = item["path"], item["reason"]
        if why == "edited":
            lines.append(f"  Rules copy left alone in {where}: it was edited by hand. "
                         "`bossku update --replace-rules-copy` replaces it and keeps the old file beside it.")
        elif why == "unmanaged":
            lines.append(f"  Rules copy left alone in {where}: Bossku did not write it. "
                         "`bossku update --replace-rules-copy` replaces it and keeps the old file beside it.")
        elif why == "unreadable":
            lines.append(f"  Rules copy not checked in {where}: the file could not be read.")
        elif why == "source":
            lines.append(f"  Rules copy not touched in {where}: it is the Bossku AGENTS.md itself.")
        else:
            lines.append(f"  Rules copy not updated in {where}: the file could not be written.")
            if item.get("recovery"):
                lines.append(f"    Original bytes kept in {item['recovery']}.")
    if replace_asked and not (rc.get("replaced") or rc.get("skipped")):
        lines.append("  Rules copy: nothing to replace.")
    return lines


def _fit_summary(fit: dict) -> str:
    status = fit["status"]
    if status == "set":
        return (f"Skill list: skillListingBudgetFraction set to {fit['fraction']:g} in ~/.claude/settings.json "
                f"(was {'not set' if fit['was'] is None else format(fit['was'], 'g')}), so every description fits on a 1M-context model.")
    if status == "already_fits":
        return f"Skill list: skillListingBudgetFraction {fit['fraction']:g} is already enough, left as it is."
    detail = f"{status}: {fit['error']}" if fit.get("error") else status
    return f"Skill list: skillListingBudgetFraction not changed ({detail})."


def _init_summary(r: dict) -> str:
    here = Path(r["project"]).resolve() == Path.cwd().resolve()
    lines = [f"Set up {r['project']} for Bossku.",
             "  AGENTS.md has the Bossku block; CLAUDE.md and .omp/AGENTS.md import it.",
             f"  Project notes folder: {r['memory']}",
             "  .bossku/DESIGN.md: created, fill it in before the first UI work." if r["design_md"]
             else "  DESIGN.md: already there, left alone."]
    if r["portable_skills"]:
        lines.append(f"  Skills copied into the project: {r['portable_skills']}")
    target = "." if here else f'"{r["project"]}"'
    return "\n".join(lines + [f"Next: bossku doctor --project {target}"])


def _hooks_summary(r: dict, command: str) -> str:
    lines = ["Hooks:", *_hook_lines(r)]
    if all(str(v.get("status")).startswith("skipped") for v in r.values() if isinstance(v, dict)):
        return "\n".join(lines + ["Nothing was changed: none of these tools was found."])
    if _hook_failed(r):
        return "\n".join(lines + [f"Next: fix the error above, then run `bossku hooks {command}` again."])
    next_step = "bossku doctor" if command == "install" else "put them back any time with `bossku hooks install`."
    return "\n".join(lines + [f"Next: {next_step}"])


def _uninstall_summary(r: dict) -> str:
    lines = [f"Removed {len(r['removed_skills'])} skills and {len(r['removed_agents'])} subagent contracts."]
    others = r.get("removed_host_agents") or {}
    if others:
        lines.append("Also removed the subagents for " + ", ".join(f"{h} ({len(n)})" for h, n in sorted(others.items())) + ".")
    if not r["purged_config"]:
        return "\n".join(lines + ["The hooks and the config are still in place.",
                                  "Next: bossku uninstall --purge, to remove those too."])
    lines.append("Also removed the Bossku config and hooks"
                 + (f", and the Bossku rules from {len(r['cleaned_instructions'])} instruction file(s)." if r["cleaned_instructions"] else "."))
    return "\n".join(lines + _hook_lines(r["hooks_removed"] or {}) + ["Your projects and their notes were not touched."])


def _sync_summary(r: dict) -> str:
    if r.get("status") != "ok":
        why = r.get("reason", r.get("status"))
        hint = ['Next: bossku install --vault "/path/to/Obsidian/Vault" --memory-storage obsidian'] if why == "no vault configured" else []
        return "\n".join([f"Nothing was copied to the vault: {why}.", *hint])
    mirrored = r.get("mirrored") or {}
    changed = r.get("changed") or mirrored.get("changed") or []
    lines = []
    if r.get("exported"):   # sync_project lists files that were already the same as well, so this is not a count of copies
        lines.append(f"{len(r['exported'])} note file(s) are in the vault at {r['vault_dir']}.")
    elif r.get("vault_dir"):
        lines.append(f"Your notes are kept in the vault already: {r['vault_dir']}")
    if changed:
        more = " ..." if len(changed) > 5 else ""
        lines.append(f"Updated {len(changed)} file(s) in the vault: {', '.join(changed[:5])}{more}")
    if mirrored.get("status") == "error":
        lines.append(f"Mirroring auto-memory and rules to the vault failed: {mirrored.get('reason', 'unknown error')}")
    if r.get("conflicts"):
        lines.append(f"{len(r['conflicts'])} note file(s) were edited in the vault; your edit was saved as: {', '.join(r['conflicts'])}")
    return "\n".join(lines or ["The vault is already up to date."])


def _tidy_summary(r: dict) -> str:
    if r.get("status") == "skipped":
        return "Nothing was changed: no vault is available."
    done = ", ".join(f"{n} {action}" for action, n in r["done"].items() if n)
    lines = [f"Tidy finished ({r['status']}): {done or 'nothing to do'}.",
             f"A zip backup of the vault is at {r['backup']}. No note was deleted."]
    lines += [f"  failed: {item['step']} {item['source']} ({item['error']})" for item in r.get("failed", [])]
    return "\n".join(lines)


def _stocktake(root: Path | None, *, strict: bool = False, as_json: bool = False) -> int:
    rows = pack_stocktake(root)
    if as_json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"{'PACK':<20}{'KIND':<10}{'SKILLS':>7}{'LAST SYNCED':>14}{'AGE':>7}  STATUS")
        for r in rows:
            age = "never" if r["age_days"] is None else f"{r['age_days']}d"
            status = "OVERDUE" if r["overdue"] else "ok"
            print(f"{r['pack']:<20}{r.get('kind', 'vendored'):<10}{r['skills']:>7}{r['last_synced'] or '-':>14}"
                  f"{age:>7}  {status}")
        overdue = [r for r in rows if r["overdue"]]
        window = rows[0]["review_days"] if rows else 0
        print()
        if overdue:
            print(f"{len(overdue)} source(s) past the {window}-day review window:")
            for r in overdue:
                if r.get("kind") == "adapted":
                    print(f"  {r['pack']}: compare the adapted skills with {r['upstream'] or 'upstream'}, port what "
                          f"changed, then update last_synced under `adapted` in skills/vendored.json")
                else:
                    print(f"  {r['pack']}: re-vendor from {r['upstream'] or 'upstream'}, "
                          f"then update last_synced in skills/vendored.json")
        else:
            print(f"all {len(rows)} vendored packs and adapted sources within the {window}-day review window.")
        print("note: dates are recorded syncs, not a live upstream check.")
    return 1 if strict and any(r["overdue"] for r in rows) else 0


def _skill_audit(root: Path | None, *, as_json: bool = False) -> int:
    report = audit_skills(root)
    if as_json:
        print(json.dumps(report, indent=2))
        return 0
    print(
        f"skills: {report['skill_count']} "
        f"({report['custom_count']} custom, {report['vendored_count']} vendored)"
    )
    print(
        f"always-loaded descriptions: {report['description_chars']} chars "
        f"(~{report['approx_description_tokens']} tokens)"
    )
    print(
        f"custom descriptions: {report['custom_description_chars']} chars "
        f"(~{report['approx_custom_description_tokens']} tokens)"
    )
    print(f"descriptions over 300 chars: {len(report['descriptions_over_300_chars'])}")
    print(f"custom descriptions without 'Use when': {len(report['custom_descriptions_without_use_when'])}")
    print(f"skill bodies over 500 words: {len(report['bodies_over_500_words'])}")
    print(f"broken relative links: {len(report['broken_relative_links'])}")
    if report["broken_relative_links_by_pack"]:
        detail = ", ".join(
            f"{pack}={count}"
            for pack, count in report["broken_relative_links_by_pack"].items()
        )
        print(f"broken relative links by pack: {detail}")
    print(f"custom broken relative links: {len(report['custom_broken_relative_links'])}")
    return 0


def _doctor(root: Path | None, home: Path | None, project: Path | None = None) -> int:
    issues = gather_doctor_issues(root, home, project=project)
    if issues:
        print("doctor: issues found")
        for item in issues:
            print(f"  - {item}")
        for line in skill_listing_lines(home, project, only_warning=True):   # a warning too, not an issue
            print(line)
        return 1
    for line in format_doctor_success(root, home, version=__version__, project=project):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
