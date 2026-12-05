from fastapi import APIRouter, Request

from ito.core.models import Model
from ito.engine.engine import Engine
from ito.engine.events import ModelOption
from ito.http.auth import Authorized
from ito.http.problems import problems

router = APIRouter(prefix="/v1", tags=["engine"], dependencies=[Authorized])


class ModelsRead(Model):
    models: tuple[ModelOption, ...]


@router.get("/models", responses=problems(401))
async def list_models(request: Request) -> ModelsRead:
    """List the models Kumo can run on, with the efforts each supports."""
    engine: Engine = request.app.state.engine
    return ModelsRead(models=tuple(await engine.models()))
