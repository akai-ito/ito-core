"""Every table in the schema: each domain's tables module, imported so they join the registry."""

from ito.http import tables as _http
from ito.settings import tables as _settings
from ito.store.tables import metadata

__all__ = ["metadata"]

# Imported for what importing them does: declaring their tables on the shared registry.
_ = (_http, _settings)
