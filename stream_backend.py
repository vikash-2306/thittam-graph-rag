# =========================================================
# stream_backend.py
# =========================================================

import time
from funding import funding_answer
from scheme_routing import record_answer

from langgraph.config import get_stream_writer

import chatbot as chat
import memory_chat as memory

from guardrails import (
    input_guardrail,
    output_guardrail,
    retrieval_guardrail
)

from retriever import llm, retrieve


class Thittam:

    model = llm

    def prepare(self, question, scheme):

        start = time.perf_counter()

        valid, message = input_guardrail(question)

        meta = {

            "question": question,
            "original_question": question,
            "rewritten_question": question,
            "memory_used": False,
            "entity": None,
            "intent": None,
            "total_records": 0,
            "context_records": 0,
            "retrieval_method": "Graph RAG",
            "retrieval_time": 0,
            "generation_time": 0,

            "guardrails": {

                "input": "PASSED" if valid else "FAILED",
                "retrieval": "NOT RUN",
                "output": "NOT RUN"

            }

        }

        def ready(status, answer, sources=None):

            return {

                "result": {

                    **meta,

                    "status": status,

                    "answer": answer,

                    "sources": sources or [],

                    "retrieval_time": round(
                        time.perf_counter() - start,
                        3
                    )

                }

            }

        # -------------------------------------------------
        # INPUT VALIDATION
        # -------------------------------------------------

        if not valid:

            return ready("blocked", message)

        write = get_stream_writer()

        write({
            "status": "Checking conversation memory"
        })

        # -------------------------------------------------
        # CONVERSATION MEMORY
        # -------------------------------------------------

        mem = memory.ConversationMemory(
            max_history=5
        )

        mem.current_scheme = scheme

        follow = memory.detect_followup(question)

        if follow and not scheme:

            return ready(

                "clarification",

                "Please specify the scheme name so I "
                "can retrieve the correct information."

            )

        rewritten = memory.rewrite_question(
            question,
            mem
        )

        meta.update(

            memory_used=rewritten != question,

            rewritten_question=rewritten

        )

        valid, message = input_guardrail(rewritten)

        if not valid:

            meta["guardrails"]["input"] = "FAILED"

            return ready("blocked", message)

        # -------------------------------------------------
        # LOCAL JSON RETRIEVAL
        # -------------------------------------------------

        write({
            "status": "Searching the scheme directory"
        })

        exact = memory.find_exact_scheme(question)

        if exact:

            return {

                "result": {

                    **meta,

                    **memory.local_scheme_answer(
                        question,
                        exact
                    )

                }

            }

        # -------------------------------------------------
        # DIRECT NEO4J RETRIEVAL
        # -------------------------------------------------

        if follow in {

            "application",
            "eligibility",
            "funding"

        } and scheme:

            write({

                "status": (
                    "Looking up the selected scheme "
                    "in Neo4j"
                )

            })

            return {

                "result": {

                    **meta,

                    **memory.direct_retrieve(
                        question,
                        scheme,
                        follow
                    )

                }

            }

        # -------------------------------------------------
        # GRAPH RAG RETRIEVAL
        # -------------------------------------------------

        write({

            "status": (
                "Identifying the question and "
                "querying Neo4j"
            )

        })

        found = retrieve(rewritten)

        intent = found.get("intent")

        entity = found.get("entity")

        meta.update(
            intent=intent,
            entity=entity
        )

        if found["status"] == "blocked":

            meta["guardrails"]["retrieval"] = "BLOCKED"

            return ready(
                "blocked",
                found["message"]
            )

        rows = found.get("context", [])

        # -------------------------------------------------
        # RETRIEVAL GUARDRAIL
        # -------------------------------------------------

        valid, message = retrieval_guardrail(rows)

        if not valid:

            meta["guardrails"]["retrieval"] = "FAILED"

            return ready("no_data", message)

        meta["guardrails"]["retrieval"] = "PASSED"

        meta["total_records"] = len(rows)

        write({

            "status": (
                f"Found {len(rows)} matching records"
            )

        })

        answer = None

        # -------------------------------------------------
        # LIST QUERIES
        # -------------------------------------------------

        if intent in {

            "all_districts",
            "all_schemes",
            "district",
            "beneficiary"

        }:

            answer = chat.generate_list_answer(
                intent,
                rows
            )

        else:

            matches = [

                row for row in rows

                if row.get(
                    "scheme", ""
                ).casefold().strip()

                == (entity or "").casefold().strip()

            ]

            if len(matches) == 1:

                rows = matches

            if len(rows) > 1:

                answer = (
                    "Please specify the exact scheme name:\n\n"
                    + "\n".join(

                        f"{i}. {row['scheme']}"

                        for i, row in enumerate(
                            rows,
                            start=1
                        )

                    )
                )

            elif intent in {"eligibility", "application"}:
                answer = record_answer(question, intent, rows[0])
            elif intent == "funding":
                if not (rows[0].get("funding") or "").strip():
                    return ready("no_data", "Funding information is unavailable.",
                                 chat.extract_sources(rows))
                answer = funding_answer(question, rows[0])

        # -------------------------------------------------
        # CONTEXT PREPARATION
        # -------------------------------------------------

        if answer:

            context = None

            selected = rows

        else:

            context, selected = chat.format_context(
                rows
            )

        if not selected:

            meta["guardrails"]["retrieval"] = "FAILED"

            return ready(

                "no_data",

                "Please ask a more specific question."

            )

        meta.update(

            context_records=len(selected),

            retrieval_time=round(
                time.perf_counter() - start,
                3
            )

        )

        plan = {

            "meta": meta,

            "records": selected

        }

        if answer:

            return {

                "result": self.finish(
                    plan,
                    answer,
                    0
                )

            }

        # -------------------------------------------------
        # LLM PROMPT
        # -------------------------------------------------

        plan["messages"] = [

            (
                "system",
                chat.SYSTEM_PROMPT
            ),

            (
                "human",

                f"USER QUESTION:\n{rewritten}\n\n"

                f"RETRIEVED KNOWLEDGE GRAPH CONTEXT:\n"

                f"{context}\n\n"

                "Answer using only this context."

            )

        ]

        return plan

    # =====================================================
    # OUTPUT VALIDATION
    # =====================================================

    def safe(self, text, plan):

        if plan["meta"]["intent"] in {"beneficiary", "district", "all_schemes"}:
            return output_guardrail(text, plan["records"], scheme_list=True)[0]

        return output_guardrail(
            text,
            plan["records"]
        )[0]

    def block(self, plan):

        return self.finish(
            plan,
            "",
            0,
            blocked=True
        )

    def finish(
        self,
        plan,
        text,
        elapsed,
        blocked=False
    ):

        ok = (
            not blocked
            and self.safe(text, plan)
        )

        meta = plan["meta"]

        return {

            **meta,

            "guardrails": {

                **meta["guardrails"],

                "output": "PASSED" if ok else "FAILED"

            },

            "status": (
                "success"
                if ok
                else "output_blocked"
            ),

            "generation_time": round(
                elapsed,
                3
            ),

            "answer": (

                text if ok

                else (
                    "I could not verify the answer. "
                    "Please consult the official source."
                )

            ),

            "sources": chat.extract_sources(
                plan["records"]
            )

        }
