import os

import dateparser  # noqa: F401 - imported so idle memory includes it
import dateutil.rrule  # noqa: F401
from fastapi import FastAPI
from mcp.server import MCPServer  # noqa: F401
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1))
app = FastAPI()


@app.get("/health")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"ok": True}
