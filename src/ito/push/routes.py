from fastapi import APIRouter, FastAPI, status

from ito.core.problems import NotFoundError
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.push import store
from ito.push.models import Device, DeviceRegistration, Push

router = APIRouter(prefix="/v1/devices", tags=["notifications"], dependencies=[Authorized])


@router.put("/{device}", responses=problems(400, 401, 422))
async def register_device(device: str, given: DeviceRegistration, db: StoreDep) -> Device:
    """Register this device's push token, or replace it; the device id is the app's own."""
    return await db.write(store.register, device, given)


@router.delete("/{device}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(401, 404))
async def forget_device(device: str, db: StoreDep) -> None:
    """Stop notifying this device."""
    if not await db.write(store.forget, device):
        raise NotFoundError("There's no such device.")


def describe_push(app: FastAPI) -> None:
    @app.webhooks.post("push")
    def push(body: Push) -> None:
        """Notify a device through Apple: `aps` shows the text; `ito` says what it's about."""
