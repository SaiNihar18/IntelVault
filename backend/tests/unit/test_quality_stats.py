import random

import pytest

from app.services.quality_service import _level, ks_statistic, percentile, population_stability_index


def test_percentile_interpolates():
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([5], 95) == 5
    assert percentile([], 50) is None


def test_psi_is_near_zero_for_same_distribution_and_large_for_shift():
    rng = random.Random(7)
    base = [rng.gauss(0.75, 0.05) for _ in range(500)]
    same = [rng.gauss(0.75, 0.05) for _ in range(500)]
    shifted = [rng.gauss(0.60, 0.05) for _ in range(500)]
    assert population_stability_index(base, same) < 0.1
    assert population_stability_index(base, shifted) > 0.25


def test_ks_statistic():
    assert ks_statistic([1, 2, 3], [1, 2, 3]) == 0
    assert ks_statistic([1, 2, 3], [10, 11, 12]) == 1
    assert ks_statistic([], [1]) == 0


@pytest.mark.parametrize(
    ("value", "higher_is_worse", "expected"),
    [(0.05, True, "stable"), (0.15, True, "moderate"), (0.3, True, "significant"), (0.97, False, "stable"), (0.9, False, "moderate"), (0.5, False, "significant")],
)
def test_levels(value, higher_is_worse, expected):
    moderate, significant = (0.1, 0.25) if higher_is_worse else (0.95, 0.85)
    assert _level(value, moderate, significant, higher_is_worse) == expected
