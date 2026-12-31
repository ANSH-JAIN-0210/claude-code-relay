"""Relay for local Claude Code sessions on Windows. Python 3.12+."""

import ctypes, hashlib, json, os, re, sys, tempfile, time
from pathlib import Path
from collections import Counter
from contextlib import contextmanager

HOME = Path(os.environ["LOCALAPPDATA"]) / "RelayClaude"
FILES = ("CLAUDE.md", "instructions.md", "rules.md")
START, END = "<!-- Relay begin -->", "<!-- Relay end -->"
SETTINGS = ".claude/settings.local.json"
EVENTS = {
    "SessionStart": "",
    "UserPromptSubmit": "",
    "PreCompact": "",
    "PostToolUse": "^(Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell|Agent)$",
    "PostModelSwitch": "",
    "PostToolUseFailure": "^(Bash|PowerShell)$",
    "PreToolUse": "^(Agent|Task|Bash|PowerShell)$",
    "Stop": "",
}
AREAS = {
    "UI": (
        r"\b(ui|layout|css|frontend|component|button|page|design|responsive)\b",
        "Check narrow and wide layouts, keyboard focus and loading states.",
    ),
    "API": (
        r"\b(api|backend|endpoint|server|route|auth|database|sql|migration)\b",
        "Trace callers and check input validation, error paths and compatibility.",
    ),
    "Debug": (
        r"\b(debug|fix|broken|crash|bug|fails?|error|regression)\b",
        "Reproduce the failure first and verify the fix with a regression check.",
    ),
    "Testing": (
        r"\b(tests?|coverage|spec|pytest|jest)\b",
        "Start with the affected test and check both success and failure paths.",
    ),
    "Planning": (
        r"\b(architecture|architect|plan|redesign|refactor|migrate)\b",
        "Map dependencies, identify risky changes and define a verification plan before editing.",
    ),
    "Docs": (
        r"\b(docs?|readme|documentation|guide)\b",
        "Verify examples and commands against the current implementation.",
    ),
}


def key(root):
    return hashlib.sha256(str(root).lower().encode()).hexdigest()


def read(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"Linked file skipped for safety: {path}")
    if not path.exists():
        return ""
    if path.stat().st_size > 2_000_000:
        raise ValueError(f"File too large: {path}")
    return path.read_bytes().decode("utf8")


def data(path):
    return json.loads(read(path).lstrip("\ufeff") or "{}")


def write(path, body):
    if not isinstance(body, str):
        body = json.dumps(body, indent=2) + "\n"
    if read(path) == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(body.encode())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def locked(folder):
    import msvcrt

    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a+b") as f:
        f.seek(0)
        for _ in range(40):
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.05)
        else:
            raise TimeoutError("Relay busy")
        yield


def describe(root, state):
    stacks = []
    checks = []
    rules = [
        "Follow existing conventions in the affected module. Keep unrelated edits intact."
    ]
    for file, stack in [
        ("package.json", "Node"),
        ("tsconfig.json", "TypeScript"),
        ("pyproject.toml", "Python"),
        ("requirements.txt", "Python"),
        ("Cargo.toml", "Rust"),
        ("go.mod", "Go"),
        ("pom.xml", "Java"),
        ("Dockerfile", "Docker"),
        ("next.config.js", "Next.js"),
    ]:
        if (root / file).is_file() and stack not in stacks:
            stacks.append(stack)
    if "Node" in stacks:
        pm = next(
            (
                p
                for f, p in [
                    ("pnpm-lock.yaml", "pnpm"),
                    ("yarn.lock", "yarn"),
                    ("bun.lock", "bun"),
                    ("package-lock.json", "npm"),
                ]
                if (root / f).exists()
            ),
            "npm",
        )
        try:
            pkg = data(root / "package.json")
        except ValueError:
            pkg = {}
        if isinstance(pkg, dict):
            for s in ("lint", "typecheck", "test", "build"):
                if s in (pkg.get("scripts") or {}):
                    checks.append(f"`{pm} run {s}`")
            for dep, name in [("react", "React"), ("next", "Next.js"), ("vue", "Vue")]:
                if dep in (pkg.get("dependencies") or {}) and name not in stacks:
                    stacks.append(name)
        rules.append(
            f"Prefer {pm} for Node tasks unless the workspace specifies another manager. Avoid unrelated lockfile changes."
        )
    if "Python" in stacks and (
        (root / "tests").is_dir() or (root / "pytest.ini").exists()
    ):
        checks.append("`python -m pytest` if pytest is configured")
    if "Rust" in stacks:
        checks.append("`cargo test`")
    if "Go" in stacks:
        checks.append("`go test ./...`")
    areas = Counter(state.get("recent", [])).most_common(3)
    kinds = Counter(state.get("edits", [])).most_common(4)
    summary = "## Project context\nDetected stack: " + (
        ", ".join(stacks) or "Inspect the relevant module for tooling."
    )
    summary += "\n\nRecent Claude tasks: " + (
        ", ".join(a for a, n in areas) or "No history yet."
    )
    summary += "\n\nRecent edit types: " + (
        ", ".join(a for a, n in kinds) or "No history yet."
    )
    summary += "\n\nRelay supplies task-specific guidance on each prompt. See instructions.md and rules.md for details."
    guide = "## Workflow\n" + (
        "Available checks: "
        + ", ".join(checks)
        + ". Inspect scripts before running relevant checks."
        if checks
        else "Find the project's documented checks before verifying changes."
    )
    guide += "\n\nReport what changed and which checks actually ran."
    for a, n in areas:
        if a in AREAS:
            guide += f"\n\n**{a}** ({n} recent prompts) — " + AREAS[a][1]
    if "TypeScript" in stacks:
        rules.append("Preserve type safety and check affected interfaces.")
    if any(a == "UI" for a, n in areas):
        rules.append(
            "Reuse the project's components and design tokens where available."
        )
    if any(a == "API" for a, n in areas):
        rules.append(
            "Preserve public API contracts unless a breaking change was requested."
        )
    for topic, record in state.get("memory", {}).items():
        if record["turns"] >= 2:
            guide += "\n\n" + recall(topic, record)
    return [summary, guide, "## Working rules\n" + "\n".join("- " + s for s in rules)]


def replace_block(old, body):
    if START not in old and END not in old:
        return old + ("\n\n" if old else "") + START + "\n" + body + "\n" + END + "\n"
    if (
        old.count(START) != 1
        or old.count(END) != 1
        or old.index(START) > old.index(END)
    ):
        raise ValueError(
            "Invalid Relay markers. Repair the Markdown before continuing."
        )
    return old.split(START)[0] + START + "\n" + body + "\n" + END + old.split(END)[1]


def sync(root, state):
    changes = {
        root / f: replace_block(read(root / f), b)
        for f, b in zip(FILES, describe(root, state))
    }
    for path, body in changes.items():
        write(path, body)


def resources(root):
    memory = (ctypes.c_ulonglong * 8)()
    memory[0] = 64
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError()
    import shutil

    free = memory[2] / 2**30
    disk = shutil.disk_usage(root).free / 2**30

    def ticks():
        i, k, u = [ctypes.c_ulonglong() for _ in range(3)]
        if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(i), ctypes.byref(k), ctypes.byref(u)
        ):
            raise ctypes.WinError()
        return i.value, k.value + u.value

    i, t = ticks()
    time.sleep(0.12)
    j, v = ticks()
    cpu = max(0, min(100, round(100 * (1 - (j - i) / max(1, v - t)))))
    level = (
        "critical"
        if free < 1 or disk < 1
        else "busy" if free < 3 or disk < 5 or cpu >= 90 else "normal"
    )
    return level, f"{free:.1f} GB RAM free, {disk:.1f} GB disk free, CPU {cpu}%"


def recall(topic, record):
    common = Counter(record["types"]).most_common(3)
    line = f"{topic} history ({record['turns']} turns)"
    if common:
        line += ". Frequent edits: " + ", ".join(k for k, _ in common)
    if record.get("check"):
        line += ". Last observed check: " + record["check"]
    return line


def file_key(root, name):
    path = Path(name)
    if path.is_absolute():
        if not path.is_relative_to(root):
            return None
        path = path.relative_to(root)
    if ".." in path.parts:
        return None
    return hashlib.sha256((key(root) + path.as_posix().casefold()).encode()).hexdigest()


def file_recall(root, state, prompt):
    history = state.get("files", {})
    for name in re.findall(r"[\w./\\-]+\.\w+", prompt):
        record = history.get(file_key(root, name))
        if record:
            pending = record.get("pending", {})
            if pending:
                return (
                    "Unresolved checks for this file: "
                    + ", ".join(sorted(set(pending.values())))
                    + ". Verify before reporting completion."
                )
            if record.get("check") == "none observed":
                return "No check observed after the last edit. Verify this file before reporting completion."
            if record.get("snapshot") and record["snapshot"] != fingerprint(
                root / name
            ):
                return "This file changed since the last observed check. Reverify the current version."
            return (
                "Previously edited this file during "
                + ", ".join(record["topics"])
                + ". Last check in that turn: "
                + record["check"]
            )
    return ""


def fingerprint(path):
    try:
        if path.is_file() and path.stat().st_size <= 2_000_000:
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        pass
    return None


def remember(state, session):
    if not session.pop("active", False):
        return
    history = state.setdefault("files", {})
    for digest in dict.fromkeys(session.get("files", [])):
        if digest not in session.get("edited", []) and not session.get("outcomes"):
            continue
        previous = history.pop(digest, {})
        pending = previous.get("pending", {})
        for command_id, outcome in session.get("outcomes", {}).items():
            if command_id in session.get("stale", {}):
                pending[command_id] = outcome + " before a later edit"
            elif outcome.endswith("failed"):
                pending[command_id] = outcome
            else:
                pending.pop(command_id, None)
        history[digest] = {
            "topics": session["topics"],
            "check": session.get("check") or "none observed",
            "pending": dict(list(pending.items())[-12:]),
            "snapshot": (
                session.get("snapshots", {}).get(digest)
                if session.get("check")
                else None
            ),
        }
    while len(history) > 200:
        history.pop(next(iter(history)))
    for topic in session["topics"]:
        rec = state.setdefault("memory", {}).setdefault(
            topic, {"turns": 0, "types": []}
        )
        rec["turns"] += 1
        rec["types"] = (rec["types"] + session["types"])[-40:]
        if session.get("check"):
            rec["check"] = session["check"]


def budget(session, parts):
    # A conservative approximation for English templates. Keep complete lines.
    remaining = max(0, 2400 - session.get("used", 0))
    cap = min(remaining, 220 if remaining > 800 else 100)
    lines = []
    for line in parts:
        if not line or line in lines:
            continue
        trial = "\n".join(lines + [line])
        if (len(trial.encode()) + 2) // 3 <= cap:
            lines.append(line)
    result = "\n".join(lines)
    session["used"] = session.get("used", 0) + (len(result.encode()) + 2) // 3
    return result


def pressure(state, level, info):
    now = time.time()
    match = re.match(r"([0-9.]+) GB RAM", info)
    if not match:
        return level
    free = float(match[1])
    history = [p for p in state.get("samples", []) if 0 <= now - p[0] < 90]
    if not history or now - history[-1][0] >= 1:
        history.append([now, free, level])
    state["samples"] = history[-8:]
    if level == "critical":
        return level
    if len(history) >= 3:
        first, mid, last = history[-3:]
        elapsed = last[0] - first[0]
        if (
            elapsed >= 4
            and first[1] > mid[1] > last[1]
            and free < 5
            and free - 15 * (first[1] - free) / elapsed < 1
        ):
            return "falling"
        if level == "busy" and all(h[2] != "normal" for h in history[-3:]):
            return "sustained"
    return level


def failure_details(cmd, event):
    """Retain only a test identifier and a narrowly scoped diagnostic."""
    match = re.fullmatch(r"python -m unittest ([A-Za-z_][\w.]{0,120})", cmd)
    name = match[1].split(".")[-1] if match else ""
    error = str(event.get("error", ""))[:16000]
    assertion = re.search(r"AssertionError: (-?\d{1,12} != -?\d{1,12})\b", error)
    return {"name": name, "error": assertion[1] if assertion else ""}


def omitted_failures(session, message):
    missing = []
    for detail in session.get("failures", {}).values():
        name, error = detail["name"], detail["error"]
        if name and (name not in message or (error and error not in message)):
            missing.append(name)
    return missing


def handle(root, state, e, route=False):
    event = e["hook_event_name"]
    inp = e.get("tool_input", {})
    out = {"hookEventName": event}
    sid = hashlib.sha256(str(e.get("session_id", "local")).encode()).hexdigest()[:16]
    sessions = state.setdefault("sessions", {})
    session = sessions.pop(sid, {})
    sessions[sid] = session
    if len(sessions) > 16:
        sessions.pop(next(iter(sessions)))
    counts = session.setdefault("events", {})
    counts[event] = counts.get(event, 0) + 1
    state["event"] = event
    state["seen"] = time.strftime("%H:%M:%S")
    if event == "PostModelSwitch":
        state["main_model"] = str(e.get("to_model", ""))[:80]
        return {}
    if event == "PostToolUse" and e.get("tool_name") == "Agent":
        response = e.get("tool_response")
        if isinstance(response, dict) and response.get("resolvedModel"):
            state["actual_model"] = str(response["resolvedModel"])[:80]
        return {}
    if (
        event == "PreToolUse"
        and session.get("active")
        and session.get("correcting_report")
    ):
        state["correction_blocks"] = state.get("correction_blocks", 0) + 1
        out.update(
            permissionDecision="deny",
            permissionDecisionReason="Relay: finish the report from existing results. No further commands or agents are needed.",
        )
        return {"hookSpecificOutput": out}
    if event == "PreCompact":
        return (
            "Preserve the user's goal, decisions and rationale, changed paths, outstanding errors, tests and next step. Drop redundant logs and superseded attempts. Current focus: "
            + ", ".join(session.get("topics", ["General"]))
            + ". Latest check: "
            + session.get("check", "unknown")
            + ". Outstanding failures: "
            + ", ".join(
                v for v in session.get("outcomes", {}).values() if v.endswith("failed")
            )
        )
    if event in ("PostToolUse", "PostToolUseFailure") and e.get("tool_name") in (
        "Bash",
        "PowerShell",
    ):
        cmd = inp.get("command", "").strip()
        found = re.fullmatch(
            r"(?:(?:npm|pnpm|yarn|bun)(?: run)? (test|lint|typecheck|build)|(?:python -m )?(pytest)|python -m (unittest)|(?:cargo|go) (test|build|check))(?: [\w./= -]+)?",
            cmd,
        )
        if found and not inp.get("run_in_background"):
            session["check"] = next(x for x in found.groups() if x) + (
                " failed" if event == "PostToolUseFailure" else " completed"
            )
            command_id = hashlib.sha256(cmd.encode()).hexdigest()
            failures = session.setdefault("failures", {})
            if event == "PostToolUseFailure":
                failures[command_id] = failure_details(cmd, e)
            else:
                failures.pop(command_id, None)
            outcomes = session.setdefault("outcomes", {})
            if command_id in outcomes and (
                outcomes[command_id].endswith("failed")
                or command_id in session.get("stale", {})
            ):
                session.setdefault("retried", {})[command_id] = True
            outcomes[command_id] = session["check"]
            stale = session.setdefault("stale", {})
            was_stale = stale.pop(command_id, None)
            if was_stale and stale:
                if event == "PostToolUseFailure":
                    out["additionalContext"] = (
                        f"Relay: this rerun failed. Report the failure and rerun the {len(stale)} remaining stale checks before finishing."
                    )
                    return {"hookSpecificOutput": out}
                out["additionalContext"] = (
                    f"Relay: remaining stale checks = {len(stale)}. Rerun each outstanding command separately before reporting completion."
                )
                return {"hookSpecificOutput": out}
            if was_stale and any(
                value.endswith("failed") for value in outcomes.values()
            ):
                failed = sum(value.endswith("failed") for value in outcomes.values())
                out["additionalContext"] = (
                    f"Relay: all stale checks have been rerun. Failed checks: {failed}. "
                    "Name each failed check and its error in the final response. Distinguish successful checks from failures."
                )
                return {"hookSpecificOutput": out}
            if command_id in session.get("retried", {}):
                state["retry_result"] = session["check"]
            elif event == "PostToolUseFailure" and session.get("edited"):
                out["additionalContext"] = (
                    "Relay: a check failed after an edit. Rerun this exact check once before your final response, using normal permissions. Report any remaining failure."
                )
                return {"hookSpecificOutput": out}
        return {}
    if event == "PostToolUse":
        ext = Path(inp.get("file_path") or inp.get("notebook_path", "")).suffix.lower()
        if (
            ext
            in ".py .ts .tsx .js .jsx .css .html .go .rs .java .md .sql .vue .ipynb .cs .cpp .json".split()
        ):
            state["edits"] = (state.get("edits", []) + [ext])[-50:]
            session["types"] = (session.get("types", []) + [ext])[-24:]
            digest = file_key(
                root, inp.get("file_path") or inp.get("notebook_path", "")
            )
            if digest:
                session["files"] = (session.get("files", []) + [digest])[-50:]
                session.setdefault("edited", []).append(digest)
                session.setdefault("snapshots", {})[digest] = fingerprint(
                    root / (inp.get("file_path") or inp.get("notebook_path"))
                )
                session["check"] = ""
                session.setdefault("stale", {}).update(session.get("outcomes", {}))
                if session["stale"]:
                    out["additionalContext"] = (
                        f"Relay: Checks invalidated by this edit = {len(session['stale'])}. After your final edit, rerun each exact command separately before responding."
                    )
                    return {"hookSpecificOutput": out}
        return {}
    if event == "Stop":
        pending = {
            outcome
            for command_id, outcome in session.get("outcomes", {}).items()
            if command_id in session.get("stale", {})
            or (
                outcome.endswith("failed")
                and command_id not in session.get("retried", {})
            )
        }
        if (
            session.get("active")
            and session.get("edited")
            and pending
            and not session.get("retry")
            and not e.get("stop_hook_active")
        ):
            session["retry"] = True
            state["retry_result"] = "requested"
            return {
                "decision": "block",
                "reason": f"Relay verification: remaining stale checks = {len(session.get('stale', {}))}. Rerun each outstanding foreground command once using normal permissions. Failed or stale: "
                + ", ".join(sorted(pending))
                + ". Do not edit further. Report the actual outcomes or any permission blocker. Do not retry again.",
            }
        message = e.get("last_assistant_message")
        if (
            session.get("active")
            and message
            and not e.get("stop_hook_active")
            and not session.get("correcting_report")
        ):
            missing = omitted_failures(session, message)
            if missing:
                session["correcting_report"] = True
                return {
                    "decision": "block",
                    "reason": "Relay: your report omitted a failed check or its diagnostic. Include each failed check and its original error from the tool results, including "
                    + ", ".join(missing)
                    + ". Do not rerun commands or edit files.",
                }
        if session.pop("correcting_report", False):
            session["report_corrected"] = bool(message) and not omitted_failures(
                session, message
            )
        remember(state, session)
        sync(root, state)
        return {}
    level, info = resources(root)
    level = pressure(state, level, info)
    state["resources"] = level + " | " + info
    if event == "PreToolUse":
        if (level == "critical" and e.get("tool_name") in ("Task", "Agent")) or (
            level in ("critical", "falling", "sustained")
            and inp.get("run_in_background")
        ):
            state["held"] = state.get("held", 0) + 1
            out.update(
                permissionDecision="deny",
                permissionDecisionReason="Relay: "
                + info
                + ". Continue in the foreground without new agents. Avoid repeated retries.",
            )
        elif route and e.get("tool_name") == "Agent" and not inp.get("model"):
            model = {
                "Explore": "haiku",
                "Plan": "opus",
                "general-purpose": "sonnet",
            }.get(inp.get("subagent_type"))
            if not model:
                return {}
            out["updatedInput"] = {**inp, "model": model}
            state["route"] = model
        else:
            return {}
    elif event == "SessionStart":
        sync(root, state)
        if e.get("source") in ("compact", "clear", "startup"):
            session["used"] = 0
        out["additionalContext"] = budget(session, [describe(root, state)[0]])
    elif event == "UserPromptSubmit":
        prompt = e.get("prompt", "")[:12000]
        topics = [
            a for a, (pattern, _) in AREAS.items() if re.search(pattern, prompt, re.I)
        ][:2]
        if session.get("active"):
            remember(state, session)
        session.update(
            active=True,
            topics=topics or ["General"],
            types=[],
            files=[],
            check="",
            retry=False,
            correcting_report=False,
            report_corrected=False,
            retried={},
            failures={},
            stale={},
            outcomes={},
            snapshots={},
            edited=[],
        )
        for name in re.findall(r"[\w./\\-]+\.\w+", prompt):
            digest = file_key(root, name)
            if digest in state.get("files", {}):
                session["files"].append(digest)
                session["snapshots"][digest] = fingerprint(root / name)
        state["recent"] = (state.get("recent", []) + topics)[-24:]
        state["focus"] = ", ".join(topics) or "General"
        _, guide, rules = describe(root, state)
        parts = []
        if level != "normal":
            parts.append(
                "Resource pressure: "
                + info
                + ". Work serially and avoid background jobs."
            )
        parts.append(file_recall(root, state, prompt))
        parts.extend(AREAS[a][1] for a in topics)
        for topic in session["topics"]:
            rec = state.get("memory", {}).get(topic)
            if rec:
                parts.append(recall(topic, rec))
        parts.append(guide.split("\n")[1])
        parts.extend(rules.splitlines()[1:])
        if "Planning" in topics:
            parts.append("Consider entering plan mode for complex work if appropriate.")
        out["additionalContext"] = budget(session, parts)
    else:
        return {}
    if "additionalContext" in out:
        state["used"] = session["used"]
        if not out["additionalContext"]:
            return {}
    return {"hookSpecificOutput": out}


def settings(root):
    if (root / ".claude").resolve() != root / ".claude":
        raise ValueError("Linked .claude directory")
    return data(root / SETTINGS)


def command(root):
    interpreter = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        return [str(interpreter), "hook", key(root)]
    if interpreter.name.lower() == "pythonw.exe":
        interpreter = interpreter.with_name("python.exe")
    return [str(interpreter), "-I", str(Path(__file__).resolve()), "hook", key(root)]


def configure(root, plan=False, remove=False):
    folder = HOME / key(root)
    with locked(folder):
        s = settings(root)
        meta = data(folder / "install.json")
        if remove and not meta:
            raise ValueError("Relay isn't installed here.")
        if not meta:
            meta = {
                "root": str(root),
                "model": s.get("model"),
                "settings": (root / SETTINGS).exists(),
                "original": [f for f in FILES if (root / f).exists()],
            }
            for name in (*FILES, SETTINGS):
                if (root / name).exists():
                    write(folder / "backup" / name, read(root / name))
        hooks = s.setdefault("hooks", {})
        for event, matcher in EVENTS.items():
            rows = hooks.setdefault(event, [])
            if meta.get("cmd"):
                previous = entry(meta["cmd"], matcher)
                rows[:] = [row for row in rows if row.get("hooks") != previous["hooks"]]
            if not remove:
                rows.append(entry(command(root), matcher))
            if not rows:
                hooks.pop(event)
        if not hooks:
            s.pop("hooks")
        if meta.get("plan") and s.get("model") == "opusplan":
            if meta["model"] is None:
                s.pop("model")
            else:
                s["model"] = meta["model"]
        if remove:
            for f in FILES:
                p = root / f
                old = read(p)
                if old.count(START) == old.count(END) == 1 and old.index(
                    START
                ) < old.index(END):
                    a, b = old.split(START)[0], old.split(END)[1]
                    if a.endswith("\n\n"):
                        a = a[:-2]
                    if b.startswith("\n"):
                        b = b[1:]
                    if a + b or f in meta["original"]:
                        write(p, a + b)
                    else:
                        p.unlink()
            if not s and not meta["settings"]:
                (root / SETTINGS).unlink(missing_ok=True)
            else:
                write(root / SETTINGS, s)
            (folder / "install.json").unlink()
            (folder / "state.json").unlink(missing_ok=True)
            return
        meta.update(cmd=command(root), plan=plan, model=s.get("model"))
        if plan:
            s["model"] = "opusplan"
        sync(root, data(folder / "state.json"))
        write(folder / "install.json", meta)
        write(root / SETTINGS, s)


def entry(cmd, matcher):
    launch = (
        {"command": cmd[0], "args": cmd[1:]}
        if isinstance(cmd, list)
        else {"command": cmd}
    )
    return {
        "hooks": [{"type": "command", **launch, "timeout": 6}],
        **({"matcher": matcher} if matcher else {}),
    }


def hook(token, e):
    if not re.fullmatch("[0-9a-f]{64}", token):
        return {}
    folder = HOME / token
    with locked(folder):
        meta = data(folder / "install.json")
        if not meta:
            return {}
        root = Path(meta["root"]).resolve()
        if key(root) != token or not Path(e["cwd"]).resolve().is_relative_to(root):
            return {}
        state = data(folder / "state.json")
        result = handle(root, state, e, meta.get("plan", False))
        write(folder / "state.json", state)
        return result


def verification_status(state):
    sessions = state.get("sessions", {})
    if not sessions:
        return "Waiting for checks"
    session = next(reversed(sessions.values()))
    outcomes = session.get("outcomes", {})
    stale = session.get("stale", {})
    failed = sum(value.endswith("failed") for value in outcomes.values())
    return f"Latest turn    {len(outcomes)} checks    •    {len(stale)} stale    •    {failed} failed"


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox

    win = tk.Tk()
    win.title("Relay  /  Claude Code")
    win.minsize(680, 620)
    win.configure(bg="#101923")

    def label(text, size=11, color="#c7d4de", **kw):
        w = tk.Label(
            win,
            text=text,
            bg="#101923",
            fg=color,
            font=("Segoe UI", size),
            anchor="w",
            justify="left",
            wraplength=600,
            **kw,
        )
        w.pack(fill="x", padx=32, pady=5)
        return w

    label("RELAY     /     LOCAL PROJECTS", 10, "#71e0c4")
    label("Project control", 23, "white")
    label(
        "Choose a trusted project. Relay updates CLAUDE.md, instructions.md and rules.md and adds local Claude hooks. Keep this app folder in place."
    )
    path = tk.StringVar()
    plan = tk.BooleanVar()

    def refresh(live=False):
        if not path.get():
            return
        root = Path(path.get())
        try:
            folder = HOME / key(root)
            meta = data(folder / "install.json")
            state = data(folder / "state.json")
            if not live:
                plan.set(bool(meta.get("plan")))
            level, info = resources(root)
            status.config(
                text=("Connected" if meta else "Ready to connect")
                + "   /   "
                + level
                + "    •    "
                + info
                + "\n"
                + describe(root, state)[0].splitlines()[1]
                + "\nLast focus: "
                + state.get("focus", "No prompts recorded")
                + "    •    "
                + state.get("event", "Waiting for Claude")
                + " "
                + state.get("seen", "")
            )
            verification.config(text=verification_status(state))
            stats.config(
                text=f"Relay context   {state.get('used',0):,} / 2,400 est. tokens      •      Resource blocks   {state.get('held',0)}    •    Report blocks   {state.get('correction_blocks',0)}\nLast agent model requested   {state.get('route','None')}      •      Observed   {state.get('actual_model','pending')}"
            )
        except Exception as ex:
            if not live:
                messagebox.showerror("Project check", str(ex))

    def choose():
        p = filedialog.askdirectory(mustexist=True)
        if p:
            path.set(str(Path(p).resolve()))
            refresh()

    def button(parent, text, fn):
        tk.Button(
            parent,
            text=text,
            command=fn,
            bg="#71e0c4",
            fg="#101923",
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            padx=14,
            pady=7,
        ).pack(side="left", padx=(0, 10))

    def row():
        w = tk.Frame(win, bg="#101923")
        w.pack(fill="x", padx=32, pady=10)
        return w

    r = row()
    button(r, "Choose folder", choose)
    button(r, "Refresh", refresh)
    label("", 10, "#71e0c4", textvariable=path)
    status = label("No folder selected", 11, "white", height=3)
    verification = label("Waiting for checks", 10, "#71e0c4")
    stats = label(
        "Select a project to view context and activity.", 10, "#71e0c4", height=2
    )
    tk.Checkbutton(
        win,
        text="Auto-route models (may increase usage)",
        variable=plan,
        bg="#101923",
        fg="white",
        selectcolor="#243344",
        font=("Segoe UI", 10),
    ).pack(anchor="w", padx=28)
    label(
        "Opus for planning, Sonnet for execution and Haiku for Explore agents. Leave off to keep your current model settings.",
        10,
    )
    label(
        "Sustained pressure or falling RAM pauses new background launches. Below 1 GB free RAM or disk, Relay also blocks new agents.",
        10,
    )

    def apply(remove=False):
        if not path.get():
            return choose()
        try:
            configure(Path(path.get()), plan.get(), remove)
            refresh()
            messagebox.showinfo(
                "Relay",
                (
                    "Disconnected."
                    if remove
                    else "Connected. Start a fresh local Code session in this folder. Approve the hooks if prompted."
                ),
            )
        except Exception as ex:
            messagebox.showerror("Relay", str(ex))

    r = row()
    button(r, "Connect / update", apply)
    button(r, "Disconnect", lambda: apply(True))

    def tick():
        refresh(True)
        win.after(5000, tick)

    demo = (
        Path(sys.executable).parent / "Demo"
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent / "Demo"
    )
    if demo.is_dir() and (HOME / key(demo) / "install.json").exists():
        path.set(str(demo))
        refresh()
    win.after(5000, tick)
    win.mainloop()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "hook":
        try:
            answer = hook(sys.argv[2], json.load(sys.stdin.buffer))
            print(answer if isinstance(answer, str) else json.dumps(answer))
        except Exception as ex:
            print(
                json.dumps(
                    {"systemMessage": "Relay skipped this event: " + type(ex).__name__}
                )
            )
    else:
        gui()
