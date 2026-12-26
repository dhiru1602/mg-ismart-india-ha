"""Car On, Distance Today, the battery level when the car sends 0, and the sunroof refresh."""
from __future__ import annotations

import asyncio
import types
from datetime import timedelta

import pytest
from awesomeversion import AwesomeVersion
from mg_ismart_india_client import MgIndiaCommandIndeterminate, Snapshot, Status, Vehicle
from mg_ismart_india_client.newserver import old_charge

from custom_components.mg_ismart_india import binary_sensor, coordinator as co, cover, sensor

# A real reading of a parked Tomahawk with the 0% fault.
CHARGE = {
    "powerLevelPrc": 0, "realtimePower": 591, "chargingState": 0, "chargingGunState": 0,
    "chargingVoltage": 1704, "chargingCurrent": 20000, "chargingType": 81,
    "fuelRangeElec": 4210, "mileage": 2504, "mileageOfDay": 598, "chargingTimeLevelPrc": 8191,
}


def _status(ext=86, fuel=85, **kwargs):
    charge = old_charge({"statusTime": 1, "chargingStatus": {**CHARGE, **kwargs.pop("charge", {})}})
    raw = {"basicVehicleStatus": {"extendedData1": ext}}
    return Status(fuel_level=fuel, raw=raw, charge=charge, **kwargs)


@pytest.mark.parametrize(
    "ext, fuel, sent, expected",
    [
        (86, 85, 0, 86.0),  # the fault
        (86, 85, 855, 85.5),  # a real level stays
        (20, 85, 0, 0.0),  # they disagree, so not a battery level
        (0, 0, 0, 0.0),  # really empty
        (None, 85, 0, 0.0),
        (86, None, 0, 0.0),
    ],
)
def test_battery_level_when_the_car_sends_0(ext, fuel, sent, expected):
    status = co._real_soc(_status(ext, fuel, charge={"powerLevelPrc": sent}))
    assert status.charge.soc == expected


def test_no_charging_reply_is_left_alone():
    status = Status(fuel_level=85, raw={"basicVehicleStatus": {"extendedData1": 86}})
    assert co._real_soc(status) is status


@pytest.mark.parametrize(
    "power, engine, expected",
    [(0, 0, False), (2, 0, True), (0, 1, True), (None, None, None), (None, 0, False)],
)
def test_car_on(power, engine, expected):
    status = Status(power_mode_raw=power, engine_status_raw=engine)
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, status))
    entity = binary_sensor.MgCarOn(c)
    assert entity.is_on is expected
    assert entity.extra_state_attributes == {"power_mode": power, "engine_status": engine}


@pytest.mark.parametrize("power, minutes", [(2, 2), (0, 30)])
def test_a_car_that_is_on_keeps_the_fast_polling_without_speed(power, minutes):
    c = object.__new__(co.MgIndiaCoordinator)
    c.vin, c.pin_hash, c.server, c.parked_min, c.active_min = "V", None, "auto", 30, 2
    c.account_is_current, c.server_setting = lambda: True, lambda: "auto"
    snap = Snapshot(Vehicle("V", "x"), None, Status(power_mode_raw=power, engine_status_raw=0))

    class Client:
        def for_vehicle(self, *args, **kwargs):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def fetch(client):
        return snap

    c.client, c._fetch = Client(), fetch
    intervals = []
    cls = type("C", (co.MgIndiaCoordinator,), {"update_interval": property(
        lambda self: intervals[-1], lambda self, value: intervals.append(value))})
    c.__class__ = cls
    assert asyncio.run(c._async_update_data()) is snap
    assert intervals == [timedelta(minutes=minutes)]


def test_distance_today():
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, _status()))
    assert sensor.MgDistanceTodaySensor(c).native_value == 59.8
    c.data = Snapshot(Vehicle("V", "x"), None, Status())
    assert sensor.MgDistanceTodaySensor(c).native_value is None


@pytest.mark.parametrize("method", ["async_open_cover", "async_close_cover"])
def test_sunroof_refreshes_after_an_unclear_answer(method):
    seen = {}

    async def run(name, operation, refresh_if_indeterminate=False):
        seen.update(name=name, refresh=refresh_if_indeterminate)
        raise MgIndiaCommandIndeterminate("unclear")

    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, Status()), async_run_command=run)
    with pytest.raises(MgIndiaCommandIndeterminate):
        asyncio.run(getattr(cover.MgSunroof(c, None), method)())
    assert "sunroof" in seen["name"] and seen["refresh"] is True


def test_the_version_is_one_home_assistant_accepts():
    import json
    import pathlib

    manifest = pathlib.Path(co.__file__).with_name("manifest.json")
    version = AwesomeVersion(json.loads(manifest.read_text(encoding="utf-8"))["version"])
    assert version.valid and version > AwesomeVersion("1.1.2b2")
