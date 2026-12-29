# =========================================================
# stream_graph.py
# =========================================================

import asyncio
import math
import time
from email.utils import parsedate_to_datetime

from contextlib import aclosing

from typing import (
    TypedDict,
    Any
)

from langgraph.config import get_stream_writer

from langgraph.graph import (
    StateGraph,
    START,
    END
)

from langchain_core.runnables import RunnableConfig

from groq import RateLimitError
from llm_provider import GeminiText, ProviderError
from rate_limits import quota_kind


# =========================================================
# STREAMING MODES
# =========================================================

MODES = [
    "messages",
    "updates",
    "custom"
]


# =========================================================
# GRAPH STATE
# =========================================================

class State(TypedDict, total=False):

    question: str

    scheme: str | None

    plan: dict[str, Any]

    result: dict[str, Any]


# =========================================================
# CUSTOM PROGRESS EVENTS
# =========================================================

def progress(status):

    writer = get_stream_writer()

    writer({
        "status": status
    })


# =========================================================
# BUILD LANGGRAPH
# =========================================================

def build_graph(backend):

    # -----------------------------------------------------
    # RETRIEVAL NODE
    # -----------------------------------------------------

    async def lookup(state: State):

        progress(
            "Checking the question and scheme context"
        )

        plan = await asyncio.to_thread(

            backend.prepare,

            state["question"],

            state.get("scheme")

        )

        progress("Records checked")

        return {
            "plan": plan
        }

    # -----------------------------------------------------
    # ANSWER GENERATION NODE
    # -----------------------------------------------------

    async def answer(
        state: State,
        config: RunnableConfig
    ):

        plan = state["plan"]

        # Local and deterministic responses

        if "result" in plan:

            result = plan["result"]

            progress("Preparing the response")

            return {
                "result": result
            }

        progress(
            "Writing the answer from government records"
        )

        started = time.perf_counter()

        pieces = []

        # Stream actual model tokens

        async with aclosing(

            backend.model.astream(

                plan["messages"],

                config=config

            )

        ) as chunks:

            async for chunk in chunks:

                if chunk.text:
                    # ChatGroq emits LangChain messages automatically. Native
                    # Gemini chunks enter the same guarded buffer via custom events.
                    if isinstance(chunk, GeminiText):
                        get_stream_writer()({"gemini_token": chunk.text})

                    pieces.append(
                        chunk.text
                    )

        progress("Checking the answer")

        return {

            "result": backend.finish(

                plan,

                "".join(pieces),

                time.perf_counter() - started

            )

        }

    # -----------------------------------------------------
    # GRAPH DEFINITION
    # -----------------------------------------------------

    graph = StateGraph(State)

    graph.add_node(
        "lookup",
        lookup
    )

    graph.add_node(
        "answer",
        answer
    )

    graph.add_edge(
        START,
        "lookup"
    )

    graph.add_edge(
        "lookup",
        "answer"
    )

    graph.add_edge(
        "answer",
        END
    )

    return graph.compile()


# =========================================================
# EVENT FORMAT
# =========================================================

def event(kind, **data):

    return {

        "type": kind,

        **data

    }


def retry_seconds(header):
    """Keep SSE retry hints in seconds even for HTTP dates and fractional delays."""
    try:
        try:
            seconds = float(header)
        except ValueError:
            seconds = parsedate_to_datetime(header).timestamp() - time.time()
        return max(0, math.ceil(seconds))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# =========================================================
# STREAM GRAPH EVENTS
# =========================================================

async def events(
    graph,
    backend,
    question,
    scheme=None
):

    start = time.perf_counter()

    plan = None

    result = None

    pending = []

    draft = ""

    blocked = False

    try:

        stream = graph.astream(

            {

                "question": question,

                "scheme": scheme

            },

            stream_mode=MODES,

            version="v2"

        )

        async with aclosing(stream):

            async for part in stream:

                mode = part["type"]

                data = part["data"]

                if mode == "custom" and isinstance(data, dict) and "gemini_token" in data:
                    mode = "messages"
                    data = GeminiText(data["gemini_token"]), {"langgraph_node": "answer"}

                # -----------------------------------------
                # CUSTOM TOOL PROGRESS
                # -----------------------------------------

                if mode == "custom":

                    if (

                        isinstance(data, dict)

                        and isinstance(
                            data.get("status"),
                            str
                        )

                    ):

                        yield event(

                            "status",

                            source="custom",

                            status=data["status"]

                        )

                # -----------------------------------------
                # GRAPH STATE UPDATES
                # -----------------------------------------

                elif mode == "updates":

                    for node, update in data.items():

                        if node == "lookup":

                            plan = update["plan"]

                        elif node == "answer":

                            result = update["result"]

                        else:

                            continue

                        # Keep internal prompts and
                        # retrieved context private.

                        yield event(

                            "status",

                            source="updates",

                            step=node,

                            status=(

                                "Search complete"

                                if node == "lookup"

                                else "Answer checked"

                            ),

                            completed=True

                        )

                # -----------------------------------------
                # LLM TOKEN STREAM
                # -----------------------------------------

                elif mode == "messages":

                    token, metadata = data

                    # Only expose final answer tokens.

                    if (

                        metadata.get(
                            "langgraph_node"
                        ) != "answer"

                        or not token.text

                    ):

                        continue

                    if (

                        plan is None

                        or "result" in plan

                        or blocked

                    ):

                        continue

                    text = token.text

                    # Buffer incomplete words so amounts
                    # and credentials are checked together.
                    #
                    # Streamed prefixes are provisional.
                    # Full validation occurs at completion.

                    if pending and (

                        text[0].isspace()

                        or pending[-1][-1].isspace()

                    ):

                        if backend.safe(
                            draft,
                            plan
                        ):

                            for piece in pending:

                                yield event(
                                    "token",
                                    text=piece
                                )

                        else:

                            blocked = True

                        pending.clear()

                    draft += text

                    pending.append(text)

        # -------------------------------------------------
        # FINAL RESPONSE VALIDATION
        # -------------------------------------------------

        if result is None:

            raise RuntimeError(
                "Missing answer update"
            )

        if (

            blocked

            and result["status"] == "success"

        ):

            result = backend.block(plan)

        if result["status"] == "success":

            # Deterministic response

            if not draft:

                if result["answer"]:

                    yield event(

                        "token",

                        text=result["answer"]

                    )

            # Flush remaining model tokens

            elif result["answer"] == draft:

                for piece in pending:

                    yield event(
                        "token",
                        text=piece
                    )

        result["total_time"] = round(

            time.perf_counter() - start,

            3

        )

        yield event(

            "done",

            result=result

        )

    # -----------------------------------------------------
    # CLIENT DISCONNECT
    # -----------------------------------------------------

    except asyncio.CancelledError:

        raise

    # -----------------------------------------------------
    # GROQ RATE LIMIT
    # -----------------------------------------------------

    except ProviderError as error:
        if error.status_code == 429:
            yield event("error", message="Language service usage limit reached.",
                        quota=error.quota, retry_after=math.ceil(error.delay or 0))
        else:
            yield event("error", message=str(error))

    except RateLimitError as error:

        delay = error.response.headers.get(
            "retry-after",
            ""
        )

        yield event(

            "error",

            message="Groq usage limit reached.",

            quota=quota_kind(error),
            retry_after=retry_seconds(delay)

        )

    # -----------------------------------------------------
    # GENERAL ERROR HANDLING
    # -----------------------------------------------------

    except Exception as error:

        print(
            "Stream failed:",
            type(error).__name__
        )

        yield event(

            "error",

            message=(
                "Unable to complete the answer. "
                "Please try again."
            )

        )
