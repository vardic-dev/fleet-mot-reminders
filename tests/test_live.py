"""Live test against the public Vardic sandbox (sandbox calls are never counted)."""
import os

import pytest

import fleet_reminders as fr

SANDBOX_KEY = os.environ.get("VARDIC_TEST_KEY", "vd_test_PublicDocsSandbox0000000000000001")
FLEET = os.path.join(os.path.dirname(__file__), "..", "fleet.csv")


@pytest.fixture(scope="module")
def vehicles():
    try:
        return [fr.fetch_vehicle(r, l, SANDBOX_KEY) for r, l in fr.read_fleet(FLEET)]
    except Exception as e:  # pragma: no cover
        pytest.skip(f"sandbox unreachable: {e}")


def test_sample_fleet_resolves(vehicles):
    assert [v.reg for v in vehicles] == ["AB12CDE", "TL12OLD"]
    assert all(not v.error and v.mot_expiry and v.tax_due for v in vehicles)


def test_digest_from_live_data(vehicles):
    d = fr.build_digest(vehicles, 3650)
    assert {i.vehicle.reg for i in d.items} == {"AB12CDE", "TL12OLD"}


def test_unknown_registration():
    assert fr.fetch_vehicle("ZZ99ZZZ", "", SANDBOX_KEY).error == "not found"
