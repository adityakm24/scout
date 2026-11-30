"""Cheap helper-model default for unpinned auxiliary tasks when the main model is Claude.

``auxiliary.<task>.provider: auto`` means "inherit the main model" — except that side work
(compression summaries, titles, approval classification, background memory review, curator,
memory query rewrite, monitor scoring, vision, ...) does not need a frontier model, and on a
Claude main route the same credentials also serve Claude Haiku at a fraction of the price.
So an UNPINNED task whose main route is a Claude model on a provider in
``_HELPER_MODEL_BY_PROVIDER`` resolves to that provider's helper model, same provider, same
credentials. An explicit ``auxiliary.<task>.model`` always wins (``task_model_pinned``), and
tasks whose output IS the user-facing answer stay on the main model.

One decision point for every aux resolution path: the auxiliary client's auto route
(``agent/auxiliary_client.py``), the background-review fork (``agent/background_review.py``)
and the curator (``agent/curator.py``). Haiku 5.5 is vision-capable, so vision may use it too.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

HAIKU_HELPER_MODEL = "claude-haiku-5-5"

# Canonical provider id -> helper model id on that route. Only routes known to serve the helper
# under the same credentials belong here (a route that 404s the helper would fail every aux call).
_HELPER_MODEL_BY_PROVIDER = {"anthropic": HAIKU_HELPER_MODEL}

# Tasks whose result is itself the product (a full code review, a MoA ensemble slot, a /btw
# answer): a cheaper model would be a silent quality downgrade, not a cost cut.
_MAIN_MODEL_TASKS = frozenset({"review", "moa_reference", "moa_aggregator", "side_question"})


def canonical_provider(provider: Optional[str]) -> str:
    name = str(provider or "").strip().lower()
    if not name:
        return ""
    try:
        from providers import get_provider_profile
        profile = get_provider_profile(name)
    except Exception:
        return name
    return str(getattr(profile, "name", "") or name).lower() if profile is not None else name


def cheap_helper_model(provider: Optional[str], model: Optional[str], task: Optional[str]) -> Optional[str]:
    """The helper model an unpinned ``task`` should use instead of ``model``, or None (stay on main).

    None unless ``provider`` serves a helper model and ``model`` is a non-Haiku Claude model; the
    caller is responsible for checking that the task is not pinned (``task_model_pinned``)."""
    if task in _MAIN_MODEL_TASKS:
        return None
    helper = _HELPER_MODEL_BY_PROVIDER.get(canonical_provider(provider))
    bare = str(model or "").strip().lower().rsplit("/", 1)[-1]
    if not helper or not bare.startswith("claude-") or "haiku" in bare:
        return None
    return helper


def task_model_pinned(task_cfg: Optional[Mapping[str, Any]]) -> bool:
    """True when ``auxiliary.<task>`` names a concrete model ("" / "auto" = unpinned)."""
    if not isinstance(task_cfg, Mapping):
        return False
    model = str(task_cfg.get("model") or "").strip().lower()
    return bool(model) and model != "auto"


def helper_model_for_task(
    provider: Optional[str], model: Optional[str], task: Optional[str],
    task_cfg: Optional[Mapping[str, Any]],
) -> Optional[str]:
    """``cheap_helper_model`` gated on the task being unpinned — the one call sites use."""
    if task_model_pinned(task_cfg):
        return None
    return cheap_helper_model(provider, model, task)


__all__ = ["HAIKU_HELPER_MODEL", "canonical_provider", "cheap_helper_model", "helper_model_for_task", "task_model_pinned"]
