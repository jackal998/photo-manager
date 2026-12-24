"""The collector must never stay off: memory would grow until the app dies."""
from __future__ import annotations

import gc

import pytest

from core.app_service.action_service import bulk_decide
from core.app_service.gc_pause import no_garbage_collection
from core.app_service.review_service import load_review


@pytest.mark.parametrize("call", [
    lambda missing: load_review(missing),
    lambda missing: bulk_decide(missing, "File Name", "x", "delete"),
])
def test_the_collector_is_on_again_after_a_failed_call(tmp_path, call):
    assert gc.isenabled()
    with pytest.raises(FileNotFoundError):
        call(str(tmp_path / "missing.sqlite"))
    assert gc.isenabled()


def test_a_pause_inside_a_pause_does_not_end_the_outer_one():
    with no_garbage_collection():
        with no_garbage_collection():
            pass
        assert not gc.isenabled()
    assert gc.isenabled()
