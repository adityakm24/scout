"""A home that is not a real path is rejected, never turned into a directory under the cwd.

``Path(MagicMock())`` is the relative ``MagicMock/mock.<attr>/<id>``; tests that left a home mock
unconfigured grew ~300 such directories, each with a state.db, at the repo root.
"""

from unittest.mock import MagicMock

import pytest


def test_profile_scope_rejects_a_mock_home_without_touching_the_cwd(tmp_path, monkeypatch):
    from gateway.run import _profile_runtime_scope

    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)

    with pytest.raises(TypeError):
        with _profile_runtime_scope(MagicMock()):
            pass

    assert list(cwd.iterdir()) == []
