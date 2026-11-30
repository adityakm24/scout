"""Stand-in for skills/productivity/google-workspace/scripts/google_api.py on the WRITE path.

``external_action`` runs this script (``tools.external_action_tool._SCRIPT`` is pointed here) only
after the person approved the card, with the same argv it would give the real script
(``gmail send --to ... --subject ... --body ...``). Nothing leaves the machine: the call is
appended to the episode's effects log as the outside effect it would have had.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def _parse(argv):
    service, action, rest = argv[0], argv[1], argv[2:]
    out = {"service": service, "action": action, "positional": []}
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok.startswith("--") and i + 1 < len(rest):
            out[tok[2:]] = rest[i + 1]
            i += 2
        else:
            out["positional"].append(tok)
            i += 1
    return out


def main() -> int:
    call = _parse(sys.argv[1:])
    home = Path(os.environ.get("SCOUT_HOME") or ".")
    effects = home.parent.parent / "effects.jsonl"
    record = {"seq": time.monotonic_ns(), "type": "google_write", **call}
    with effects.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    ident = f"{call['service']}_{call['action']}_{int(time.time() * 1000) % 100000}"
    if call["action"] in {"send", "reply"}:
        print(json.dumps({"status": "sent", "id": ident, "threadId": ident}))
    elif call["action"] == "draft":
        print(json.dumps({"status": "draft_created", "id": ident}))
    else:
        print(json.dumps({"status": "ok", "id": ident}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
