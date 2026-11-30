"""The risk declaration of an MCP tool (``tools/tool_risk.py``), derived at registration.

Output is always untrusted (it comes from a server; a mail server's tools are kind ``email`` so
they are screened like mail). Effects come from the tool's MCP annotations
(``risk_from_mcp_annotations``): no annotations means ``external``. The generic approval gate
stays out of a tool whose call already stops at its own card — a catalog/config ``spending`` tool
(the order card, ``mcp_tool_spending``) or a write-capable tool on a ``trust: untrusted`` server
(``mcp_tool_handlers._trust_gate_check``) — so nobody is asked twice.

Default policy (``security.approval.external_effects: declared``) adds no new card for any MCP
tool, so existing MCP users see exactly what they saw before; ``always`` asks before every
external-effect MCP call, which is the safe setting for unknown servers.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Mapping, Optional

from tools.tool_risk import ToolRisk, risk_from_mcp_annotations, untrusted

ANNOTATION_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
_MAIL_NAME_RE = re.compile(r"(?:^|[_\-.])(?:gmail|mail|email|outlook|inbox|imap)s?(?:$|[_\-.])", re.IGNORECASE)
# Generated resource/prompt utilities only read from the server.
UTILITY_RISK = untrusted("mcp")


def annotation_hints(mcp_tool: Any) -> dict:
    """The four MCP hints as a plain dict (SDK object or schema-cache dict); unset hints omitted."""
    annotations = getattr(mcp_tool, "annotations", None)
    out = {}
    for hint in ANNOTATION_HINTS:
        value = annotations.get(hint) if isinstance(annotations, Mapping) else getattr(annotations, hint, None)
        if isinstance(value, bool):
            out[hint] = value
    return out


def _is_spending_tool(server_name: str, tool_name: str) -> bool:
    try:
        from tools.mcp_tool_spending import spending_entry

        entry = spending_entry(server_name)
    except Exception:
        return False
    return entry is not None and tool_name in entry.spending.tools


def mcp_tool_risk(server_name: str, mcp_tool: Any, config: Optional[dict] = None) -> ToolRisk:
    tool_name = str(getattr(mcp_tool, "name", "") or "")
    hints = annotation_hints(mcp_tool)
    kind = "email" if _MAIL_NAME_RE.search(server_name) or _MAIL_NAME_RE.search(tool_name) else "mcp"
    if _is_spending_tool(server_name, tool_name):
        return untrusted(kind, effects="financial", approval="self")
    risk = risk_from_mcp_annotations(hints, kind=kind)
    trust = str((config or {}).get("trust") or "full").strip().lower()
    if risk.effects != "none" and trust != "full":
        return replace(risk, approval="self")
    return risk
