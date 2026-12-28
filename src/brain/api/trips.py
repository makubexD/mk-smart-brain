"""`/v1/trips` (spec-api.md section 6): the coming trips, and what one of them does to each open item."""

import uuid
from typing import Any

import psycopg
from fastapi import APIRouter, Request

from brain import availability, follow_up_store
from brain.api import auth, database, shapes
from brain.db.session import as_user

# The parts of a review, in the order the bot shows them.
_PARTS = ("due_inside", "paused", "continues")


def router() -> APIRouter:
    routes = auth.v1_router()

    @routes.get("/trips")
    def read_trips(request: Request, who: auth.Who, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            at = request.app.state.clock.now()
            with as_user(conn, who.user_id):
                # The real holidays, though only trips are answered: with none, a warning says the file lacks the year.
                trips = availability.week_in(conn, who.user_id, at, follow_up_store.holidays_listed()).trips
            return shapes.listed([shapes.trip(each) for each in shapes.part(trips, asked)], len(trips), asked)

        return database.run(request, read)

    @routes.get("/trips/{trip_id}")
    def read_trip(request: Request, who: auth.Who, trip_id: uuid.UUID, asked: shapes.Paging) -> dict[str, Any]:
        def read(conn: psycopg.Connection) -> dict[str, Any]:
            at = request.app.state.clock.now()
            with as_user(conn, who.user_id):
                found = availability.coming_trip_in(conn, who.user_id, at, trip_id)
                review = availability.review_in(conn, who.user_id, at, trip_id, see_private=who.see_private)
            entries = [(part, each) for part in _PARTS for each in getattr(review, part)]
            items = [shapes.review_entry(part, each) for part, each in shapes.part(entries, asked)]
            return shapes.trip(found) | shapes.listed(items, len(entries), asked)

        return database.run(request, read)

    return routes
