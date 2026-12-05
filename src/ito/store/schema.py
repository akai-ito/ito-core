from ito.conversation import tables as _conversation
from ito.engine import tables as _engine
from ito.http import tables as _http
from ito.settings import tables as _settings
from ito.store.tables import metadata

__all__ = ["metadata"]

# Why: importing each domain's tables module is what declares its tables on the registry.
_ = (_conversation, _engine, _http, _settings)
