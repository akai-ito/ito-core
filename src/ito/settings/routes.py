"""GET and PUT /v1/settings."""

from fastapi import APIRouter

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.settings import store
from ito.settings.models import Settings, SettingsRead

router = APIRouter(prefix="/v1/settings", tags=["settings"], dependencies=[Authorized])


@router.get("", responses=problems(401))
async def get_settings(db: StoreDep) -> SettingsRead:
    """Your settings, and the cursor to follow their changes from."""
    return await db.read(store.read)


@router.put("", responses=problems(400, 401, 422))
async def put_settings(new: Settings, db: StoreDep) -> Settings:
    """Replace your settings. Everyone following the change feed hears the new ones."""
    return await db.write(store.save, new)
