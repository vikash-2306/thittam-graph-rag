# =========================================================
# stream_client.py
# =========================================================

import os

import httpx

from httpx_sse import connect_sse


ENDPOINT = (
    "http://127.0.0.1:8787/api/chat/stream"
)


# =========================================================
# PROCESS SSE EVENTS
# =========================================================

def consume(source, on_text, on_status):

    text = ""

    for frame in source:

        item = frame.json()

        kind = item["type"]

        if kind != frame.event:

            raise ValueError(
                "SSE event mismatch"
            )

        # Incoming LLM tokens

        if kind == "token":

            text += item["text"]

            on_text(text)

        # Tool and graph progress

        elif kind == "status":

            on_status(item["status"])

        # Streaming error

        elif kind == "error":

            hint = (

                f" Retry after "
                f"{item['retry_after']} seconds."

                if item.get("retry_after")

                else ""

            )

            return {

                "status": "error",

                "answer": item["message"] + hint

            }

        # Completed response

        elif kind == "done":

            return item["result"]

        else:

            raise ValueError(
                "Unknown SSE event"
            )

    return {

        "status": "error",

        "answer": (
            "Connection interrupted. "
            "Please try again."
        )

    }


# =========================================================
# SEND STREAMING REQUEST
# =========================================================

def request_stream(

    question,

    memory,

    on_text,

    on_status

):

    key = os.getenv(
        "THITTAM_STREAM_KEY"
    )

    if not key:

        return {

            "status": "error",

            "answer": (
                "Configure the streaming "
                "service key first."
            )

        }

    try:

        with httpx.Client(

            timeout=httpx.Timeout(
                120,
                connect=5
            ),

            trust_env=False

        ) as client:

            with connect_sse(

                client,

                "POST",

                ENDPOINT,

                headers={

                    "Authorization": f"Bearer {key}"

                },

                json={

                    "question": question,

                    "scheme": (
                        memory.get_current_scheme()
                    )

                }

            ) as source:

                source.response.raise_for_status()

                result = consume(

                    source.iter_sse(),

                    on_text,

                    on_status

                )

    except (

        httpx.HTTPError,

        ValueError,

        KeyError,

        TypeError

    ) as error:

        print(

            "Stream interrupted:",

            type(error).__name__

        )

        return {

            "status": "error",

            "answer": (
                "Streaming connection interrupted. "
                "Check the local service and try again."
            )

        }

    # Update memory only after a completed response.

    if result["status"] in {

        "success",

        "output_blocked",

        "no_data"

    }:

        memory.add_message(

            question,

            result.get(
                "rewritten_question",
                question
            ),

            result

        )

    return result