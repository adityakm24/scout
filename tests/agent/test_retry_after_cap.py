"""Every model-API retry path honours a provider's Retry-After under ONE ceiling.

The main retry loop (``turn_recovery.compute_error_backoff``) capped provider cooldowns at 600s
while the post-exhaustion recovery ladder (``turn_recovery_autorecover.ladder_wait_seconds``)
capped them at 120s, so a 171s Anthropic Tier 1 bucket reset was honoured by one path and
re-tripped by the other (#26293). Both now read ``network.max_retry_after_seconds``.
"""
from types import SimpleNamespace

import pytest

from agent.agent_init import _apply_agent_section
from agent.retry_utils import max_retry_after_seconds
from agent.turn_recovery import compute_error_backoff
from agent.turn_recovery_autorecover import ladder_wait_seconds
from scout_backend.config_defaults import DEFAULT_CONFIG


class _Overloaded(Exception):
    def __init__(self, retry_after):
        super().__init__("Overloaded")
        self.status_code = 529
        self.response = SimpleNamespace(headers={"Retry-After": str(retry_after)})
        self.body = None


def _agent_from_config(cfg):
    agent = SimpleNamespace(run_budget_seconds=1.0)
    _apply_agent_section(agent, cfg)
    noop = lambda *a, **k: None  # noqa: E731
    agent._emit_diagnostic_status = agent._buffer_diagnostic_status = agent._emit_diagnostic_wait = noop
    agent._client_log_context = lambda: ""
    return agent


@pytest.mark.parametrize("network", [DEFAULT_CONFIG["network"], {"max_retry_after_seconds": 250}],
                         ids=["shipped-default", "configured"])
def test_every_provider_retry_path_reads_the_same_retry_after_cap(network):
    agent = _agent_from_config({"agent": {"environment_probe": False}, "network": dict(network)})
    cap = max_retry_after_seconds(agent)
    assert cap == float(network["max_retry_after_seconds"])  # config reaches the agent

    huge = _Overloaded(86_400)  # a pathological cooldown both paths must clamp
    loop_wait = compute_error_backoff(
        agent, huge, retry_count=1, max_retries=3, is_rate_limited=False,
        is_zai_coding_overload=False, base_url="https://example.test/v1", model="test/model",
    )
    assert loop_wait == ladder_wait_seconds(1, huge, agent) == cap

    # Under the cap, both honour the provider's own number verbatim.
    under = _Overloaded(cap - 1)
    assert compute_error_backoff(
        agent, under, retry_count=1, max_retries=3, is_rate_limited=False,
        is_zai_coding_overload=False, base_url="https://example.test/v1", model="test/model",
    ) == ladder_wait_seconds(1, under, agent) == cap - 1
