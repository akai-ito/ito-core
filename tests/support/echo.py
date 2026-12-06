"""A fixture capability: it echoes, and asks before it shouts, to test the host end to end."""

from ito.capabilities.sdk import Approval, CallContext, CallResult, Capability, Operation, serve
from ito.core.models import Model


class Said(Model):
    text: str


async def echo(given: Said, context: CallContext) -> CallResult:
    del context
    return CallResult(text=f"echo: {given.text}")


async def shout(given: Said, context: CallContext) -> CallResult:
    agreed = await context.approve(
        Approval(question="Shout it?", preview=given.text.upper(), options=("Shout", "Don't"))
    )
    return CallResult(text=given.text.upper() if agreed else "Kept quiet.")


capability = Capability(
    "echo",
    "Echo",
    "Says things back.",
    [
        Operation("echo", "Say it back.", Said, echo),
        Operation("shout", "Shout it, if allowed.", Said, shout),
    ],
)

if __name__ == "__main__":
    serve(capability)
