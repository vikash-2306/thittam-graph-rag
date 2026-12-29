from scheme_routing import find_exact_scheme

from direct_retrieval import direct_retrieve

import re
import time

from collections import deque

from groq import RateLimitError
from llm_provider import ProviderError

from chatbot import (
    ask_chatbot,
    display_response,
    extract_sources
)

from retriever import (
    driver,
    MODEL_NAME
)

from guardrails import input_guardrail, output_guardrail


# =========================================================
# CONFIGURATION
# =========================================================

MAX_HISTORY = 5


# =========================================================
# CONVERSATION MEMORY
# =========================================================

class ConversationMemory:

    def __init__(self, max_history=5):

        self.history = deque(maxlen=max_history)

        self.current_scheme = None

    def update_scheme(self, result):

        scheme_intents = {

            "scheme_details",

            "funding",

            "eligibility",

            "application"

        }

        intent = result.get("intent")

        sources = result.get("sources", [])

        status = result.get("status")

        if status in {"success", "output_blocked"}:

            if (
                intent in scheme_intents
                and len(sources) == 1
            ):

                self.current_scheme = sources[0]["scheme"]

            else:

                self.current_scheme = None

        elif status == "no_data":

            self.current_scheme = None

    def add_message(
        self,
        question,
        rewritten_question,
        result
    ):

        # Update scheme from retrieved source

        self.update_scheme(result)

        # Store only successful answers

        if result.get("status") != "success":

            return

        self.history.append({

            "question": question,

            "rewritten_question": rewritten_question,

            "answer": result["answer"],

            "intent": result.get("intent"),

            "entity": result.get("entity")

        })

    def get_history(self):

        return list(self.history)

    def get_current_scheme(self):

        return self.current_scheme

    def clear(self):

        self.history.clear()

        self.current_scheme = None

    def display_memory(self):

        print("\n" + "=" * 65)

        print("CONVERSATION MEMORY")

        print("=" * 65)

        print(
            "\nCurrent scheme:",
            self.current_scheme
        )

        print(
            "Stored conversations:",
            len(self.history)
        )

        if not self.history:

            print("No conversation history.")

            return

        for index, message in enumerate(
            self.history,
            start=1
        ):

            print("\n" + "-" * 65)

            print(f"Conversation {index}")

            print(
                "Question:",
                message["question"]
            )

            print(
                "Rewritten question:",
                message["rewritten_question"]
            )

            print(
                "Intent:",
                message["intent"]
            )

            print(
                "Answer:",
                message["answer"][:250]
            )


# =========================================================
# RULE-BASED FOLLOW-UP DETECTION
# =========================================================

FOLLOWUP_PATTERNS = {

    "eligibility": [

        r"who is eligible",

        r"who is eligible for it",

        r"who is eligible for this scheme",

        r"what is the eligibility",

        r"what are the eligibility criteria",

        r"who can apply",

        r"who can apply for it",

        r"am i eligible",

        r"eligibility"

    ],

    "funding": [

        r"how much is the subsidy",

        r"what is the subsidy",

        r"how much is the subsidy for it",

        r"what is the subsidy amount",

        r"how much is the funding",

        r"what is the funding",

        r"how much financial assistance is provided",

        r"what is its subsidy",

        r"funding",

        r"subsidy"

    ],

    "application": [

        r"how can i apply",

        r"how can i apply for it",

        r"how do i apply",

        r"how to apply",

        r"how to apply for it",

        r"where can i apply",

        r"what is the application process",

        r"application procedure"

    ],

    "scheme_details": [

        r"explain it",

        r"explain it in detail",

        r"tell me more",

        r"tell me more about it",

        r"what are its benefits",

        r"what are the benefits",

        r"explain this scheme"

    ]

}


# =========================================================
# IDENTIFY FOLLOW-UP TYPE
# =========================================================

def detect_followup(question):

    normalized = question.casefold().strip()

    normalized = re.sub(
        r"[?.!]+$",
        "",
        normalized
    )

    normalized = re.sub(
        r"\s+",
        " ",
        normalized
    )

    for intent, patterns in FOLLOWUP_PATTERNS.items():

        for pattern in patterns:

            if re.fullmatch(pattern, normalized):

                return intent

    return None


# =========================================================
# REWRITE QUESTION USING PYTHON
# =========================================================

def rewrite_question(question, memory):

    current_scheme = memory.get_current_scheme()

    followup_type = detect_followup(question)

    if not followup_type or not current_scheme:

        return question

    templates = {

        "eligibility": (
            f"Who is eligible for {current_scheme}?"
        ),

        "funding": (
            f"What is the funding for {current_scheme}?"
        ),

        "application": (
            f"How can I apply for {current_scheme}?"
        ),

        "scheme_details": (
            f"Explain {current_scheme} in detail."
        )

    }

    return templates.get(
        followup_type,
        question
    )


def local_scheme_answer(question, scheme):

    start = time.perf_counter()

    fields = {

        "Department": "department",

        "Beneficiaries": "beneficiaries",

        "Funding": "funding_pattern",

        "Benefit type": "benefit_type",

        "Description": "description",

        "Application procedure": "application_process",

        "Sponsored by": "sponsored_by"

    }

    answer = f"**{scheme['scheme_name']}**\n\n"

    for label, key in fields.items():

        value = scheme.get(key)

        if value:

            answer += f"**{label}**\n\n{value}\n\n"

    records = [{

        **scheme,

        "scheme": scheme["scheme_name"],

        "source": scheme["source_url"]

    }]

    valid, reason = output_guardrail(
        answer,
        records
    )

    if not valid:

        print("Guardrail failure:", reason)

        answer = (
            "Unable to verify the response. "
            "Please consult the official source."
        )

    elapsed = round(
        time.perf_counter() - start,
        4
    )

    return {

        "status": "success" if valid else "output_blocked",

        "question": question,

        "answer": answer,

        "sources": extract_sources(records),

        "intent": "scheme_details",

        "entity": scheme["scheme_name"],

        "total_records": 1,

        "context_records": 1,

        "guardrails": {

            "input": "PASSED",

            "retrieval": "PASSED",

            "output": "PASSED" if valid else "FAILED"

        },

        "retrieval_time": 0,

        "generation_time": elapsed,

        "total_time": elapsed,

        "retrieval_method": "Local JSON",

        "llm_calls": 0

    }


# =========================================================
# MEMORY ENABLED RAG PIPELINE
# =========================================================

def ask_with_memory(question, memory):

    start_time = time.perf_counter()

    valid, message = input_guardrail(question)

    if not valid:

        result = ask_chatbot(question)

        result["original_question"] = question

        result["rewritten_question"] = question

        result["memory_used"] = False

        result["memory_time"] = 0

        return result

    memory_start = time.perf_counter()

    followup_type = detect_followup(question)

    # Handle follow-up without previous scheme

    if followup_type and not memory.get_current_scheme():

        return {

            "status": "clarification",

            "question": question,

            "original_question": question,

            "rewritten_question": question,

            "answer": (
                "Please specify the scheme name "
                "so I can retrieve the correct information."
            ),

            "sources": [],

            "intent": followup_type,

            "entity": None,

            "total_records": 0,

            "context_records": 0,

            "memory_used": False,

            "memory_time": 0,

            "retrieval_time": 0,

            "generation_time": 0,

            "total_time": round(
                time.perf_counter() - start_time,
                4
            ),

            "guardrails": {

                "input": "PASSED",

                "retrieval": "NOT RUN",

                "output": "NOT RUN"

            }

        }

    rewritten_question = rewrite_question(
        question,
        memory
    )

    memory_time = (
        time.perf_counter() - memory_start
    )

    memory_used = (
        question != rewritten_question
    )

    # =========================================================
    # OPTIMIZED RETRIEVAL ROUTING
    # =========================================================

    direct_intents = {
        "funding",
        "eligibility",
        "application"
    }

    current_scheme = memory.get_current_scheme()

    exact_scheme = find_exact_scheme(question)


    # Route 1: Local JSON retrieval

    if exact_scheme:

        print("Using local JSON retrieval.")

        result = local_scheme_answer(
            question,
            exact_scheme
        )


    # Route 2: Direct Neo4j retrieval

    elif (
        followup_type in direct_intents
        and current_scheme
    ):

        print("Using direct Neo4j retrieval.")

        result = direct_retrieve(
            question=question,
            scheme=current_scheme,
            intent=followup_type
        )


    # Route 3: Graph RAG

    else:

        print("Using Graph RAG pipeline.")

        result = ask_chatbot(
            rewritten_question
        )

        result["retrieval_method"] = "Graph RAG"

    # Update conversation memory

    memory.add_message(

        question,

        rewritten_question,

        result

    )

    result["original_question"] = question

    result["rewritten_question"] = rewritten_question

    result["memory_used"] = memory_used

    result["memory_time"] = round(
        memory_time,
        6
    )

    result["total_time"] = round(
        time.perf_counter() - start_time,
        2
    )

    return result


# =========================================================
# DISPLAY MEMORY DETAILS
# =========================================================

def display_memory_details(result, memory):

    print("\n" + "-" * 65)

    print("CONVERSATION MEMORY DETAILS")

    print("-" * 65)

    print(
        "Original question  :",
        result["original_question"]
    )

    print(
        "Rewritten question :",
        result["rewritten_question"]
    )

    print(
        "Memory used        :",
        result["memory_used"]
    )

    print(
        "Current scheme     :",
        memory.get_current_scheme()
    )

    print(
        "Stored messages    :",
        len(memory.get_history())
    )

    print(
        "Memory processing  :",
        result["memory_time"],
        "seconds"
    )

    print("=" * 65)


# =========================================================
# MAIN FUNCTION
# =========================================================

def main():

    print("=" * 65)

    print("TAMIL NADU GOVERNMENT SCHEMES")

    print("GRAPH RAG CHATBOT WITH MEMORY")

    print("=" * 65)

    memory = ConversationMemory(
        max_history=MAX_HISTORY
    )

    try:

        driver.verify_connectivity()

        print("\nNeo4j connected successfully.")

        print("Using model:", MODEL_NAME)

        print("Conversation memory enabled.")

        print("Memory method: Rule-based")

        print("Maximum history:", MAX_HISTORY)

        print("\nAvailable commands:")

        print("memory - Display history")

        print("clear  - Clear memory")

        print("exit   - Stop chatbot")

        while True:

            print("\n" + "-" * 65)

            question = input("\nYou: ").strip()

            if question.lower() in [
                "exit",
                "quit"
            ]:

                print("\nGoodbye!")

                break

            if question.lower() == "clear":

                memory.clear()

                print(
                    "\nConversation memory cleared."
                )

                continue

            if question.lower() == "memory":

                memory.display_memory()

                continue

            try:

                print("\nProcessing question...")

                result = ask_with_memory(
                    question,
                    memory
                )

                display_response(result)

                display_memory_details(
                    result,
                    memory
                )

            except ProviderError as error:
                print(str(error))

            except RateLimitError as error:

                print("\n" + "=" * 65)

                print("GROQ API RATE LIMIT REACHED")

                print("=" * 65)

                response = getattr(
                    error,
                    "response",
                    None
                )

                retry_after = None

                if response is not None:

                    retry_after = response.headers.get(
                        "retry-after"
                    )

                if retry_after:

                    print(
                        "Retry after:",
                        retry_after,
                        "seconds"
                    )

                else:

                    print(
                        "Check your Groq API usage "
                        "and available quota."
                    )

                print(
                    "Your conversation memory "
                    "has been preserved."
                )

            except KeyboardInterrupt:

                print("\nExecution stopped.")

                break

            except Exception as error:

                print(
                    "\nError type:",
                    type(error).__name__
                )

                print(
                    "Unable to process the request."
                )

    finally:

        driver.close()

        print("\nNeo4j connection closed.")


# =========================================================
# RUN PROGRAM
# =========================================================

if __name__ == "__main__":

    main()
