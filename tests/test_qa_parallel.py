"""The parallel scenario runner must run every scenario once and report a failure."""
from __future__ import annotations

from collections import Counter

import pytest

from qa.scenario_ids import ALL_SCENARIOS
from qa.web import _parallel


@pytest.mark.parametrize("workers", [1, 2, 3, 4, 7, 500])
def test_every_scenario_runs_exactly_once(workers):
    shares = _parallel.split(list(ALL_SCENARIOS), workers)

    assert Counter(n for share in shares for n in share) == Counter(ALL_SCENARIOS)
    assert len(shares) <= workers
    assert all(shares)


@pytest.mark.parametrize("workers", [1, 2, 3, 4, 7])
def test_scenarios_that_share_files_or_settings_stay_on_one_server_in_order(workers):
    shares = _parallel.split(list(ALL_SCENARIOS), workers)

    for group in _parallel.KEEP_TOGETHER:
        assert set(group) <= set(ALL_SCENARIOS)
        share = next(s for s in shares if group[0] in s)
        places = [share.index(name) for name in group]
        assert places == sorted(places)


@pytest.mark.parametrize(("codes", "expected"), [((0, 0, 0), 0), ((0, 1, 0), 1), ((0, 0, -9), 1)])
def test_one_failed_worker_fails_the_run(monkeypatch, codes, expected):
    monkeypatch.setattr(_parallel, "_run_share", lambda number, names, root: codes[number - 1])

    assert _parallel.main(["--workers", "3"]) == expected


def test_a_misspelled_scenario_is_refused(capsys):
    with pytest.raises(SystemExit):
        _parallel.main(["s01_happy_pth"])
    assert "s01_happy_pth" in capsys.readouterr().err
