"""Verify the current local Codex turn before starting a Person EPG content review."""
import json
import os
from pathlib import Path
import sys
from uuid import UUID


def main():
    thread = str(UUID(os.environ["CODEX_THREAD_ID"]))
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    logs = list((home / "sessions").glob(f"*/*/*/rollout-*-{thread}.jsonl"))
    if len(logs) != 1:
        raise ValueError(f"Expected one active session log for {thread}, found {len(logs)}")
    current = None
    with logs[0].open(encoding="utf-8") as stream:
        for line in stream:
            if not line.endswith("\n"):
                break
            if '"turn_context"' in line:
                record = json.loads(line)
                if record.get("type") == "turn_context":
                    current = record["payload"]
    if current is None:
        raise ValueError("No recorded turn context yet")
    model, effort = current.get("model"), current.get("effort")
    print(json.dumps(dict(session_id=thread, turn_id=current.get("turn_id"),
                          model=model, reasoning_effort=effort)))
    return 0 if (model, effort) == ("gpt-6.2-sol", "high") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, OSError, ValueError) as error:
        sys.exit(f"Could not verify this review turn: {error}")
