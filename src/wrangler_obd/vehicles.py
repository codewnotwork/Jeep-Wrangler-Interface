"""Vehicle profiles: what differs between the cars this tool is used on.

Everything that only reads standard OBD-II data works the same on any car.
What changes from car to car is collected here: the name written into the
reports, where the app keeps its files, the address of the transmission
computer, and which manufacturer readings to try (see ``extras.py``).

One profile is active at a time. The Jeep is the default, so anything that
does not choose a profile (the in-Jeep Pi, older settings, the tests)
behaves exactly as before. Choose another with ``--vehicle trax`` on the
command line, ``"vehicle": "trax"`` in the Pi logger's config, or the
``Trax Diagnostics.pyw`` launcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Vehicle:
    key: str
    name: str            #: short name for buttons and messages, e.g. "Jeep"
    description: str     #: written into every report
    app_title: str
    data_folder: str     #: under Documents, e.g. "jeep-data"
    drive_label: str     #: Pi drive folders end with this, e.g. "jeep drive"
    pi_host: str         #: the name its Pi is given in Raspberry Pi Imager, e.g. "wrangler-pi"
    engine: int          #: engine computer request address
    transmission: int    #: transmission computer request address
    tire_in: float       #: stock tire diameter, the app's default for both tire boxes
    verified: bool       #: False while the details above are still assumptions
    #: The adapter's number for the car's CAN setting (``elm327.PROTOCOLS``), used without a search.
    #: 6 is 11-bit addresses at 500 kbaud: what the Jeep has, and GM's cars of the Trax's years.
    can_protocol: str = "6"
    #: Whether the full survey may run. It sends test messages to every address, which is only safe where
    #: the port is shut off from the network the car's computers talk on. On the Trax it is not: on 12/30 its
    #: check engine light came on, and its code memory was erased, while the survey went through them.
    survey: bool = False


VEHICLES: dict[str, Vehicle] = {
    "jeep": Vehicle(
        # From the VIN (NHTSA decode, 2026-12-14): Sahara, 2-door, 4x4, 3.8L V6, built in Toledo.
        # Tires: Milestar Patagonia A/T Pro 255/70R18, 32.1 in (647 revolutions per mile), the factory size.
        key="jeep", name="Jeep", description="2010 Jeep Wrangler JK Sahara 2-door, 3.8L V6",
        app_title="Wrangler Diagnostics", data_folder="jeep-data", drive_label="jeep drive", pi_host="wrangler-pi",
        engine=0x7E0, transmission=0x7E1, tire_in=32.1, verified=True, survey=True,
    ),
    # Not yet checked on the car: engine, transmission and addresses are the usual ones for
    # this model (see TRAX in extras.py). Confirm with the VIN and a first connection.
    "trax": Vehicle(
        key="trax", name="Trax", description="2019 Chevrolet Trax AWD, 1.4L turbo I4 (LUV), 6-speed automatic (6T40 family)",
        app_title="Trax Diagnostics", data_folder="trax-data", drive_label="trax drive", pi_host="trax-pi",
        engine=0x7E0, transmission=0x7E2, tire_in=27.3, verified=False,
    ),
}

DEFAULT = "jeep"
_current = VEHICLES[DEFAULT]


def data_dir(key: str | None = None) -> Path:
    """Documents/jeep-data, Documents/trax-data: where each car's files live (``key`` None = the active car)."""
    v = VEHICLES[key] if key else _current
    return Path.home() / "Documents" / v.data_folder


def current() -> Vehicle:
    return _current


def use(key: str | None) -> Vehicle:
    """Make ``key`` the active profile (``None`` or "" means the default). Returns it."""
    global _current
    key = (key or DEFAULT).strip().lower()
    if key not in VEHICLES:
        raise ValueError(f"unknown vehicle {key!r}; choose one of: {', '.join(VEHICLES)}")
    _current = VEHICLES[key]
    return _current
