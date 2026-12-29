import time
from funding import format_funding

from retriever import execute_query

from guardrails import (
    input_guardrail,
    retrieval_guardrail,
    output_guardrail
)

from chatbot import extract_sources


# =========================================================
# DIRECT RETRIEVAL
# =========================================================

def direct_retrieve(question, scheme, intent):
    from scheme_routing import format_record, find_exact_scheme

    start_time = time.perf_counter()

    guardrails = {
        "input": "NOT RUN",
        "retrieval": "NOT RUN",
        "output": "NOT RUN"
    }

    records = []

    retrieval_time = 0

    def response(status, answer, sources=None):

        return {

            "status": status,

            "question": question,

            "answer": answer,

            "sources": sources or [],

            "intent": intent,

            "entity": scheme,

            "total_records": len(records),

            "context_records": len(records),

            "guardrails": guardrails.copy(),

            "retrieval_time": round(
                retrieval_time, 3
            ),

            "generation_time": 0,

            "total_time": round(
                time.perf_counter() - start_time,
                3
            ),

            "retrieval_method": "Direct Neo4j",

            "llm_calls": 0

        }

    # Input validation

    valid, message = input_guardrail(question)

    if not valid:

        guardrails["input"] = "FAILED"

        return response("blocked", message)

    guardrails["input"] = "PASSED"

    # Validate supported intents

    allowed_intents = {
        "funding",
        "eligibility",
        "application"
    }

    if intent not in allowed_intents:

        raise ValueError("Unsupported direct intent")

    # Retrieve directly from Neo4j

    retrieval_start = time.perf_counter()

    retrieved = execute_query(intent, scheme)

    # Keep exact scheme matches

    records = [

        record for record in retrieved

        if record.get(
            "scheme", ""
        ).casefold().strip() == scheme.casefold().strip()

    ]

    retrieval_time = (
        time.perf_counter() - retrieval_start
    )

    # Retrieval guardrail

    valid, message = retrieval_guardrail(records)

    if not valid:

        guardrails["retrieval"] = "FAILED"

        return response("no_data", message)

    if len(records) != 1:

        guardrails["retrieval"] = "FAILED"

        return response(
            "clarification",
            "Multiple matching records were found. "
            "Please specify the scheme again."
        )

    guardrails["retrieval"] = "PASSED"

    record = records[0]

    sources = extract_sources(records)

    # Funding response

    if intent == "funding":

        funding = record.get("funding")

        if not funding:

            return response(
                "no_data",
                "Funding information is unavailable.",
                sources
            )

        answer = format_funding(record["scheme"], funding)

    # Application response

    elif intent == "application":

        application = record.get("application")

        if not application:

            return response(
                "no_data",
                "Application information is unavailable.",
                sources
            )

        answer = (
            f"**{scheme}**\n\n"
            f"**Application procedure**\n\n"
            f"{application}"
        )

    # Eligibility response

    elif intent == "eligibility" and (answer := format_record(find_exact_scheme(scheme), intent, record)):
        pass  # The official description already covers every graph condition.
    elif intent == "eligibility":

        groups = record.get("eligible_groups") or []

        preferences = record.get("preferred_groups") or []

        conditions = record.get("eligibility") or []

        description = record.get("description")

        if not any([
            groups,
            preferences,
            conditions,
            description
        ]):

            return response(
                "no_data",
                "Eligibility information is unavailable.",
                sources
            )

        answer = f"**{scheme}**\n\n"

        if groups:

            answer += "**Eligible groups**\n\n"

            for group in groups:

                answer += f"- {group}\n"

        if preferences:

            answer += "\n**Preference given to**\n\n"

            for group in preferences:

                answer += f"- {group}\n"

        if conditions:

            answer += "\n**Eligibility conditions**\n\n"

            for condition in conditions:

                if condition not in groups:

                    answer += f"- {condition}\n"

        if description:

            answer += (
                "\n**Official scheme description**\n\n"
                f"{description}"
            )

    # Output guardrail

    valid, message = output_guardrail(
        answer,
        records
    )

    if not valid:

        guardrails["output"] = "FAILED"

        print("Guardrail failure:", message)

        return response(
            "output_blocked",
            "Unable to verify the answer. "
            "Please consult the official source.",
            sources
        )

    guardrails["output"] = "PASSED"

    return response(
        "success",
        answer,
        sources
    )
