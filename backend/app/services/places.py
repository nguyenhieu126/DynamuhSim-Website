"""Named positions on a map, kept in one small file on the server.

A place belongs to the map it was saved on. Sending the robot to the same numbers on another map
would drive it somewhere else, so callers must filter by ``map``.
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from pydantic import Field, field_validator

from app.schemas.robot import Model

MAX_PLACES = 500


class PlaceName(Model):
    name: str = Field(min_length=1, max_length=40)

    @field_validator("name", mode="before")
    @classmethod
    def tidy(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value


class PlaceInput(PlaceName):
    x: float = Field(ge=-100, le=100)
    y: float = Field(ge=-100, le=100)
    yaw: float = Field(ge=-180, le=180)
    map: str = Field(min_length=1, max_length=120)


class Place(PlaceInput):
    id: str
    createdBy: str
    createdAt: str


class DuplicateName(ValueError):
    pass


class PlaceStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()

    def list(self) -> list[Place]:
        if not self.path.exists():
            return []
        # An unreadable file raises: it is never replaced by an empty one.
        return [Place.model_validate(item) for item in json.loads(self.path.read_text(encoding="utf-8"))["places"]]

    def add(self, data: PlaceInput, author: str) -> Place:
        with self.lock:
            places = self.list()
            if len(places) >= MAX_PLACES:
                raise OverflowError
            self._require_free(places, data.name, data.map)
            place = Place(**data.model_dump(), id=uuid4().hex, createdBy=author,
                          createdAt=datetime.now(timezone.utc).isoformat())
            self._write([*places, place])
            return place

    def rename(self, place_id: str, name: str) -> Place:
        with self.lock:
            places = self.list()
            place = self._find(places, place_id)
            self._require_free([other for other in places if other is not place], name, place.map)
            place.name = name
            self._write(places)
            return place

    def delete(self, place_id: str) -> None:
        with self.lock:
            places = self.list()
            place = self._find(places, place_id)
            self._write([other for other in places if other is not place])

    @staticmethod
    def _find(places, place_id):
        place = next((item for item in places if item.id == place_id), None)
        if place is None:
            raise KeyError(place_id)
        return place

    @staticmethod
    def _require_free(places, name, map_key):
        if any(item.map == map_key and item.name.casefold() == name.casefold() for item in places):
            raise DuplicateName(name)

    def _write(self, places):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "places": [place.model_dump() for place in places]}, ensure_ascii=False, indent=1)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            os.unlink(temporary)
            raise
