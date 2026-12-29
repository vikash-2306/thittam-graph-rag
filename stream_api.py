import asyncio
import json
import os
import secrets
import time
from response_insights import observe

from contextlib import aclosing

import anyio

from dotenv import load_dotenv

from fastapi import (
    FastAPI,
    Header,
    HTTPException
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field
)

from sse_starlette import EventSourceResponse

from stream_graph import (
    build_graph,
    events
)


# =========================================================
# SSE RESPONSE CLEANUP
# =========================================================

class ClosingResponse(EventSourceResponse):

    async def __call__(
        self,
        scope,
        receive,
        send
    ):

        try:

            await super().__call__(
                scope,
                receive,
                send
            )

        finally:

            with anyio.CancelScope(shield=True):

                await self.body_iterator.aclose()


# =========================================================
# REQUEST VALIDATION
# =========================================================

class RequestBody(BaseModel):

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid"
    )

    question: str = Field(
        min_length=1,
        max_length=500
    )

    scheme: str | None = Field(
        default=None,
        min_length=1,
        max_length=300
    )


# =========================================================
# FASTAPI APPLICATION
# =========================================================

def make_app(backend, key):

    if not key:

        raise RuntimeError(
            "Set THITTAM_STREAM_KEY in .env first"
        )

    app = FastAPI(
        title="Thittam Streaming API",
        version="1.0.0"
    )

    graph = build_graph(backend)

    # Health check

    @app.get("/health")
    async def health():

        return {
            "status": "ok",
            "service": "Thittam Streaming API"
        }

    # Streaming endpoint

    @app.post("/api/chat/stream")
    async def stream(
        body: RequestBody,
        authorization: str = Header(default="")
    ):

        expected = f"Bearer {key}"

        if not secrets.compare_digest(
            authorization.encode(),
            expected.encode()
        ):

            raise HTTPException(
                status_code=401,
                detail="Unauthorized"
            )

        # Stream SSE events

        async def frames():

            queue = asyncio.Queue(maxsize=16)

            async def produce():
                started = time.perf_counter()
                first = None

                with observe() as finish:
                    async with aclosing(
                        events(graph, backend, body.question, body.scheme)
                    ) as source:

                        async for item in source:
                            if item["type"] == "token" and first is None:
                                first = time.perf_counter() - started
                            if item["type"] == "done":
                                item["result"]["first_token_time"] = first
                                finish(item["result"])

                            await queue.put(item)

                await queue.put(None)

            producer = asyncio.create_task(
                produce()
            )

            try:

                while True:

                    item = await queue.get()

                    if item is None:
                        break

                    yield {
                        "event": item["type"],
                        "data": json.dumps(
                            item,
                            ensure_ascii=False
                        )
                    }

            finally:

                # Cancel generation on disconnect

                with anyio.CancelScope(shield=True):

                    producer.cancel()

                    await asyncio.gather(
                        producer,
                        return_exceptions=True
                    )

        return ClosingResponse(
            frames(),
            ping=12,
            send_timeout=30,
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no"
            }
        )

    return app


# =========================================================
# APPLICATION FACTORY
# =========================================================

def create_app():

    load_dotenv()

    from stream_backend import Thittam

    return make_app(
        Thittam(),
        os.getenv("THITTAM_STREAM_KEY")
    )
