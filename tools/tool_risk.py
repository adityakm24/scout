"""What a tool declares about its own risk, so every protection works for ANY tool — Scout's,
MCP, a plugin's, or a benchmark harness's — without a list of names to keep in sync.

A tool passes ``risk=ToolRisk(...)`` to ``registry.register`` (plugins: ``ctx.register_tool``;
MCP tools derive it from the server's tool annotations, ``risk_from_mcp_annotations``). Two facets:

``output`` — how far its RESULT may be trusted when shown to the model:
  ``"trusted"``       Scout's own state and local tool output (default). NemoClaw's tool-result
                      rail still redacts secrets in it.
  ``"user_content"``  the user's own files, passed to the model verbatim (never rewritten).
  ``"untrusted"``     text from someone else (``kind`` says where: web, search, browser, email,
                      mcp, document, other). Wrapped in the untrusted-content envelope and, for
                      web/search/browser/email, screened for prompt injection.

``effects`` — what CALLING it can change:
  ``"none"``       reads only.
  ``"local"``      this machine, sandbox or session (files, terminal).
  ``"persistent"`` Scout's own standing state that later turns act on (memory, saved places,
                   scheduled jobs, skills): a poisoned write here acts long after the turn.
  ``"external"``   something outside Scout (a website, a mailbox, a smart home, a remote server).
  ``"financial"``  spends money or places an order.
``readonly_actions`` names values of an ``action`` argument that only read (cron ``list``), so
those calls count as ``none``. ``destinations`` names the arguments that say WHERE an external call
goes (a URL, a domain, a recipient); they are what the card surfaces. ``destructive`` marks a tool that
deletes or cancels something (MCP: ``destructiveHint``); such a call has no destination to trace, so
on a tainted turn it always asks.

On a TAINTED turn (outside content reached the model, ``agent/turn_taint.py``), a ``persistent``
call, a ``destructive`` call, or an ``external`` call to a destination taken from that content, needs
the card too
(``tainted_approval``); clean turns are never asked anything new.

``approval`` says how the card is decided: ``"policy"`` (default) follows the effects policy
(``approval_required``); ``"always"`` asks before every call; ``"self"`` means the tool shows its
own card (external_action, the MCP order card, the untrusted-server MCP gate), so the generic gate
stays out of the way and nobody is asked twice. ``action`` is the card's wording ("write a file").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

OUTPUTS = ("trusted", "user_content", "untrusted")
UNTRUSTED_KINDS = ("web", "search", "browser", "email", "mcp", "document", "other")
EFFECTS = ("none", "local", "persistent", "external", "financial")
APPROVALS = ("policy", "always", "self")


@dataclass(frozen=True, slots=True)
class ToolRisk:
    output: str = "trusted"
    kind: str = ""
    effects: str = "local"
    approval: str = "policy"
    action: str = ""
    destinations: tuple = ()
    readonly_actions: tuple = ()
    # Deletes or cancels something that cannot simply be redone (a file, an email, an event).
    destructive: bool = False

    def __post_init__(self) -> None:
        if self.output not in OUTPUTS:
            raise ValueError(f"ToolRisk.output must be one of {OUTPUTS}, got {self.output!r}")
        if (self.output == "untrusted") != bool(self.kind):
            raise ValueError("ToolRisk.kind is required for untrusted output and only for it")
        if self.kind and self.kind not in UNTRUSTED_KINDS:
            raise ValueError(f"ToolRisk.kind must be one of {UNTRUSTED_KINDS}, got {self.kind!r}")
        if self.effects not in EFFECTS:
            raise ValueError(f"ToolRisk.effects must be one of {EFFECTS}, got {self.effects!r}")
        if self.approval not in APPROVALS:
            raise ValueError(f"ToolRisk.approval must be one of {APPROVALS}, got {self.approval!r}")

    @property
    def untrusted_kind(self) -> Optional[str]:
        return self.kind or None


def untrusted(kind: str, *, effects: str = "none", approval: str = "policy", action: str = "",
              destinations: tuple = ()) -> ToolRisk:
    return ToolRisk(output="untrusted", kind=kind, effects=effects, approval=approval, action=action,
                    destinations=destinations)


# Undeclared Scout tools: trusted output, local effects — what every core tool without a
# declaration was treated as before declarations existed (no envelope, no card).
BUILTIN_DEFAULT = ToolRisk()
# Undeclared tools from anywhere else (plugins, harnesses): effects unknown, so assume they reach
# outside Scout. Under the default policy that adds no card (today's UX); a deployment that sets
# ``security.approval.external_effects: always`` gets a card for them.
FOREIGN_DEFAULT = ToolRisk(effects="external")


def coerce_risk(value: Any) -> Optional[ToolRisk]:
    """A ``ToolRisk`` from a declaration (``ToolRisk`` or a plain dict, for plugin manifests)."""
    if value is None or isinstance(value, ToolRisk):
        return value
    if isinstance(value, Mapping):
        fields = {k: v for k, v in value.items() if k in ToolRisk.__dataclass_fields__}
        for key in ("destinations", "readonly_actions"):
            if key in fields:
                fields[key] = tuple(fields[key])
        return ToolRisk(**fields)
    raise TypeError(f"risk must be a ToolRisk or a dict, got {type(value).__name__}")


def _hint(annotations: Any, name: str) -> Optional[bool]:
    value = annotations.get(name) if isinstance(annotations, Mapping) else getattr(annotations, name, None)
    return value if isinstance(value, bool) else None


def risk_from_mcp_annotations(annotations: Any, *, kind: str = "mcp", approval: str = "policy") -> ToolRisk:
    """An MCP tool's risk from its annotations (``readOnlyHint``, ``destructiveHint``,
    ``idempotentHint``, ``openWorldHint``). Output is always untrusted: it comes from a server.
    ``readOnlyHint: true`` reads only; a tool that says it is neither destructive nor open-world
    stays local to its server's own domain; anything else, unannotated included, is external."""
    if _hint(annotations, "readOnlyHint") is True:
        effects = "none"
    elif _hint(annotations, "destructiveHint") is False and _hint(annotations, "openWorldHint") is False:
        effects = "local"
    else:
        effects = "external"
    destructive = effects != "none" and _hint(annotations, "destructiveHint") is True
    return ToolRisk(output="untrusted", kind=kind, effects=effects, approval=approval, destructive=destructive)


def external_effects_policy() -> str:
    """``security.approval.external_effects``: ``declared`` (default) or ``always``."""
    try:
        from scout_backend.config import cfg_get, load_config_readonly
        value = cfg_get(load_config_readonly(), "security", "approval", "external_effects", default="declared")
    except Exception:
        return "declared"
    return "always" if str(value).strip().lower() in ("always", "true", "all") else "declared"


def approval_required(risk: ToolRisk, *, external_effects: Optional[str] = None) -> bool:
    """Whether the generic gate shows a card before a call. A financial effect always does (unless
    the tool shows its own order card); an external one only under ``external_effects: always``."""
    if risk.approval == "always":
        return True
    if risk.approval == "self":
        return False
    if risk.effects == "financial":
        return True
    if risk.effects == "external":
        return (external_effects or external_effects_policy()) == "always"
    return False


def call_effects(risk: ToolRisk, args: Optional[Mapping[str, Any]]) -> str:
    """The effects of THIS call: a declared read-only ``action`` value reads only."""
    if risk.readonly_actions and isinstance(args, Mapping) and args.get("action") in risk.readonly_actions:
        return "none"
    return risk.effects


def tainted_approval(risk: ToolRisk, args: Mapping[str, Any], trusted_text: str,
                     tainted_text: str = "") -> Optional[list]:
    """On a tainted turn: ``None`` when the call may proceed as on a clean turn, else the list of
    destinations to surface on the card (empty for a persistent write). Tools that show their own
    card (``self``) keep it; ``always`` tools already ask."""
    if risk.approval != "policy":
        return None
    effects = call_effects(risk, args)
    if effects == "persistent" or (risk.destructive and effects != "none"):
        return []
    if effects == "external" and risk.destinations:
        from agent.turn_taint import untrusted_destinations

        foreign = untrusted_destinations(risk.destinations, args, trusted_text, tainted_text)
        return foreign or None
    return None


_EFFECT_PHRASES = {
    "financial": "spend money or place an order", "external": "change something outside Scout",
    "persistent": "change what Scout remembers or runs later",
    "local": "change files or state on this machine", "none": "run",
}


def approval_action(tool_name: str, risk: ToolRisk) -> str:
    """The card's "Scout needs your OK to …" wording."""
    return risk.action or f"run {tool_name}, which can {_EFFECT_PHRASES[risk.effects]}"


def tool_risk(tool_name: Optional[str]) -> ToolRisk:
    """The declaration of a registered tool (the active profile's entry first). A name nothing
    registered is one of Scout's own injected tools (Bot Mode's message tools): every plugin, MCP and
    harness tool is registered, since that is the only way the model can call it."""
    if not tool_name:
        return BUILTIN_DEFAULT
    from tools.registry import discover_builtin_tools, registry

    entry = registry.get_entry(tool_name)
    if entry is None and not _builtins_discovered[0]:
        # A caller that runs before model_tools (a replay helper, a bare script) still sees the
        # built-ins' declarations; discovery is idempotent and runs at most once from here.
        _builtins_discovered[0] = True
        discover_builtin_tools()
        entry = registry.get_entry(tool_name)
    return entry.risk if entry is not None else BUILTIN_DEFAULT


_builtins_discovered = [False]
