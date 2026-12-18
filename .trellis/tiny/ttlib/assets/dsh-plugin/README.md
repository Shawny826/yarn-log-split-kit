# @tiny-trellis/dsh-plugin

Native DeepSeek Harness (`>=0.2.2-rc.5`) Cordis plugin bundle for tiny-trellis.

## What it does

- **SessionStart (`agent/created`)**: When a root session opens in a Git repository containing `.trellis/tiny/tt.py`, runs `tt.py status --hook` and injects the status line as a compact `notice` context row.
- **Compaction recovery (`agent/pre-step`)**: If conversation compaction shadows the earlier status notice, re-runs `tt.py status --hook` once so the command prefix and workflow state remain visible.
- **End-of-turn checks (`agent/turn-stopping`)**: When `.trellis/tiny/checks/` contains active `.py` check scripts, runs `tt.py check --hook` and steers the agent to fix failures (exit code `2`), passing accurate `stop_hook_active` loop-guard state per turn.
- **Zero overhead elsewhere**: Non-tiny-trellis workspaces, subagents (`origin === 'subagent'`), and projects with no registered checks are skipped without spawning Python.

## Installing in DeepSeek Harness

- **Desktop / Web UI**: Open **Plugins -> Add plugin** and select this directory.
- **CLI**: `dsh plugin --profile web add <this-directory>` (or `--profile headless`, `--profile desktop` while Desktop is closed).
- **One-off CLI trial (no install)**: `dsh web --patch <this-directory>/overlay.patch.yml`.
