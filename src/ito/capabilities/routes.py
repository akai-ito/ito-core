from typing import cast

from fastapi import APIRouter, Request

from ito.capabilities.capabilities import Capabilities
from ito.capabilities.models import CapabilitiesRead, Capability, Setup, SignIn
from ito.http.auth import Authorized
from ito.http.problems import problems

router = APIRouter(prefix="/v1/capabilities", tags=["capabilities"], dependencies=[Authorized])


def _capabilities(request: Request) -> Capabilities:
    return cast("Capabilities", request.app.state.capabilities)


@router.get("", responses=problems(401))
async def list_capabilities(request: Request) -> CapabilitiesRead:
    """List what Ito can be connected to, and how each stands."""
    return await _capabilities(request).read()


@router.put("/{capability}", responses=problems(400, 401, 404, 422, 502))
async def set_up_capability(capability: str, setup: Setup, request: Request) -> Capability:
    """Connect a capability with what its setup asks for; it's checked before it's kept."""
    return await _capabilities(request).set_up(capability, setup.values)


@router.post("/{capability}/connect", responses=problems(400, 401, 404, 422, 502))
async def connect_capability(capability: str, setup: Setup, request: Request) -> SignIn:
    """Start a capability's sign-in: show the code and address; it turns on once approved."""
    return await _capabilities(request).sign_in(capability, setup.values)


@router.delete("/{capability}", responses=problems(401, 404))
async def turn_off_capability(capability: str, request: Request) -> Capability:
    """Disconnect a capability and forget what its setup kept."""
    return await _capabilities(request).turn_off(capability)
