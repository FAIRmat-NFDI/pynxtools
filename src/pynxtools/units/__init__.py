# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""A unit registry for NeXus units"""

import os
import re
from typing import Any, Optional

from pint import UnitRegistry
from pint.errors import DefinitionSyntaxError, DimensionalityError, UndefinedUnitError

try:
    from nomad.units import ureg
except ImportError as exc:
    ureg = UnitRegistry(os.path.join(os.path.dirname(__file__), "default_en.txt"))


#: The longest unit text, in characters. Real units are much shorter.
MAX_UNIT_LENGTH = 100

#: The largest exponent in a unit text, e.g. 3 in "m**3".
MAX_UNIT_EXPONENT = 25

#: The most brackets inside each other in a unit text, e.g. 1 in "kg/(m*s)".
MAX_UNIT_BRACKETS = 5

#: The characters a unit text can have: letters (also e.g. "µ" or "Å"),
#: digits, spaces, "_", "*", "/", "^", brackets, ".", "+", "-", "%", "°", "'".
UNIT_CHARACTERS = re.compile(r"[\w\s*/^().+\-%°']+")


def check_unit(unit: str) -> None:
    """
    Check that a unit text is safe to give to pint.

    A unit text can come from a data file. pint calculates the exponents in
    a unit itself, so "m**(9**9**9)" would freeze the conversion, and too
    many brackets make pint fail. So a unit text must be short, use only
    the usual characters, and each exponent must be a plain number from
    -MAX_UNIT_EXPONENT to MAX_UNIT_EXPONENT, e.g. "m**3" or "s^-1".

    Raises ValueError if the unit text is not allowed.
    """
    if len(unit) > MAX_UNIT_LENGTH:
        raise ValueError(
            f"A unit can have at most {MAX_UNIT_LENGTH} characters: {unit[:20]!r}..."
        )
    if not UNIT_CHARACTERS.fullmatch(unit):
        raise ValueError(f"The unit {unit!r} has characters that are not allowed.")
    for exponent in re.finditer(r"\*\*|\^", unit):
        # The exponent must be a plain number, and no exponent may follow it,
        # e.g. "m**2" is allowed, but not "m**(2)" or "m**2**2".
        number = re.match(
            r"\s*([-+]?\d+(?:\.\d+)?)(?!\s*(?:\*\*|\^|\d|\.))",
            unit[exponent.end() :],
        )
        if number is None or abs(float(number.group(1))) > MAX_UNIT_EXPONENT:
            raise ValueError(
                f"Each exponent in a unit must be one plain number from "
                f'{-MAX_UNIT_EXPONENT} to {MAX_UNIT_EXPONENT}, e.g. "m**3": {unit!r}.'
            )
    depth = 0
    for character in unit:
        depth += {"(": 1, ")": -1}.get(character, 0)
        if depth > MAX_UNIT_BRACKETS:
            raise ValueError(
                f"A unit can have at most {MAX_UNIT_BRACKETS} brackets inside "
                f"each other: {unit!r}."
            )


def to_ureg_quantity(value: Any) -> Any:
    """
    Make a value with a unit (a pint quantity) into a quantity of ``ureg``.

    pint can only calculate with quantities from the same unit registry, and
    a file parser may make its quantities with another one. So the quantity
    is made again in ``ureg``, from its number and the name of its unit.
    ``ureg`` is the unit registry of NOMAD, so NOMAD understands every unit
    of the result.

    The number and the unit stay the same, only the registry changes.
    Example: a file parser makes 2 micrometer with its own registry. pint
    cannot add this to ``ureg.Quantity(1, "m")`` and raises an error. After
    this function, it is 2 micrometer in ``ureg``, and adding it works.

    Raises UndefinedUnitError if ``ureg`` does not know the unit.
    """
    if isinstance(value, ureg.Quantity):
        return value
    # Build the unit from the full names of its parts and their powers, e.g.
    # "meter" and 2. The short text of a unit depends on how the other
    # registry prints units, e.g. "m**2" or with a raised 2, so it is not used.
    unit = ureg.dimensionless
    for name, power in value.unit_items():
        unit *= ureg.Unit(name) ** power
    return ureg.Quantity(value.magnitude, unit)


class NXUnitSet:
    """
    Maps from `NX_` unit_categories (or unit examples) to dimensionality.

    - None  -> disables dimensionality check
    - '1'   -> dimensionless quantities
    - 'transformation' -> specially handled elsewhere
    """

    mapping: dict[str, str | None] = {
        "NX_ANGLE": "[angle]",
        "NX_ANY": None,
        "NX_AREA": "[area]",
        "NX_CHARGE": "[charge]",
        "NX_COUNT": "1",
        "NX_CROSS_SECTION": "[area]",
        "NX_CURRENT": "[current]",
        "NX_DIMENSIONLESS": "1",
        "NX_EMITTANCE": "[length] * [angle]",
        "NX_ENERGY": "[energy]",
        "NX_FLUX": "1 / [time] / [area]",
        "NX_FREQUENCY": "[frequency]",
        "NX_LENGTH": "[length]",
        "NX_MASS": "[mass]",
        "NX_MASS_DENSITY": "[mass] / [volume]",
        "NX_MOLECULAR_WEIGHT": "[mass] / [substance]",
        "NX_PERIOD": "[time]",
        "NX_PER_AREA": "1 / [area]",
        "NX_PER_LENGTH": "1 / [length]",
        "NX_POWER": "[power]",
        "NX_PRESSURE": "[pressure]",
        "NX_PULSES": "1",
        "NX_SCATTERING_LENGTH_DENSITY": "1 / [area]",
        "NX_SOLID_ANGLE": "[angle] * [angle]",
        "NX_TEMPERATURE": "[temperature]",
        "NX_TIME": "[time]",
        "NX_TIME_OF_FLIGHT": "[time]",
        "NX_TRANSFORMATION": "transformation",
        "NX_UNITLESS": "1",
        "NX_VOLTAGE": "[energy] / [current] / [time]",
        "NX_VOLUME": "[volume]",
        "NX_WAVELENGTH": "[length]",
        "NX_WAVENUMBER": "1 / [length]",
    }

    # Default storage unit per `NX_` unit category, used as `Quantity.unit` for
    # generated metainfo. Dimensionless categories map to "dimensionless" so that
    # `unit` and `dimensionality` stay consistent (and a subclass overriding only
    # `dimensionality` does not inherit an incompatible `unit` from its base
    # quantity). `None` means the category has no meaningful dimensionality check
    # at all (e.g. 'NX_ANY', 'NX_TRANSFORMATION').
    default_unit: dict[str, str | None] = {
        "NX_ANGLE": "radian",
        "NX_ANY": None,
        "NX_AREA": "m ** 2",
        "NX_CHARGE": "coulomb",
        "NX_COUNT": "dimensionless",
        "NX_CROSS_SECTION": "barn",
        "NX_CURRENT": "ampere",
        "NX_DIMENSIONLESS": "dimensionless",
        "NX_EMITTANCE": "nm * rad",
        "NX_ENERGY": "eV",
        "NX_FLUX": "1 / second / cm ** 2",
        "NX_FREQUENCY": "hertz",
        "NX_LENGTH": "m",
        "NX_MASS": "gram",
        "NX_MASS_DENSITY": "gram / m ** 3",
        "NX_MOLECULAR_WEIGHT": "gram / mol",
        "NX_PERIOD": "second",
        "NX_PER_AREA": "1 / m ** 2",
        "NX_PER_LENGTH": "1 / m",
        "NX_POWER": "watt",
        "NX_PRESSURE": "mbar",
        "NX_PULSES": "dimensionless",
        "NX_SCATTERING_LENGTH_DENSITY": "1 / m ** 2",
        "NX_SOLID_ANGLE": "steradian",
        "NX_TEMPERATURE": "kelvin",
        "NX_TIME": "second",
        "NX_TIME_OF_FLIGHT": "second",
        "NX_TRANSFORMATION": None,
        "NX_UNITLESS": "dimensionless",
        "NX_VOLTAGE": "volt",
        "NX_VOLUME": "m ** 3",
        "NX_WAVELENGTH": "angstrom",
        "NX_WAVENUMBER": "1 / angstrom",
    }

    _dimensionalities: dict[str, Any | None] = {}
    _default_units: dict[str, str | None] = {}

    @classmethod
    def get_default_unit(cls, nx_unit: str) -> str | None:
        """
        Get the default storage unit for a given NeXus unit category or example.

        Mirrors :meth:`get_dimensionality`: if `nx_unit` is a recognized `NX_`
        unit category, its default unit from `default_unit` is used ('dimensionless'
        for dimensionless categories, `None` for categories without a meaningful
        dimensionality check, e.g. 'NX_ANY', 'NX_TRANSFORMATION'). Otherwise
        `nx_unit` is treated as a concrete example unit given directly in the
        NXDL (e.g. 'eV', 'mm') and is used as-is if it is a valid pint unit.

        Args:
            nx_unit (str): The NeXus unit category or a specific unit string.

        Returns:
            Optional[str]: A pint-parsable unit string, or None if undefined.
        """
        if nx_unit in cls._default_units:
            return cls._default_units[nx_unit]

        if nx_unit in cls.mapping:
            result = cls.default_unit.get(nx_unit)
        else:
            try:
                ureg(nx_unit)
                result = nx_unit
            except (UndefinedUnitError, DefinitionSyntaxError):
                result = None

        cls._default_units[nx_unit] = result
        return result

    @classmethod
    def get_dimensionality(cls, nx_unit: str) -> Any | None:
        """
        Get the dimensionality object for a given NeXus unit category or example.

        Args:
            nx_unit (str): The NeXus unit category or a specific unit string.

        Returns:
            Optional[Any]: The dimensionality object, '1' for dimensionless,
                or None if undefined.
        """
        if nx_unit in cls._dimensionalities:
            return cls._dimensionalities[nx_unit]

        definition = cls.mapping.get(nx_unit)
        if definition == "1":
            cls._dimensionalities[nx_unit] = ureg("").dimensionality
        elif definition is None:
            try:
                quantity = 1 * ureg(nx_unit)
                if quantity.dimensionality == ureg("").dimensionality:
                    cls._dimensionalities[nx_unit] = ureg("").dimensionality
                else:
                    cls._dimensionalities[nx_unit] = quantity.dimensionality
            except (UndefinedUnitError, DefinitionSyntaxError):
                cls._dimensionalities[nx_unit] = None
        elif definition == "transformation":
            cls._dimensionalities[nx_unit] = None

        else:
            try:
                cls._dimensionalities[nx_unit] = ureg.get_dimensionality(definition)
            except (UndefinedUnitError, DefinitionSyntaxError) as e:
                cls._dimensionalities[nx_unit] = None

        return cls._dimensionalities[nx_unit]

    @classmethod
    def matches(cls, unit_category: str, unit: str) -> bool:
        """
        Check whether the actual unit matches the expected unit category or example.

        This is determined by comparing dimensionalities. Special handling is
        included for NX_ANY (accepts any valid unit or empty string) and for
        dimensionless cases.

        Args:
            unit_category (str): The expected NeXus unit category.
            unit (str): The actual unit string to validate.

        Returns:
            bool: True if the actual unit matches the expected dimensionality;
                False otherwise.
        """

        def is_valid_unit(unit: str):
            """Check if unit is generally valid."""
            if not unit:
                return False
            try:
                ureg(unit)
                return True
            except (
                UndefinedUnitError,
                DefinitionSyntaxError,
                AttributeError,
                DimensionalityError,
            ):
                return False

        if unit_category in ("NX_ANY"):
            # Note: we allow empty string units here
            return is_valid_unit(unit) or unit == ""

        expected_dim = cls.get_dimensionality(unit_category)

        if expected_dim is None and not unit:
            return True

        if str(expected_dim) == "dimensionless":
            return True if not unit else False

        # At this point, we expect a valid unit.
        if not is_valid_unit(unit):
            return False

        # Workaround for pixels as units in transformations
        if ureg.Unit(unit) == ureg.Unit("pixel") and str(expected_dim) == "[length]":
            return True

        actual_dim = ureg.Quantity(1, unit).to_base_units().dimensionality

        return actual_dim == expected_dim
