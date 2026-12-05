import datetime as dt
import re
from typing import Annotated

from fastapi import Path, Query

from ito.core.problems import InvalidError

# Why: a day in a query is read here, strictly, as YYYY-MM-DD; FastAPI would also take numbers.
type DayText = Annotated[str, Query(json_schema_extra={"format": "date"})]


def parse_day(given: str) -> dt.date:
    shown = f"{given} isn't a day, such as 2026-12-04."
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", given) is None:
        raise InvalidError(shown)
    try:
        return dt.date.fromisoformat(given)
    except ValueError:
        raise InvalidError(shown) from None


type DayPath = Annotated[str, Path(json_schema_extra={"format": "date"})]
