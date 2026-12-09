"""B7 — JSON run log.

Purpose:   store everything one run used and produced (inputs, every DataPoint with its SourceRef,
           assumptions, WACC, solve result, flags) as a JSON file, so a run can be traced and replayed.
Level:     1 Code (serialisation; no LLM).
Inputs:    RunResult (models.py); runs directory (config.RUNS_DIR by default in the pipeline).
Outputs:   `{runs_dir}/{run_id}.json` = dataclasses.asdict(run) with dates/datetimes as ISO strings
           (dict keys such as fiscal years become strings, as JSON requires). load_run_log(path) → dict.
Failure:   - Empty run_id or one containing a path separator → RdcfError (no file written).
           - The file is written to a temporary name and renamed, so a crash never leaves a half file.
           - load_run_log on a missing / invalid file → the OSError / json.JSONDecodeError propagates.
"""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
from datetime import date, datetime

from rdcf.models import RdcfError, RunResult

COMPONENT_ID = "B7"


def _default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, pathlib.Path):
        return str(o)
    if dataclasses.is_dataclass(o):
        return dataclasses.asdict(o)
    raise TypeError(f"[{COMPONENT_ID}] cannot serialise {type(o).__name__}")


def write_run_log(run: RunResult, runs_dir: pathlib.Path) -> pathlib.Path:
    """Write `{runs_dir}/{run.run_id}.json` and return its path."""
    rid = str(run.run_id or "").strip()
    if not rid or "/" in rid or "\\" in rid or rid in (".", ".."):
        raise RdcfError(f"[{COMPONENT_ID}] Invalid run id {run.run_id!r}: cannot be used as a file name.")
    runs_dir = pathlib.Path(runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{rid}.json"
    payload = {"component": COMPONENT_ID, **dataclasses.asdict(run)}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, default=_default, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_run_log(path: pathlib.Path) -> dict:
    """Read a run log written by write_run_log."""
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
