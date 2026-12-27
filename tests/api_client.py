"""Requests to the application with no server: `httpx` calls it directly."""

import asyncio

import httpx
from fastapi import FastAPI

from brain.api.settings import ApiSettings


def settings(**changes) -> ApiSettings:
    values = {
        "app_dsn": "",
        "list_limit": 50,
        "list_limit_max": 200,
        "body_limit_bytes": 65536,
        "connect_timeout_seconds": 10,
        "statement_timeout_seconds": 30,
        "lock_timeout_seconds": 10,
        "max_connections": 20,
        "request_keep_days": 30,
        "docs": False,
    }
    return ApiSettings(**(values | changes))


def request(app: FastAPI, method: str, url: str, **options) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            return await client.request(method, url, **options)

    return asyncio.run(send())


def get(app: FastAPI, url: str, **options) -> httpx.Response:
    return request(app, "GET", url, **options)
