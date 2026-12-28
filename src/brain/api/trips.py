"""`/v1/trips` (spec-api.md section 6): the coming trips, and what one of them does to each open item."""

import uuid
from datetime import datetime
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from brain import availability, follow_up_store
from brain.api import auth, database, shapes, writes
from brain.db.session import as_user

# The parts of a review, in the order the bot shows them.
_PARTS = ("due_inside", "paused", "continues")


class TripDays(writes.Body):
    first_day: writes.Day
    last_day: writes.Day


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

    @routes.post("/trips")
    def add_trip(
        request: Request, who: auth.Who, sent: Annotated[writes.Sent[TripDays], writes.body(TripDays)]
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            days = sent.fields
            # Held while the days are checked, so that the zone cannot change before they are written.
            follow_up_store.schedule_lock(conn, who.user_id)
            availability.require_to_come(conn, who.user_id, at, days.last_day)
            added = availability.add_trip_in(conn, who.user_id, at, days.first_day, days.last_day)
            return {"id": str(added.id)}

        return writes.once(request, who, sent, work, lambda _, result: result)

    @routes.patch("/trips/{trip_id}")
    def move_trip(
        request: Request,
        who: auth.Who,
        trip_id: uuid.UUID,
        sent: Annotated[writes.Sent[TripDays], writes.body(TripDays)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            days = sent.fields
            availability.move_trip_in(conn, who.user_id, at, trip_id, days.first_day, days.last_day)
            return {"id": str(trip_id)}

        return writes.once(request, who, sent, work, lambda _, result: result)

    @routes.delete("/trips/{trip_id}")
    def remove_trip(
        request: Request,
        who: auth.Who,
        trip_id: uuid.UUID,
        sent: Annotated[writes.Sent[writes.Body], writes.body(writes.Body)],
    ) -> JSONResponse:
        def work(conn: psycopg.Connection, at: datetime, _: str) -> dict[str, Any]:
            # Held from the check to the removal.
            follow_up_store.schedule_lock(conn, who.user_id)
            availability.coming_trip_in(conn, who.user_id, at, trip_id)
            availability.remove_trip_in(conn, who.user_id, at, trip_id)
            return {"id": str(trip_id)}

        return writes.once(request, who, sent, work, lambda _, result: result)

    return routes
