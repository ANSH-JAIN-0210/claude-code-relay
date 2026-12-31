import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import relay as r


class RelayTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve() / "demo project"
        self.root.mkdir()
        self.env = patch.dict(os.environ, LOCALAPPDATA=t.name)
        self.env.start()
        self.addCleanup(self.env.stop)
        p = patch.object(r, "HOME", Path(t.name) / "RelayClaude")
        p.start()
        self.addCleanup(p.stop)
        r.write(
            self.root / "package.json",
            {"scripts": {"test": "example"}, "dependencies": {"react": "1"}},
        )
        r.write(self.root / "CLAUDE.md", "My notes\r\n")
        r.write(
            self.root / r.SETTINGS,
            {
                "model": "sonnet",
                "hooks": {
                    "Stop": [{"hooks": [{"type": "command", "command": "echo hello"}]}]
                },
            },
        )
        r.configure(self.root, True)

    def fire(self, event, **kw):
        e = dict(cwd=str(self.root), hook_event_name=event, **kw)
        spec = r.settings(self.root)["hooks"][event][-1]["hooks"][0]
        cmd = [spec["command"], *spec["args"]]
        result = subprocess.run(
            cmd,
            input=json.dumps(e),
            text=True,
            capture_output=True,
            check=True,
            timeout=8,
        )
        output = json.loads(result.stdout)
        self.assertNotIn("systemMessage", output)
        return output.get("hookSpecificOutput", output)

    def test_full_session(self):
        self.assertIn("React", self.fire("SessionStart")["additionalContext"])
        ctx = self.fire("UserPromptSubmit", prompt="fix button private_string")[
            "additionalContext"
        ]
        self.assertIn("keyboard", ctx)
        self.assertIn("npm run test", ctx)
        self.fire("PostToolUse", tool_input={"file_path": "secret.tsx"})
        self.fire("Stop")
        self.assertIn(".tsx", r.read(self.root / "CLAUDE.md"))
        self.assertIn("Debug", r.read(self.root / "instructions.md"))
        state = r.read(r.HOME / r.key(self.root) / "state.json")
        self.assertNotIn("private_string", state)
        self.assertNotIn("secret", state)

    def test_remove(self):
        r.configure(self.root, True)
        self.assertEqual(len(r.settings(self.root)["hooks"]["Stop"]), 2)
        self.assertEqual(r.settings(self.root)["model"], "opusplan")
        r.configure(self.root, remove=True)
        self.assertEqual(r.read(self.root / "CLAUDE.md"), "My notes\r\n")
        self.assertFalse((self.root / "rules.md").exists())
        self.assertEqual(r.settings(self.root)["model"], "sonnet")
        self.assertEqual(len(r.settings(self.root)["hooks"]["Stop"]), 1)

    def test_pressure(self):
        for level, tool, background, deny in [
            ("critical", "Agent", False, True),
            ("critical", "Bash", True, True),
            ("critical", "Bash", False, False),
            ("normal", "Agent", False, False),
        ]:
            with patch.object(r, "resources", return_value=(level, "info")):
                result = r.handle(
                    self.root,
                    {},
                    dict(
                        hook_event_name="PreToolUse",
                        tool_name=tool,
                        tool_input=dict(run_in_background=background),
                    ),
                )
                self.assertEqual(
                    result.get("hookSpecificOutput", {}).get("permissionDecision")
                    == "deny",
                    deny,
                )

    def test_routing(self):
        with patch.object(r, "resources", return_value=("normal", "info")):
            for kind, model in [
                ("Explore", "haiku"),
                ("Plan", "opus"),
                ("general-purpose", "sonnet"),
            ]:
                inp = dict(prompt="task", subagent_type=kind)
                e = dict(
                    hook_event_name="PreToolUse", tool_name="Agent", tool_input=inp
                )
                self.assertEqual(r.handle(self.root, {}, e), {})
                result = r.handle(self.root, {}, e, True)["hookSpecificOutput"]
                self.assertEqual(
                    result,
                    {
                        "hookEventName": "PreToolUse",
                        "updatedInput": dict(inp, model=model),
                    },
                )
                inp["model"] = "sonnet"
                self.assertEqual(r.handle(self.root, {}, e, True), {})

    def test_memory_across_sessions(self):
        state = {}

        def event(name, sid="first", **kw):
            with patch.object(r, "resources", return_value=("normal", "info")):
                return r.handle(
                    self.root, state, dict(hook_event_name=name, session_id=sid, **kw)
                )

        event("UserPromptSubmit", prompt="fix button")
        event("UserPromptSubmit", "second", prompt="api")
        event("PostToolUse", tool_name="Edit", tool_input={"file_path": "private.tsx"})
        event(
            "PostToolUseFailure",
            tool_name="Bash",
            tool_input={"command": "npm run test"},
        )
        self.assertIn("test failed", event("PreCompact"))
        event("Stop")
        event("Stop", stop_hook_active=True)
        event("Stop", "second")
        self.assertEqual(state["memory"]["API"]["types"], [])
        restored = json.loads(json.dumps(state))
        self.assertNotIn("private", json.dumps(restored))
        ctx = event("UserPromptSubmit", "third", prompt="button")["hookSpecificOutput"][
            "additionalContext"
        ]
        self.assertIn("test failed", ctx)
        self.assertIn(".tsx", ctx)

    def test_budget(self):
        state = {}
        with patch.object(r, "resources", return_value=("normal", "info")):
            for _ in range(80):
                result = r.handle(
                    self.root,
                    state,
                    dict(hook_event_name="UserPromptSubmit", prompt="api button"),
                )
            self.assertEqual(result, {})
            self.assertLessEqual(state["used"], 2400)
            self.assertGreater(state["used"], 2200)
            r.handle(
                self.root, state, dict(hook_event_name="SessionStart", source="compact")
            )
            self.assertLessEqual(state["used"], 220)

    def test_pressure_history(self):
        state = {}
        with patch.object(r.time, "time", side_effect=[0, 4, 8, 100]):
            for free in [4.7, 4.0, 3.2]:
                result = r.pressure(state, "normal", f"{free} GB RAM")
            self.assertEqual(result, "falling")
            self.assertEqual(r.pressure(state, "normal", "4.0 GB RAM"), "normal")

    def test_file_recall_and_model(self):
        self.fire("UserPromptSubmit", prompt="fix a bug")
        self.fire(
            "PostToolUse",
            tool_name="Edit",
            tool_input={"file_path": str(self.root / "private.py")},
        )
        self.fire(
            "PostToolUseFailure", tool_name="Bash", tool_input={"command": "pytest"}
        )
        self.fire("Stop")
        self.fire("Stop", stop_hook_active=True)
        self.fire(
            "PostToolUse", tool_name="Agent", tool_response={"resolvedModel": "haiku"}
        )
        ctx = self.fire(
            "UserPromptSubmit", session_id="later", prompt="review private.py"
        )
        self.assertIn("pytest failed", ctx["additionalContext"])
        state = r.read(r.HOME / r.key(self.root) / "state.json")
        self.assertNotIn("private.py", state)
        self.assertEqual(json.loads(state)["actual_model"], "haiku")

    def test_verification_recovery(self):
        path = self.root / "cart.py"
        path.write_text("x = 1")
        self.fire("UserPromptSubmit", prompt="fix cart.py")
        self.fire("PostToolUse", tool_input={"file_path": str(path)})
        self.fire(
            "PostToolUseFailure", tool_name="Bash", tool_input={"command": "pytest"}
        )
        self.fire(
            "PostToolUse", tool_name="Bash", tool_input={"command": "npm run lint"}
        )
        self.fire("Stop")
        self.fire("Stop", stop_hook_active=True)

        def recall():
            return self.fire("UserPromptSubmit", prompt="review cart.py")[
                "additionalContext"
            ]

        self.assertIn("pytest failed", recall())
        self.fire("PostToolUse", tool_name="Bash", tool_input={"command": "pytest"})
        self.fire("Stop")
        path.write_text("x = 2")
        self.assertIn("changed since", recall())

    def test_retry_once(self):
        for event in ("PostToolUseFailure", "PostToolUse"):
            self.fire("UserPromptSubmit", prompt="fix cart.py")
            self.fire(
                "PostToolUse", tool_name="Edit", tool_input={"file_path": "cart.py"}
            )
            self.fire(
                event, tool_name="Bash", tool_input={"command": "python -m unittest"}
            )
            if event == "PostToolUse":
                self.fire(
                    "PostToolUse", tool_name="Edit", tool_input={"file_path": "cart.py"}
                )
            self.assertEqual(self.fire("Stop")["decision"], "block")
            self.fire(
                "PostToolUseFailure",
                tool_name="Bash",
                tool_input={"command": "python -m unittest"},
            )
            self.assertEqual(self.fire("Stop"), {})

    def test_independent_checks(self):
        self.fire("UserPromptSubmit", prompt="fix cart.py")

        def run(cmd):
            return self.fire(
                "PostToolUse", tool_name="Bash", tool_input={"command": cmd}
            )

        run("pytest")
        run("npm run lint")
        self.fire("PostToolUse", tool_name="Edit", tool_input={"file_path": "cart.py"})
        self.assertIn("remaining stale checks = 1", run("pytest")["additionalContext"])
        result = self.fire("Stop")
        self.assertIn("lint completed", result["reason"])
        self.assertNotIn("pytest", result["reason"])
        run("npm run lint")
        self.assertEqual(self.fire("Stop"), {})

    def test_failed_partial_rerun(self):
        self.fire("UserPromptSubmit", prompt="fix cart.py")

        def run(name, event="PostToolUse"):
            return self.fire(
                event,
                tool_name="Bash",
                tool_input={"command": "python -m unittest " + name},
            )

        run("test_total")
        run("test_empty")
        self.fire("PostToolUse", tool_name="Edit", tool_input={"file_path": "cart.py"})
        first = run("test_total", "PostToolUseFailure")
        self.assertIn("rerun failed", first["additionalContext"])
        self.assertIn("1 remaining", first["additionalContext"])
        last = run("test_empty")
        self.assertIn("Failed checks: 1", last["additionalContext"])
        self.assertEqual(self.fire("Stop"), {})

    def test_omitted_diagnostic(self):
        self.fire("UserPromptSubmit", prompt="check totals")
        for name, error in [("test_total", "5 != 6"), ("test_empty", "0 != 9")]:
            self.fire(
                "PostToolUseFailure",
                tool_name="Bash",
                tool_input={"command": "python -m unittest " + name},
                error="AssertionError: " + error,
            )
        result = self.fire(
            "Stop",
            last_assistant_message="test_total failed with 5 != 6. test_empty failed.",
        )
        self.assertEqual(result["decision"], "block")
        self.assertIn("test_empty", result["reason"])
        attempt = self.fire(
            "PreToolUse",
            tool_name="Bash",
            tool_input={"command": "python -m unittest test_empty"},
        )
        self.assertEqual(attempt["permissionDecision"], "deny")
        self.assertEqual(
            self.fire(
                "Stop",
                stop_hook_active=True,
                last_assistant_message="test_total 5 != 6, test_empty 0 != 9",
            ),
            {},
        )
        self.assertEqual(
            self.fire(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "python -m unittest test_empty"},
            ),
            {},
        )

    def test_agent_after_correction(self):
        state = {}

        def event(name, **fields):
            return r.handle(
                self.root, state, dict(hook_event_name=name, **fields), True
            )

        with patch.object(r, "resources", return_value=("normal", "info")):
            event("UserPromptSubmit", prompt="test")
            event(
                "PostToolUseFailure",
                tool_name="Bash",
                tool_input={"command": "python -m unittest test_total"},
            )
            event("Stop", last_assistant_message="failed")
            agent = dict(tool_name="Agent", tool_input={"subagent_type": "Explore"})
            denied = event("PreToolUse", **agent)["hookSpecificOutput"]
            self.assertEqual(denied["permissionDecision"], "deny")
            self.assertEqual(state["correction_blocks"], 1)
            event(
                "Stop",
                stop_hook_active=True,
                last_assistant_message="test_total failed",
            )
            allowed = event("PreToolUse", **agent)["hookSpecificOutput"]
            self.assertEqual(allowed["updatedInput"]["model"], "haiku")
            self.assertNotIn("permissionDecision", allowed)

    def test_verification_status(self):
        state = {
            "sessions": {
                "a": {
                    "outcomes": {"one": "test failed", "two": "test completed"},
                    "stale": {"two": "test completed"},
                }
            }
        }
        self.assertIn("2 checks", r.verification_status(state))
        self.assertIn("1 stale", r.verification_status(state))
        self.assertIn("1 failed", r.verification_status(state))

    def test_outside(self):
        self.assertEqual(
            r.hook(
                r.key(self.root),
                dict(cwd=str(self.root.parent), hook_event_name="SessionStart"),
            ),
            {},
        )

    def test_markers(self):
        with self.assertRaises(ValueError):
            r.replace_block(r.START, "new")

    def test_clean_repo(self):
        p = self.root / "empty"
        p.mkdir()
        r.configure(p)
        self.assertNotIn("model", r.settings(p))
        r.configure(p, remove=True)
        self.assertFalse((p / r.SETTINGS).exists())
        self.assertFalse((p / "CLAUDE.md").exists())


if __name__ == "__main__":
    unittest.main()
