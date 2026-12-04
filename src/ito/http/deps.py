"""What routes are handed: the store and the clock the app was built with."""

from typing import Annotated, cast

from fastapi import Depends, Request

from ito.core.clock import Clock
from ito.store.database import Store


def _store(request: Request) -> Store:
    return cast("Store", request.app.state.store)


def _clock(request: Request) -> Clock:
    return cast("Clock", request.app.state.clock)


StoreDep = Annotated[Store, Depends(_store)]
ClockDep = Annotated[Clock, Depends(_clock)]
