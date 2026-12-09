import pytest

from hecras_bmi.units import ACRE_FT, FT, Units


def test_us_customary_is_exact():
    u = Units.of("US Customary")
    assert u.length == FT == 0.3048
    assert u.flow == pytest.approx(0.028316846592, rel=0, abs=1e-15)
    assert u.volume == u.flow
    assert u.storage == ACRE_FT == pytest.approx(1233.48183754752, rel=0, abs=1e-9)


def test_si():
    u = Units.of("SI Units")
    assert (u.length, u.flow, u.volume, u.storage) == (1.0, 1.0, 1.0, 1000.0)


def test_unknown_system():
    with pytest.raises(ValueError):
        Units.of("cubits")
