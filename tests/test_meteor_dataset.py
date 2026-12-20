import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.meteor_dataset import (
    DatasetError,
    load_meteor_showers,
    parse_meteor_dataset,
)

SHOWER = {
    "code": "TST",
    "iau_number": 1,
    "name": "Test",
    "activity_start": "12-28",
    "activity_end": "01-12",
    "reference_max": "01-03",
    "solar_longitude": "283.15",
    "radiant_ra_deg": 230,
    "radiant_dec_deg": 49,
    "velocity_km_s": 41,
    "zhr": 80,
}
SOURCE = {
    "title": "t", "publication": "p", "editor": "e", "table": "t",
    "doi": "d", "url": "u", "edition": "1", "note": "n",
}


def dataset(*showers, source=SOURCE):
    return json.dumps({"source": source, "showers": list(showers)})


def shower(**changes):
    return {**SHOWER, **changes}


def test_loads_real_dataset():
    showers = load_meteor_showers()
    assert isinstance(showers, tuple)
    assert len(showers) == 9


def test_loads_with_different_cwd(tmp_path):
    root = Path(__file__).resolve().parent.parent
    code = "from app.services.meteor_dataset import load_meteor_showers as l; print(len(l()))"
    env = {**os.environ, "PYTHONPATH": str(root)}
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert result.stdout.strip() == "9", result.stderr


def test_valid_synthetic_dataset():
    parsed = parse_meteor_dataset(dataset(shower(), shower(code="TSB", iau_number=2)))
    assert [s.code for s in parsed.showers] == ["TST", "TSB"]


def test_model_is_frozen():
    parsed = parse_meteor_dataset(dataset(shower()))
    with pytest.raises(Exception):
        parsed.showers[0].zhr = 5


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[]",
        json.dumps({"showers": []}),
        dataset(shower(), shower(iau_number=2)),
        dataset(shower(), shower(code="TST", iau_number=2)),
        dataset(shower(code="tst")),
        dataset(shower(code="TEST")),
        dataset(shower(radiant_ra_deg=360)),
        dataset(shower(radiant_ra_deg=-1)),
        dataset(shower(radiant_dec_deg=91)),
        dataset(shower(radiant_dec_deg=-91)),
        dataset(shower(solar_longitude="360")),
        dataset(shower(solar_longitude="12.345")),
        dataset(shower(solar_longitude="abc")),
        dataset(shower(solar_longitude=283.15)),
        dataset(shower(zhr=0)),
        dataset(shower(zhr=1.5)),
        dataset(shower(velocity_km_s=0)),
        dataset(shower(reference_max="02-29")),
        dataset(shower(activity_start="13-01")),
        dataset(shower(activity_end="1-5")),
        dataset(shower(reference_max="06-15")),
        dataset(shower(activity_start="04-14", activity_end="04-30", reference_max="05-01")),
        dataset(shower(extra="x")),
        dataset(source={**SOURCE, "extra": "x"}),
    ],
)
def test_invalid_data_raises_dataset_error(bad):
    with pytest.raises(DatasetError):
        parse_meteor_dataset(bad)


def test_dataset_error_chains_original():
    with pytest.raises(DatasetError) as info:
        parse_meteor_dataset("not json")
    assert info.value.__cause__ is not None


def test_reference_inside_same_year_activity():
    parsed = parse_meteor_dataset(
        dataset(shower(activity_start="04-14", activity_end="04-30", reference_max="04-22"))
    )
    assert parsed.showers[0].reference_max == "04-22"


def test_missing_file_raises_dataset_error(monkeypatch):
    from app.services import meteor_dataset

    monkeypatch.setattr(meteor_dataset, "DATASET_FILE", "missing.json")
    with pytest.raises(DatasetError):
        meteor_dataset.load_meteor_showers()
