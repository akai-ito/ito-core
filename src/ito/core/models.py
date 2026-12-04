"""The base every model shares."""

from pydantic import BaseModel, ConfigDict


class Model(BaseModel):
    """Data in Ito: frozen, and validated strictly, so "12" never quietly becomes 12.

    Fields a model doesn't know are ignored, as the protocol asks of both sides, so an app newer
    than the server can still talk to it. A field named with a Python keyword (`from`) is `from_`
    in Python and `from` on the wire.
    """

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )
