# Relay for Claude Code Desktop

Windows prototype for local Code sessions. Requires Python 3.12+ with Tk. No pip packages, API keys or always-on service.

## Quick start

[Download the ZIP](https://github.com/ANSH-JAIN-0210/claude-code-relay/archive/refs/heads/main.zip) and extract it. Install [Python for Windows](https://www.python.org/downloads/windows/) with Tk and Python on PATH. Open Start Relay.cmd, select Demo and connect. Open Demo in Claude Desktop’s local Code tab. Ask Claude to explain cart.py and suggest a test. Refresh Relay to see the activity.

## Quick start

[Download the ZIP](https://github.com/ANSH-JAIN-0210/claude-code-relay/archive/refs/heads/main.zip) and extract it. Install [Python for Windows](https://www.python.org/downloads/windows/) with Tk and Python on PATH. Open Start Relay.cmd, select Demo and connect. Open Demo in Claude Desktop’s local Code tab. Ask Claude to explain cart.py and suggest a test. Refresh Relay to see the activity.

## Connect once per project

1. Keep the Relay folder in a stable, trusted location outside your repositories. Double-click **Start Relay.cmd**.
2. Choose a trusted project root. Select **Auto-route models** if you want model changes and have access to those models.
3. Click **Connect / update**. Open a fresh local Code session in that same folder in Claude Desktop. Review any hook or trust prompts. Separate worktrees need their own setup.
4. Try asking Claude to review a button layout or debug an API error. When the turn finishes, check the three Markdown files or click Refresh in Relay to see the last focus. The window can be closed while coding.

## What changes

- Relay adds eight command hooks to .claude/settings.local.json. It writes marked sections in CLAUDE.md, instructions.md and rules.md at connection, session start and turn completion. These files can appear in Git diffs. Keep your own text outside the markers. Review before committing.
- It detects root manifests and common checks. English prompt keywords select up to two topics per turn. The last 24 topic labels and 50 recognized edit extensions inform the summaries. Guidance comes from built-in templates. Relay never executes detected scripts.
- Each prompt receives selected workflow and rule guidance. Custom text in instructions.md or rules.md is not automatically injected. This does not clear or resize Claude's conversation history.
- Optional routing sets the project model to opusplan. Desktop's model picker, availability and policy can override it. For Agent calls without an explicit model, Relay requests Haiku for Explore, Opus for Plan and Sonnet for general-purpose. Other roles are unchanged. Claude may reject modified inputs in auto mode. Relay never auto-approves tools. Usage and costs depend on your account.
- At prompt time, CPU at 90% or above, less than 3 GiB available RAM or less than 5 GiB free project disk triggers advice to work serially. After three busy readings within 90 seconds, or when three falling memory samples project less than 1 GiB free within 15 seconds, Relay declines new flagged background jobs. Under 1 GiB free RAM or disk, Relay denies new Agent/Task calls and flagged background Bash/PowerShell launches. Foreground commands remain available. It samples on events, never kills processes and does not enforce OS quotas.

## Automatic verification

After a tracked edit, Relay asks Claude to repeat a failed foreground check or a check invalidated by a later edit. A Stop hook gives Claude one more opportunity to verify if it tries to finish early. Claude uses normal tool permissions. Relay limits its intervention to one retry cycle per turn. Persistent failures should be reported. Desktop may display an initial response before the Stop hook runs. Supported checks include common Node scripts, pytest, Python unittest, Cargo and Go checks. Relay cannot guarantee that Claude follows an instruction or that a command covers the changed code.

For individual Python unittest targets, Relay can request one report correction if Claude omits a failing test name or a recognized integer assertion mismatch. This uses the final message and error fields when supplied by Claude. Recent session records may contain test identifiers and numeric mismatch values. During report correction Relay denies new shell and agent calls through its existing PreToolUse hooks. It records whether the corrected message included the recognized diagnostics.

## Verification across turns

Relay remembers failed checks for edited files. A later lint run cannot clear a failed test. Repeat the same foreground command in a turn mentioning the file to clear its failure when Claude reports completion. Relay also compares a local hash of the file against its recorded version to flag later edits. This is a heuristic for files up to 2 MB. It cannot establish test coverage or detect changes in dependencies. No command text or file contents are retained.

## Memory and context

Mention a project-relative filename in a prompt to recall the last editing turn's topics and check outcome. Relay keeps up to 200 hashed paths locally. The dashboard shows the last agent model reported by Claude when available. Main model changes are recorded separately. Reconnect existing projects once to upgrade hook registrations.


Relay tracks completed turns, common extensions, and the last recognizable foreground check per topic. It distinguishes a completed tool call from a reported failure. Completion alone cannot establish test success. After two turns on a topic its history appears in instructions.md. Up to 16 recent session records are retained per project.

Session and prompt additions share a budget of 2,400 estimated tokens per session window, using three UTF-8 bytes per token. Each injection is limited to 220 estimated tokens, dropping to 100 near exhaustion. It resets at startup, clear or compaction. It excludes Claude's own messages, files and summaries. The PreCompact hook asks Claude to preserve decisions, failures and open work when Claude compacts. Relay does not force compaction or cap billing.

The dashboard refreshes every five seconds. Calls held counts declined tool launches. The requested agent model does not confirm which model the provider served. The included Demo project is disposable. The portable ZIP omits machine-specific hook settings. Connect Demo once after extracting it on another machine.

## Privacy and removal

Relay processes hook input locally, without network calls. It keeps project paths, topic labels, extension counts via a rolling list, resource readings and installation metadata under %LOCALAPPDATA%\RelayClaude. Initial backups there can contain private project instructions or settings. Relay does not save prompt bodies or code from hook events. Normal Claude processing still applies.

Choose the project again and click Disconnect before moving Relay. This removes matching hooks, generated sections and activity state, and restores the previous model if Relay's setting is still present. Backup files remain locally. If you edited hook entries manually, inspect settings.local.json for leftover Relay commands. Reopen the Code session after changing settings.

## Verification

Run python -B test_relay.py in this directory. Tests use temporary projects and simulated hook events. If updating from an earlier Relay build, use Connect / update once to migrate older hook commands to direct Python execution. Start a fresh local session. No Git Bash installation is needed. Live Desktop behavior depends on your client and account.

[Desktop integration](https://code.claude.com/docs/en/desktop) · [Hook events](https://code.claude.com/docs/en/hooks) · [Model settings](https://code.claude.com/docs/en/model-config)

