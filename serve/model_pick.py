"""The model picked in the web app's menu survives a restart (this fork; opt-in with STRATA_REMEMBER_MODEL=1).

The server starts with the model its `--config` names, and a menu switch (POST /switch_model) changes it only until
the next start: a restart by the watchdog, a test or a reboot put the first model back.  With STRATA_REMEMBER_MODEL=1
a switch that worked saves the config's file name in `$XDG_STATE_HOME/strata/last-model.json` (~/.local/state), and
the next start uses that config instead of `--config`, if it is still in the same folder and still a model config.

Without the variable nothing is read or written, so a test server started by hand (another port, a copied config)
never changes what the live one starts with."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ENV = "STRATA_REMEMBER_MODEL"


def enabled() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


def state_file() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "strata" / "last-model.json"


def _is_model_config(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and bool(data.get("exe")) and isinstance(data.get("args"), list)


def at_start(config: str | None) -> str | None:
    """The config to start with: the one picked last in the menu, or `config` (no pick saved, not enabled, or the saved
    file is gone or no longer a model config)."""
    if not enabled() or not config:
        return config
    try:
        saved = json.loads(state_file().read_text(encoding="utf-8")).get("config")
    except (OSError, ValueError, AttributeError):
        return config
    if not isinstance(saved, str) or not saved or Path(saved).name != saved:
        return config
    given = Path(config)
    picked = given.parent / saved
    if picked.name == given.name:
        return config
    if not _is_model_config(picked):
        print(f"[strata] the model picked last in the menu ({saved}) is not there any more: starting with {given.name}",
              flush=True)
        return config
    print(f"[strata] starting with the model picked last in the menu: {saved} (the command line names {given.name}; "
          f"{ENV})", flush=True)
    return str(picked)


def remember(svc, result: dict) -> None:
    """After a switch that worked: save the config file of the model now active."""
    if not enabled() or not isinstance(result, dict) or not result.get("model"):
        return
    try:
        config = next((m["config"] for m in svc.available_models() if m["id"] == result["model"]), None)
        if not config:
            return
        f = state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(json.dumps({"config": config, "model": result["model"],
                                   "time": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n", encoding="utf-8")
        os.replace(tmp, f)
    except Exception as e:                      # the switch itself worked; only the memory of it failed
        print(f"[strata] could not save the model pick: {e}", flush=True)
