"""The base every protocol model shares."""

from pydantic import BaseModel, ConfigDict


class ProtocolModel(BaseModel):
    """A value as it crosses the wire: frozen, and validated strictly (no silent '7' to 7).

    Fields the server doesn't know are ignored, as the protocol asks of both sides, so an app newer
    than the server can still talk to it.
    """

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )
