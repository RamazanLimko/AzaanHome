from pathlib import Path

import pytest

from azaan.prayer_csv import load_prayer_csv

SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"


@pytest.fixture(scope="session")
def sample_result():
    return load_prayer_csv(SAMPLE)


@pytest.fixture(scope="session")
def sample(sample_result):
    assert sample_result.ok, sample_result.errors
    return sample_result.table
