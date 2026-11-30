"""Identity and persistence shared by Forecast Studio and supply endpoints."""
import hashlib
import json

from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import PlanningForecast
from .features import Key


def series_id(version: int, key: Key) -> str:
    return hashlib.sha256(json.dumps([version, *key]).encode()).hexdigest()


def save_forecast(session, values: dict) -> None:
    insert = postgres_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(PlanningForecast).values(**values)
    session.execute(statement.on_conflict_do_update(index_elements=[PlanningForecast.series_id],
                                                    set_={key: value for key, value in values.items() if key != "series_id"}))
