from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, Table, text

from ito.store.tables import metadata

# Why: getting started runs once, and again on request; where it stands, which accounts it has
# read and whether Kumo asked its first question outlive a restart.
onboarding = Table(
    "onboarding",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("shown", String, nullable=False),
    Column("asked", Boolean, nullable=False, server_default=text("0")),
    Column("read_accounts", String, nullable=False, server_default=text("'[]'")),
    Column("replay", Boolean, nullable=False, server_default=text("0")),
    CheckConstraint("id = 1", name="one_row"),
)
