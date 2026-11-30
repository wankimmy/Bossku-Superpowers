"""A review packet: what a reviewer needs to know about the uncommitted change in a project, gathered by plain code.

The reviewing agent starts oriented (which files, which risky areas, which tests were skipped, what is out of scope)
instead of collecting that over many turns. No model is involved and nothing is written: this module only reads
git output and files. It never raises for ordinary failures (no git, not a repo, unreadable file); the packet says so.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePath

from bossku.redact import redact
from bossku.security import INFRA, MANIFESTS, is_security_relevant

# Markers that switch a test off outright. A skip with a condition (`skipIf`, `skipUnless`, `t.Skip()` under an `if`)
# is how a suite handles a missing tool, so those are left alone. Same pattern as SKIP_MARKER in hooks/post-edit.mjs,
# so the packet and the hook never disagree.
SKIP_MARKER = re.compile(
    r"\b(?:it|test|describe|context)\.(?:skip|todo)\b|\bx(?:it|describe|test)\s*\(|@pytest\.mark\.(?:skip|xfail)\b"
    r"|@unittest\.skip\s*\(|@unittest\.expectedFailure\b|@(?:Disabled|Ignore)\b|#\[ignore\]")

_MAX_UNTRACKED_BYTES = 8 * 1024
_MAX_UNTRACKED_LINES = 200
_MAX_READ_BYTES = 1_000_000   # a new file larger than this is listed, never read
_MAX_CRITERIA = 40

_MIGRATION = re.compile(r"(?:^|/)migrations?/|\.sql$", re.I)
# Whole words only, so `hooks/session-start.mjs` or `tokenizer.py` is not taken for login code; `session` and `token`
# count as a folder or a file of their own (`auth/session.py`, `tokens/`).
_AUTH = re.compile(
    r"(?<![a-z])(?:auth|authn|authz|authenticat\w*|authori[sz]\w*|log[-_]?(?:in|out)|sign[-_]?(?:in|up|out)|passw(?:or)?ds?|permissions?"
    r"|polic(?:y|ies)|oauth\d?|sso|jwt|rbac|acl)(?![a-z])"
    r"|(?:^|/)(?:sessions?|tokens?)(?:[./]|$)")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")   # LoginController -> Login-Controller, so each word is judged alone
_PAYMENTS = re.compile(r"payment|billing|invoice|checkout", re.I)
_TEST_DIR = re.compile(r"(?:^|/)(?:tests?|__tests__|spec)/", re.I)   # the same folders as TEST_FILE in hooks/post-edit.mjs
_TEST_NAME = re.compile(r"^(?:test_.*\.py|.*_test\.py|.*_test\.go|.*\.test\..*|.*\.spec\..*|.*Test\.php|.*Test\.java)$")
# A secret file is listed but its content is never put in the packet, even masked: masking is best effort.
# Every name the command guard refuses to commit (SECRET_NAME, the .env rule, .keystore and .aws/credentials in
# hooks/guard.mjs), and a little wider: here a *.pem, *.key, .npmrc or .pypirc is withheld whatever is inside,
# because a key shown by mistake costs more than a certificate hidden by mistake.
_CREDENTIAL = re.compile(
    r"^(?:id_(?:rsa|dsa|ecdsa|ed25519).*|.*\.(?:pem|key|p12|pfx|jks|keystore|kdbx|ovpn)|secrets\.json|credentials\.json"
    r"|creds\.md|[._]netrc|\.pgpass|\.npmrc|\.pypirc|\.htpasswd)$", re.I)
_ENV_FILE = re.compile(r"^\.env(?:\..+)?$", re.I)
# Copies of .env that are meant to be committed, and source files that only read env vars (the guard's list).
_ENV_NOT_SECRET = re.compile(r"\.(?:example|sample|template|dist|defaults?|vault|[cm]?[jt]sx?|py|rb|php|go|rs|sh|md)$", re.I)
_AWS_CREDENTIALS = re.compile(r"(?:^|/)\.aws/credentials$", re.I)
# A key pasted into a file with an innocent name is withheld too. The whole header line is needed, so code that only
# names the marker (this file, the guard) is still shown.
_PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
# Only files that run in production count as "source"; docs and config alone need no test.
_CODE_EXT = frozenset({
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".php", ".rb", ".cs", ".kt",
    ".swift", ".c", ".cc", ".cpp", ".h", ".hpp", ".vue", ".svelte"})
_CRITERION = re.compile(r"^(?:\d+[.)]\s|[-*]\s|\[ \])")
_DEEP_ORDER = ("auth", "payments", "migration", "infra", "manifest")


def _git(project: Path, *args: str) -> tuple[int, str]:
    """(returncode, stdout). -1 means git could not run at all (missing binary, timeout, bad folder)."""
    try:
        # A project's own git config can name programs to run: no file-system monitor here, and the diff commands
        # below pass --no-ext-diff and --no-textconv, so reading a change never starts one of them.
        done = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "core.fsmonitor=false", *args], cwd=str(project),
                              capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)
    return done.returncode, done.stdout.decode("utf-8", errors="replace")


def _is_credential(path: str) -> bool:
    name = PurePath(path).name
    if _ENV_FILE.match(name):
        return not _ENV_NOT_SECRET.search(name)
    if name.lower() == "debug.keystore":   # Android's shared debug key
        return False
    return bool(_CREDENTIAL.match(name) or _AWS_CREDENTIALS.search(path.replace("\\", "/")))


def _is_test(path: str) -> bool:
    return bool(_TEST_DIR.search(path) or _TEST_NAME.match(PurePath(path).name))


def _flags(path: str) -> list[str]:
    flags = []
    if is_security_relevant(path):
        flags.append("security")
    if PurePath(path).name.lower() in MANIFESTS:
        flags.append("manifest")
    if INFRA.search(path):
        flags.append("infra")
    if _MIGRATION.search(path):
        flags.append("migration")
    if _AUTH.search(_CAMEL.sub("-", path).lower()):
        flags.append("auth")
    if _PAYMENTS.search(path):
        flags.append("payments")
    if _is_test(path):
        flags.append("test")
    return flags


def _empty(base: str, error: str = "") -> dict:
    packet = {"git": True, "base": base, "files": [], "risk": [], "skip_markers": [], "diff": "", "cut": [],
              "source_changed": False, "tests_changed": False}
    if error:
        packet["git"] = False
        packet["error"] = error
    return packet


def _name_status(out: str) -> dict[str, str]:
    """path -> status letter from `git diff --name-status -z`; a rename or copy lists old then new path."""
    parts = out.split("\0")
    found: dict[str, str] = {}
    i = 0
    while i < len(parts) and parts[i]:
        code = parts[i][0]
        if code in "RC" and i + 2 < len(parts) + 1:
            found[parts[i + 2]] = "R" if code == "R" else "A"
            i += 3
        else:
            found[parts[i + 1]] = code if code in "MAD" else "M"
            i += 2
    return found


def _numstat(out: str) -> dict[str, tuple[int | None, int | None]]:
    """path -> (added, removed) from `git diff --numstat -z`; binary files give None."""
    parts = out.split("\0")
    found: dict[str, tuple[int | None, int | None]] = {}
    i = 0
    while i < len(parts) and parts[i]:
        added, removed, path = parts[i].split("\t", 2)
        step = 1
        if path == "":   # rename: the next two fields are the old and new path
            path = parts[i + 2] if i + 2 < len(parts) else ""
            step = 3
        found[path] = (int(added) if added.isdigit() else None, int(removed) if removed.isdigit() else None)
        i += step
    return found


def _split_sections(diff: str) -> list[str]:
    sections: list[str] = []
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            sections.append(line)
        elif sections:
            sections[-1] += line
    return sections


def _untracked_section(path: str, data: bytes) -> tuple[str, int, str | None]:
    """(diff text, line count, cut reason) for a new file shown as an all-added diff."""
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    size = 0
    reason = None
    for line in lines:
        size += len(line.encode("utf-8"))
        if len(kept) >= _MAX_UNTRACKED_LINES or size > _MAX_UNTRACKED_BYTES:
            reason = f"new file content cut at {_MAX_UNTRACKED_LINES} lines or 8 KB"
            break
        kept.append(line)
    body = "".join(f"+{line}" if line.endswith("\n") else f"+{line}\n" for line in kept)
    head = (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(kept)} @@\n")
    return head + body, len(lines), reason


def _fit(section: str, room: int) -> str:
    """The leading whole lines of `section` that fit in `room` UTF-8 bytes (never mid-line)."""
    out, size = [], 0
    for line in section.splitlines(keepends=True):
        size += len(line.encode("utf-8"))
        if size > room:
            break
        out.append(line)
    return "".join(out)


def build_packet(project: Path, *, scope: list[str] | None = None, brief: Path | None = None,
                 max_diff_bytes: int = 60_000) -> dict:
    """The review packet for the uncommitted change in `project` (see the module docstring and render_packet)."""
    project = Path(project)
    code, out = _git(project, "rev-parse", "--is-inside-work-tree")
    if code != 0 or out.strip() != "true":
        why = out.strip() if code == -1 else "not inside a git work tree"
        return _empty("none", f"git is not usable here: {why}")
    has_head = _git(project, "rev-parse", "--verify", "-q", "HEAD")[0] == 0
    base = "HEAD" if has_head else "none"
    packet = _empty(base)
    # Without a commit there is nothing to diff against, so the staged files stand in for the change.
    ref = ["HEAD"] if has_head else ["--cached"]
    common = ["diff", *ref, "--no-ext-diff", "--no-textconv", "--no-color", "-M", "--relative"]

    code, status_out = _git(project, *common, "--name-status", "-z")
    code2, num_out = _git(project, *common, "--numstat", "-z")
    code3, diff_out = _git(project, *common)
    code4, untracked_out = _git(project, "ls-files", "--others", "--exclude-standard", "-z")
    if -1 in (code, code2, code3, code4) or any(c != 0 for c in (code, code2, code3, code4)):
        packet["error"] = "git could not list the change; ask for the list of changed files"
    statuses = _name_status(status_out) if code == 0 else {}
    counts = _numstat(num_out) if code2 == 0 else {}
    sections = _split_sections(diff_out) if code3 == 0 else []

    entries: list[dict] = []   # each file with the diff section that goes with it
    cut: list[dict] = []
    for path, status in statuses.items():
        added, removed = counts.get(path, (None, None))
        header = next((s.split("\n", 1)[0] for s in sections if s.split("\n", 1)[0].endswith(f" b/{path}")), "")
        section = next((s for s in sections if s.split("\n", 1)[0] == header), "") if header else ""
        entries.append({"path": path, "status": status, "added": added, "removed": removed, "section": section})
    for path in (p for p in untracked_out.split("\0") if p):
        full = project / path
        section, added = "", None
        skipped = None
        try:
            # A link can point outside the project (at a key file, say), and a huge file would be read whole.
            if full.is_symlink():
                skipped = "symbolic link, not followed"
            elif full.stat().st_size > _MAX_READ_BYTES:
                skipped = f"large new file ({full.stat().st_size // 1024} KB), not read"
            data = b"" if skipped or _is_credential(path) else full.read_bytes()
        except OSError:
            skipped = "unreadable file"
        if skipped:
            cut.append({"path": path, "reason": skipped})
            entries.append({"path": path, "status": "??", "added": None, "removed": None, "section": ""})
            continue
        if _is_credential(path):
            cut.append({"path": path, "reason": "credential-like file, content withheld on purpose"})
        elif _PRIVATE_KEY.search(data.decode("latin-1")):
            cut.append({"path": path, "reason": "holds a private key, content withheld on purpose"})
        elif b"\0" in data:
            cut.append({"path": path, "reason": "binary file"})
        else:
            section, added, reason = _untracked_section(path, data)
            if reason:
                cut.append({"path": path, "reason": reason})
        entries.append({"path": path, "status": "??", "added": added, "removed": 0 if added is not None else None,
                        "section": section})

    entries.sort(key=lambda e: e["path"])
    diff_parts: list[tuple[str, str]] = []
    for e in entries:
        path = e["path"]
        e["flags"] = _flags(path)
        if e["status"] != "??":
            if _PRIVATE_KEY.search(e["section"]) and not _is_credential(path):
                e["section"] = ""
                cut.append({"path": path, "reason": "holds a private key, content withheld on purpose"})
            elif _is_credential(path):
                e["section"] = ""
                cut.append({"path": path, "reason": "credential-like file, content withheld on purpose"})
            elif e["added"] is None and e["removed"] is None and e["section"]:
                e["section"] = ""
                cut.append({"path": path, "reason": "binary file"})
        if e["section"]:
            diff_parts.append((path, redact(e["section"])))

    markers = []
    for path, text in diff_parts:
        if "test" in next(e["flags"] for e in entries if e["path"] == path):
            for line in text.splitlines():
                if line.startswith("+") and not line.startswith("+++") and SKIP_MARKER.search(line):
                    markers.append({"path": path, "text": line[1:].strip()})

    room = max_diff_bytes
    kept: list[str] = []
    for path, text in diff_parts:
        size = len(text.encode("utf-8"))
        if size <= room:
            kept.append(text)
            room -= size
            continue
        piece = _fit(text, room)
        if piece:
            kept.append(piece)
            room -= len(piece.encode("utf-8"))
        cut.append({"path": path, "reason": f"diff cut for size (limit {max_diff_bytes} bytes)"})

    files = [{k: e[k] for k in ("path", "status", "added", "removed", "flags")} for e in entries]
    all_flags = {f for e in files for f in e["flags"]}
    source = any(PurePath(e["path"]).suffix.lower() in _CODE_EXT and "test" not in e["flags"] for e in files)
    tests = "test" in all_flags
    risk = []
    if source and not tests:
        risk.append("source changed but no test file changed")
    if markers:
        risk.append(f"{len(markers)} skip marker(s) added in tests (a skipped test proves nothing)")
    deep = [f for f in _DEEP_ORDER if f in all_flags]
    if deep:
        risk.append("deep security pass: " + ", ".join(deep))
    packet.update(files=files, risk=risk, skip_markers=markers, diff="".join(kept), cut=cut,
                  source_changed=source, tests_changed=tests)

    if scope is not None:
        prefixes = [s.replace("\\", "/").removeprefix("./").strip("/") for s in scope]
        prefixes = [s for s in prefixes if s]
        packet["outside_scope"] = [e["path"] for e in files
                                   if not any(e["path"] == s or e["path"].startswith(s + "/") for s in prefixes)]
    if brief is not None:
        try:
            lines = Path(brief).read_text(encoding="utf-8", errors="replace").splitlines()
            packet["criteria"] = [redact(s) for s in (ln.strip() for ln in lines) if _CRITERION.match(s)][:_MAX_CRITERIA]
        except OSError:
            packet["criteria"] = [f"the brief could not be read: {brief}"]
    return packet


def render_packet(packet: dict) -> str:
    """Compact plain text for a model to read."""
    if not packet.get("git", True):
        return (f"Review packet unavailable: {packet.get('error', 'git is not usable here')}. "
                "Ask the user for the list of changed files instead.")
    base = packet.get("base", "HEAD")
    if not packet["files"]:
        where = "HEAD" if base == "HEAD" else "the index (no commit yet)"
        return f"Nothing to review: no uncommitted changes against {where}."
    lines = [f"Review packet: {len(packet['files'])} changed file(s) against {base}"]
    if packet.get("error"):
        lines.append(f"Warning: {packet['error']}")
    for f in packet["files"]:
        added = "?" if f["added"] is None else f["added"]
        removed = "?" if f["removed"] is None else f["removed"]
        flags = f"  [{', '.join(f['flags'])}]" if f["flags"] else ""
        lines.append(f"{f['status']:<2} +{added}/-{removed}  {f['path']}{flags}")
    if packet["risk"]:
        lines += ["", "Risk:"] + [f"- {r}" for r in packet["risk"]]
    if packet["skip_markers"]:
        lines += ["", "Skip markers added:"] + [f"- {m['path']}: {m['text']}" for m in packet["skip_markers"]]
    if "outside_scope" in packet:
        lines += ["", "Outside the stated scope:"] + ([f"- {p}" for p in packet["outside_scope"]] or ["- none"])
    if "criteria" in packet:
        lines += ["", "Acceptance criteria from the brief:"] + [f"- {c}" for c in packet["criteria"]]
    if packet["cut"]:
        lines += ["", "Left out of the diff below (read it with `git diff -- <path>`, or open the file):"]
        lines += [f"- {c['path']}: {c['reason']}" for c in packet["cut"]]
    lines += ["", "Diff:", packet["diff"].rstrip("\n")]
    return "\n".join(lines) + "\n"
