from sqlalchemy import Boolean, Column, ForeignKey, Index, Integer, String, Table, text

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

threads = Table(
    "threads",
    metadata,
    Column("id", String, primary_key=True),
    Column("title", String, nullable=False),
    Column("state", String, nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    # Why: messages and steps share one order per thread; the writer thread hands positions out.
    Column("next_position", Integer, nullable=False),
    # Why: messages Kumo sent from background work after this position aren't yet known to the
    # thread's engine conversation; the next turn tells it.
    Column("heard", Integer, nullable=False, server_default=text("0")),
    # Why: a thread you start by replying to a message in the main chat hangs from that message.
    Column("anchor", String, nullable=True),
    Column("result", String, nullable=True),
    Column("news_message", String, nullable=True),
    Column("news_text", String, nullable=True),
    Column("news_at", UtcDateTime, nullable=True),
    # Why: a thread you start carries your first words until Kumo names it after answering.
    Column("named", Boolean, nullable=False, server_default=text("1")),
    Column("by", String, nullable=False, server_default=text("'you'")),
    # Why: where the thread's line sits in the main chat, as a main-chat position.
    Column("position", Integer, nullable=False, server_default=text("0")),
    # Why: kept in step with its messages as they come, so a list never counts them.
    Column("replies", Integer, nullable=False, server_default=text("0")),
    Column("last_at", UtcDateTime, nullable=True),
    Column("done_at", UtcDateTime, nullable=True),
    Column("done_by", String, nullable=True),
    Column("picture", String, nullable=True),
    Column("page", Boolean, nullable=False, server_default=text("0")),
    Index(None, "anchor"),
    Index(None, "state", "started_at"),
)

messages = Table(
    "messages",
    metadata,
    Column("id", String, primary_key=True),
    Column("thread", String, ForeignKey("threads.id"), nullable=False),
    Column("turn", String, nullable=True),
    Column("role", String, nullable=False),
    Column("kind", String, nullable=True),
    Column("text", String, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("position", Integer, nullable=False),
    Column("outcome", String, nullable=True),
    Column("quotes_message", String, nullable=True),
    Column("quotes_text", String, nullable=True),
    Column("done", String, nullable=True),
    Column("share", String, nullable=True),
    # Why: a message moved in from elsewhere is told to Kumo with its next turn in the thread.
    Column("moved_from", String, nullable=True),
    Index(None, "thread", "position"),
    Index(None, "at"),
)

turns = Table(
    "turns",
    metadata,
    Column("id", String, primary_key=True),
    Column("thread", String, ForeignKey("threads.id"), nullable=False),
    Column("started_by", String, nullable=False),
    Column("inputs", String, nullable=False),
    Column("state", String, nullable=False),
    Column("status", String, nullable=True),
    Column("outcome", String, nullable=True),
    Column("error", String, nullable=True),
    Column("started_at", UtcDateTime, nullable=False),
    Column("ended_at", UtcDateTime, nullable=True),
    Index(None, "thread", "state"),
)

steps = Table(
    "steps",
    metadata,
    Column("id", String, primary_key=True),
    Column("thread", String, ForeignKey("threads.id"), nullable=False),
    Column("turn", String, ForeignKey("turns.id"), nullable=False),
    Column("kind", String, nullable=False),
    Column("title", String, nullable=False),
    Column("detail", String, nullable=True),
    Column("facts", String, nullable=False),
    Column("state", String, nullable=False),
    Column("position", Integer, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Index(None, "thread", "position"),
)

asks = Table(
    "asks",
    metadata,
    Column("id", String, primary_key=True),
    Column("thread", String, ForeignKey("threads.id"), nullable=False),
    Column("turn", String, ForeignKey("turns.id"), nullable=False),
    Column("question", String, nullable=False),
    Column("options", String, nullable=False),
    Column("preview", String, nullable=True),
    Column("attachments", String, nullable=False, server_default=text("'[]'")),
    Column("allows_text", Boolean, nullable=False, server_default=text("1")),
    Column("state", String, nullable=False),
    Column("answer", String, nullable=True),
    Column("at", UtcDateTime, nullable=False),
    Index(None, "turn"),
)
