"""Progressive tool disclosure, chosen per request route.

Three strategies:

- ``bridge`` — Scout's own ``tool_search`` / ``tool_describe`` / ``tool_call`` tools stand in for
  deferred tools (``tools/tool_search*.py``). Every route that declares nothing better, unchanged.
- ``native_anthropic`` — Anthropic's server tool search: every tool definition is sent, the
  deferrable ones with ``defer_loading: true``, plus the server search tool; Claude searches and
  the API loads what it finds. Scout's bridge tools are not sent on that route.
- ``none`` — ``tools.tool_search.enabled: off``: everything is sent eagerly.

A route gets a native strategy only when its provider profile declares it
(``ProviderProfile.native_tool_disclosure``, so a model-provider plugin opts in without a core
edit) AND that strategy's route gate passes (``_NATIVE_GATES``: API mode, endpoint, model). A
strategy is a request-time projection of ``agent.tools``: the tools snapshot itself never changes.

Cache safety: the native request's tool list (which tools, in what order, which deferred) is
built once per tool snapshot and reused, so it is byte-stable for the conversation; a tool loaded
by search is expanded server-side from a ``tool_reference`` and never reorders ``tools[]``.

The model is told what it can search for: the native plan carries a frozen guidance block (search
instruction + budgeted catalog of the deferred tools, the bridge's renderer) that the request
appends to the system prompt — Anthropic's guidance for tool search is to describe the available
tool categories there. It is built once with the plan, so it is byte-stable for the conversation.

Config (``config.yaml``): ``tools.always_loaded`` — tools that stay loaded on the native route
(the server search tool is always loaded too); ``tools.tool_search.native: auto|off``.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

logger = logging.getLogger(__name__)

STRATEGY_BRIDGE = "bridge"
STRATEGY_NATIVE_ANTHROPIC = "native_anthropic"
STRATEGY_NONE = "none"

# BM25 takes natural-language queries (up to 500 chars); the regex variant needs Python
# patterns, where a malformed pattern is a failed search the model has to retry. Scout's own
# bridge already teaches keyword queries, so BM25 is the closer fit.
ANTHROPIC_TOOL_SEARCH_TOOL = {"type": "tool_search_tool_bm25_20251119", "name": "tool_search_tool_bm25"}

def _default_always_loaded() -> tuple:
    from scout_backend.config_defaults import DEFAULT_CONFIG  # canonical default (config discovery reads it)
    return tuple(DEFAULT_CONFIG["tools"]["always_loaded"])


def _tool_name(tool_def: Dict[str, Any]) -> str:
    return (tool_def.get("function") or {}).get("name", "") if isinstance(tool_def, dict) else ""


@dataclass(frozen=True)
class DisclosureSettings:
    enabled: bool
    native: bool
    always_loaded: FrozenSet[str]
    defer_tools: FrozenSet[str]  # ``tools.tool_search.defer``: deferred on every route


def disclosure_settings(agent: Any) -> DisclosureSettings:
    """``tools.always_loaded`` + ``tools.tool_search.{enabled,native}``, read once per agent."""
    cached = getattr(agent, "_tool_disclosure_settings", None)
    if isinstance(cached, DisclosureSettings):
        return cached
    tools_cfg: Dict[str, Any] = {}
    try:
        from scout_backend.config import load_config_readonly
        raw = (load_config_readonly() or {}).get("tools")
        tools_cfg = raw if isinstance(raw, dict) else {}
    except Exception:
        logger.debug("tools config unreadable; using tool disclosure defaults", exc_info=True)
    from tools.tool_search import ToolSearchConfig, _tri_state
    search_cfg = tools_cfg.get("tool_search")
    always = tools_cfg.get("always_loaded")
    search = ToolSearchConfig.from_raw(search_cfg)
    settings = DisclosureSettings(
        enabled=search.enabled != "off", defer_tools=frozenset(search.effective_defer_tools),
        native=_tri_state((search_cfg or {}).get("native", "auto") if isinstance(search_cfg, dict) else "auto")
        != "off",
        always_loaded=frozenset(str(n).strip() for n in always if str(n).strip())
        if isinstance(always, (list, tuple)) else frozenset(_default_always_loaded()),
    )
    try:
        agent._tool_disclosure_settings = settings
    except (AttributeError, TypeError):
        pass
    return settings


def _anthropic_native_gate(agent: Any) -> bool:
    """Server tool search: Anthropic Messages wire, the provider's own endpoint, a Claude model
    that supports it (the same 4.5+ / Fable / Mythos set as context editing)."""
    from agent.anthropic_context_management import supports_context_editing
    from agent.anthropic_endpoints import _is_third_party_anthropic_endpoint
    return (
        getattr(agent, "api_mode", None) == "anthropic_messages"
        and not _is_third_party_anthropic_endpoint(getattr(agent, "_anthropic_base_url", None))
        and supports_context_editing(getattr(agent, "model", None))
    )


# Strategy key a provider profile may declare -> its route gate.
_NATIVE_GATES: Dict[str, Callable[[Any], bool]] = {STRATEGY_NATIVE_ANTHROPIC: _anthropic_native_gate}


def _declared_native_strategy(agent: Any) -> str:
    try:
        from providers import get_provider_profile
        profile = get_provider_profile(str(getattr(agent, "provider", "") or ""))
    except Exception:
        return ""
    declared = getattr(profile, "native_tool_disclosure", "") if profile is not None else ""
    return declared if isinstance(declared, str) else ""


def resolve_strategy(agent: Any) -> str:
    """The disclosure strategy for this agent's CURRENT route (re-checked per request, so a model
    switch or fallback changes it on the next call)."""
    settings = disclosure_settings(agent)
    if not settings.enabled:
        return STRATEGY_NONE
    declared = _declared_native_strategy(agent)
    gate = _NATIVE_GATES.get(declared)
    if settings.native and gate is not None and gate(agent):
        return declared
    return STRATEGY_BRIDGE


@dataclass(frozen=True)
class _NativePlan:
    key: Tuple[str, ...]
    tools: Tuple[Dict[str, Any], ...]  # loaded first, then deferred (``defer_loading: True``)
    deferred: FrozenSet[str]
    guidance: Optional[str]  # system text: search instruction + deferred catalog listing


def _stays_loaded(name: str, settings: DisclosureSettings) -> bool:
    """Loaded on the native route: named in ``always_loaded``; else deferred when ``tool_search.defer``
    names it; else loaded when it is a session-gated GUI surface or a tool the registry does not
    know (injected per session: memory-provider, context-engine, Bot Mode). Everything else defers."""
    from tools.tool_search import _DIRECT_SURFACE_TOOLSETS
    from tools.tool_search_catalog import _registry_toolset
    if name in settings.always_loaded:
        return True
    if name in settings.defer_tools:
        return False
    toolset = _registry_toolset(name)
    return toolset is None or toolset in _DIRECT_SURFACE_TOOLSETS


def _hidden_by_bridge(agent: Any, present: set) -> List[Dict[str, Any]]:
    """Definitions the bridge assembly deferred out of ``agent.tools`` (sorted, deterministic)."""
    try:
        import model_tools
        raw = model_tools.get_tool_definitions(
            enabled_toolsets=getattr(agent, "enabled_toolsets", None),
            disabled_toolsets=getattr(agent, "disabled_toolsets", None),
            quiet_mode=True, skip_tool_search_assembly=True) or []
    except Exception:
        logger.debug("deferred tool definitions unavailable", exc_info=True)
        return []
    from tools.tool_search_catalog import BRIDGE_TOOL_NAMES
    hidden = {_tool_name(t): t for t in raw if _tool_name(t) and _tool_name(t) not in present
              and _tool_name(t) not in BRIDGE_TOOL_NAMES}
    return [hidden[name] for name in sorted(hidden)]


def _native_plan(agent: Any) -> _NativePlan:
    from tools.tool_search_catalog import BRIDGE_TOOL_NAMES
    snapshot = [t for t in (getattr(agent, "tools", None) or []) if _tool_name(t)]
    key = tuple(_tool_name(t) for t in snapshot)
    cached = getattr(agent, "_native_disclosure_plan", None)
    if isinstance(cached, _NativePlan) and cached.key == key:
        return cached
    present = [t for t in snapshot if _tool_name(t) not in BRIDGE_TOOL_NAMES]
    candidates = present + _hidden_by_bridge(agent, {_tool_name(t) for t in present})
    settings = disclosure_settings(agent)
    loaded = [copy.deepcopy(t) for t in candidates if _stays_loaded(_tool_name(t), settings)]
    deferred = [{**copy.deepcopy(t), "defer_loading": True} for t in candidates
                if not _stays_loaded(_tool_name(t), settings)]
    plan = _NativePlan(key=key, tools=tuple(loaded + deferred), deferred=frozenset(map(_tool_name, deferred)),
                       guidance=_search_guidance(agent, deferred))
    agent._native_disclosure_plan = plan
    return plan


_SEARCH_TOOL_NAME = ANTHROPIC_TOOL_SEARCH_TOOL["name"]
_GUIDANCE = (
    "Tool search: more tools are connected than are loaded right now. Before you say a capability, "
    f"app or integration is unavailable, search for it with `{_SEARCH_TOOL_NAME}` (a short "
    "natural-language query naming the app and action, e.g. \"calendar search events\" or \"web "
    "search\"); matching tools load and you then call them by name. Every tool listed below exists in "
    "this session — load it by searching its name, never claim it is missing.")
_LISTING_HEADER = f"Deferred tools (load with `{_SEARCH_TOOL_NAME}`, then call by name):"


def _search_guidance(agent: Any, deferred: List[Dict[str, Any]]) -> Optional[str]:
    """Instruction + catalog of the deferred tools, frozen with the plan. Without it a model never
    searches for a capability it does not know exists (live: Haiku 5.5 said it had no calendar
    tool while ``search_calendar_events`` was deferred). Same budgeted, deterministic renderer as
    the bridge's listing (``tools.tool_search.listing_max_tokens`` / ``threshold_pct``),
    degrading full -> names -> per-server summary."""
    if not deferred:
        return None
    from tools.tool_search import ToolSearchConfig, listing_token_budget
    from tools.tool_search_catalog import build_catalog_listing_with_form
    try:
        from scout_backend.config import load_config_readonly
        raw = ((load_config_readonly() or {}).get("tools") or {}).get("tool_search")
    except Exception:
        raw = None
    config = ToolSearchConfig.from_raw(raw)
    context_length = getattr(getattr(agent, "context_compressor", None), "context_length", None)
    listing = None
    if config.listing != "off":
        listing, _form = build_catalog_listing_with_form(
            [{k: v for k, v in t.items() if k != "defer_loading"} for t in deferred],
            max_tokens=listing_token_budget(config, context_length if isinstance(context_length, int) else None),
            header=_LISTING_HEADER, search_name=_SEARCH_TOOL_NAME)
    return _GUIDANCE + ("\n\n" + listing if listing else "")


def search_guidance(agent: Any) -> Optional[str]:
    """The frozen tool-search guidance of the agent's native plan (call after ``request_tools`` says
    native tool search is on)."""
    plan = getattr(agent, "_native_disclosure_plan", None)
    return plan.guidance if isinstance(plan, _NativePlan) else None


def request_tools(agent: Any, tools_for_api: Optional[List[Dict[str, Any]]]) -> Tuple[Optional[List[Dict[str, Any]]], bool]:
    """``(tools to send, native tool search on?)`` for an Anthropic Messages request.

    Bridge / none: ``tools_for_api`` unchanged. Native: the frozen plan, with the request's cache
    breakpoint (the cache plan marked some tool in ``tools_for_api``) moved onto the last LOADED
    tool — the API rejects ``cache_control`` on a deferred one."""
    if not tools_for_api or resolve_strategy(agent) != STRATEGY_NATIVE_ANTHROPIC:
        return tools_for_api, False
    plan = _native_plan(agent)
    # The model calls a loaded-by-search tool by its own name: keep it a valid call target (a
    # tool-snapshot publish replaces the set, so re-assert per request).
    valid = getattr(agent, "valid_tool_names", None)
    if isinstance(valid, set) and not plan.deferred <= valid:
        valid.update(plan.deferred)
    tools = [dict(t) for t in plan.tools]
    marker = next((t["cache_control"] for t in reversed(tools_for_api)
                   if isinstance(t, dict) and isinstance(t.get("cache_control"), dict)), None)
    loaded = [i for i, t in enumerate(tools) if not t.get("defer_loading")]
    if marker is not None and loaded:
        tools[loaded[-1]] = {**tools[loaded[-1]], "cache_control": dict(marker)}
    return tools, True


__all__ = [
    "ANTHROPIC_TOOL_SEARCH_TOOL", "STRATEGY_BRIDGE", "STRATEGY_NATIVE_ANTHROPIC",
    "STRATEGY_NONE", "disclosure_settings", "request_tools", "resolve_strategy", "search_guidance",
]
