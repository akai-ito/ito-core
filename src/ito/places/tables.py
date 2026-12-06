from sqlalchemy import Boolean, CheckConstraint, Column, Float, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

points = Table(
    "points",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("accuracy", Float, nullable=False),
    Column("source", String, nullable=False),
    Index(None, "at"),
)

# Why: roughly where the phone is, kept to about 10 km, and the weather read there, so the
# Desk shows it without waiting on Open-Meteo.
ambient = Table(
    "ambient",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("latitude", Float, nullable=True),
    Column("longitude", Float, nullable=True),
    Column("name", String, nullable=True),
    Column("body", String, nullable=True),
    Column("read_at", UtcDateTime, nullable=True),
    CheckConstraint("id = 1", name="one_row"),
)

places = Table(
    "places",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=True),
    Column("named_by", String, nullable=True),
    Column("apple_name", String, nullable=True),
    Column("guess", String, nullable=True),
    Column("kind", String, nullable=False),
    Column("home", Boolean, nullable=False),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("radius", Integer, nullable=False),
    Column("locality", String, nullable=True),
    Column("country", String, nullable=True),
    Column("country_code", String, nullable=True),
    Column("hidden", Boolean, nullable=False),
)

visits = Table(
    "visits",
    metadata,
    Column("id", String, primary_key=True),
    Column("place", String, nullable=True),
    Column("candidates", String, nullable=False),
    Column("arrived_at", UtcDateTime, nullable=False),
    Column("departed_at", UtcDateTime, nullable=True),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("accuracy", Float, nullable=False),
    Index(None, "arrived_at"),
    Index(None, "place"),
)

batches = Table(
    "location_batches",
    metadata,
    Column("id", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
)
