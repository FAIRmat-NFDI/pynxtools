# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

import pytest

from pynxtools.units import NXUnitSet, check_unit, ureg


@pytest.mark.parametrize(
    "unit_category,unit,expected",
    [
        ("NX_LENGTH", "meter", True),
        ("NX_LENGTH", "m", True),
        ("NX_LENGTH", "second", False),
        ("NX_TEMPERATURE", "kelvin", True),
        ("NX_TEMPERATURE", "celsius", True),  # offset unit
        ("NX_TEMPERATURE", "degC", True),  # alias
        ("NX_TEMPERATURE", "second", False),
        ("NX_ANY", "meter", True),
        ("NX_ANY", "", True),  # empty allowed
        ("NX_ANY", "foobar", False),  # unknown unit not allowed for NX_ANY
        ("NX_LENGTH", "foobar", False),  # unknown unit not allowed
        ("NX_LENGTH", "pixel", True),  # pixel is accepted as length
        ("NX_DIMENSIONLESS", "", True),
        ("NX_DIMENSIONLESS", "meter", False),
        ("NX_UNITLESS", "", True),
        ("NX_UNITLESS", "meter", False),
    ],
)
def test_matches(unit_category, unit, expected):
    assert NXUnitSet.matches(unit_category, unit) == expected


@pytest.mark.parametrize(
    "unit_category,expected",
    [
        ("NX_ANGLE", "radian"),
        ("NX_AREA", "m ** 2"),
        ("NX_CHARGE", "coulomb"),
        ("NX_COUNT", "dimensionless"),
        ("NX_CROSS_SECTION", "barn"),
        ("NX_CURRENT", "ampere"),
        ("NX_DIMENSIONLESS", "dimensionless"),
        ("NX_EMITTANCE", "nm * rad"),
        ("NX_ENERGY", "eV"),
        ("NX_FLUX", "1 / second / cm ** 2"),
        ("NX_FREQUENCY", "hertz"),
        ("NX_LENGTH", "m"),
        ("NX_MASS", "gram"),
        ("NX_MASS_DENSITY", "gram / m ** 3"),
        ("NX_MOLECULAR_WEIGHT", "gram / mol"),
        ("NX_PERIOD", "second"),
        ("NX_PER_AREA", "1 / m ** 2"),
        ("NX_PER_LENGTH", "1 / m"),
        ("NX_POWER", "watt"),
        ("NX_PRESSURE", "mbar"),
        ("NX_PULSES", "dimensionless"),
        ("NX_SCATTERING_LENGTH_DENSITY", "1 / m ** 2"),
        ("NX_SOLID_ANGLE", "steradian"),
        ("NX_TEMPERATURE", "kelvin"),
        ("NX_TIME", "second"),
        ("NX_TIME_OF_FLIGHT", "second"),
        ("NX_UNITLESS", "dimensionless"),
        ("NX_VOLTAGE", "volt"),
        ("NX_VOLUME", "m ** 3"),
        ("NX_WAVELENGTH", "angstrom"),
        ("NX_WAVENUMBER", "1 / angstrom"),
    ],
)
def test_get_default_unit(unit_category, expected):
    assert ureg(NXUnitSet.get_default_unit(unit_category)) == ureg(expected)


@pytest.mark.parametrize("unit_category", ["NX_ANY", "NX_TRANSFORMATION"])
def test_get_default_unit_none_for_unconstrained_categories(unit_category):
    assert NXUnitSet.get_default_unit(unit_category) is None


@pytest.mark.parametrize(
    "unit",
    [
        pytest.param("kV", id="short-unit"),
        pytest.param("m**3", id="exponent"),
        pytest.param("s^-1", id="negative-exponent"),
        pytest.param("m**25", id="largest-exponent"),
        pytest.param("kg/(m*s)", id="brackets"),
        pytest.param("µm", id="letter-that-is-not-ascii"),
        pytest.param("°C", id="degree-sign"),
        pytest.param("%", id="percent"),
    ],
)
def test_check_unit_allows_usual_units(unit):
    check_unit(unit)


@pytest.mark.parametrize(
    "unit, message",
    [
        pytest.param("m**(9**9**9)", "Each exponent", id="exponent-in-brackets"),
        pytest.param("m**2**2", "Each exponent", id="exponent-of-an-exponent"),
        pytest.param("m**26", "Each exponent", id="exponent-too-large"),
        pytest.param("m^-26", "Each exponent", id="negative-exponent-too-large"),
        pytest.param("((((((m))))))", "brackets inside each other", id="deep-brackets"),
        pytest.param("m" * 101, "at most 100 characters", id="too-long"),
        pytest.param("m; import os", "not allowed", id="other-characters"),
    ],
)
def test_check_unit_refuses_unsafe_units(unit, message):
    """A unit text from a file must not freeze pint or make it fail."""
    with pytest.raises(ValueError, match=message):
        check_unit(unit)
