"""Per-machine runtime state in .trellis/tiny/.runtime/state.json."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .errors import TinyError
from .project import CONFIG_NAME, Project, load_local
from .snapshot import Snapshot, head_snapshot, pin_baseline, snapshot_from_dict


def _path(project: Project) -> Path:
    return project.runtime / "state.json"


def load_state(project: Project) -> dict:
    """The saved state, or an empty dict before init has recorded anything."""
    path = _path(project)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(project: Project, state: dict) -> None:
    path = _path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def load_baseline(project: Project, state: dict) -> Snapshot:
    """The snapshot recorded by the last finish (or by init).

    When an installed repository is cloned onto a new machine without `.runtime/`,
    seed the baseline from `HEAD` so commands work immediately while still
    reporting any uncommitted edits on that machine.
    """
    if "last_finish" not in state:
        if not (project.tool / CONFIG_NAME).is_file():
            raise TinyError("no baseline is recorded on this machine; run init")
        seeded = head_snapshot(project.root)
        state.update(record_baseline(project, state, seeded))
        return seeded
    return snapshot_from_dict(project.root, state["last_finish"])


def ensure_runtime(project: Project) -> None:
    """Ensure `.runtime/local.json` and `state.json` baseline exist on this machine."""
    load_local(project)
    load_baseline(project, load_state(project))


def record_baseline(project: Project, state: dict, snapshot: Snapshot) -> dict:
    """Save snapshot as the new baseline and return the new state."""
    pin_baseline(project.root, snapshot)
    new_state = {key: value for key, value in state.items() if key != "last_block"}
    new_state["last_finish"] = snapshot.to_dict()
    new_state["last_pass"] = snapshot.key
    save_state(project, new_state)
    return new_state
