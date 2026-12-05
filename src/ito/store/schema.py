from ito.access import tables as _access
from ito.background import tables as _background
from ito.capabilities import tables as _capabilities
from ito.contacts import tables as _contacts
from ito.conversation import tables as _conversation
from ito.desk import tables as _desk
from ito.dream import tables as _dream
from ito.engine import tables as _engine
from ito.files import tables as _files
from ito.health import tables as _health
from ito.http import tables as _http
from ito.life import tables as _life
from ito.made import tables as _made
from ito.mail import tables as _mail
from ito.memory import tables as _memory
from ito.motion import tables as _motion
from ito.onboarding import tables as _onboarding
from ito.people import tables as _people
from ito.places import tables as _places
from ito.push import tables as _push
from ito.settings import tables as _settings
from ito.shares import shares as _shares
from ito.store.tables import metadata
from ito.understanding import tables as _understanding
from ito.wakeups import tables as _wakeups

__all__ = ["metadata"]

# Why: importing each domain's tables module is what declares its tables on the registry.
_ = (
    _access,
    _background,
    _capabilities,
    _contacts,
    _conversation,
    _desk,
    _dream,
    _engine,
    _files,
    _health,
    _http,
    _life,
    _made,
    _mail,
    _memory,
    _motion,
    _onboarding,
    _people,
    _places,
    _push,
    _settings,
    _shares,
    _understanding,
    _wakeups,
)
