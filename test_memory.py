from memory_chat import (
    ConversationMemory,
    rewrite_question
)


memory = ConversationMemory(max_history=5)


# Simulate a successful retrieval

result = {

    "status": "success",

    "intent": "scheme_details",

    "entity": "Training to Farmers",

    "answer": "Sample answer",

    "sources": [
        {
            "scheme": "Training to Farmers"
        }
    ]

}


memory.add_message(
    "Explain Training to Farmers",
    "Explain Training to Farmers",
    result
)


print("=" * 60)
print("CONVERSATION MEMORY TEST")
print("=" * 60)


questions = [

    "Who is eligible for it?",

    "How much is the subsidy?",

    "How can I apply?",

    "Explain it in detail.",

    "What schemes are available in Coimbatore?"

]


for question in questions:

    rewritten = rewrite_question(
        question,
        memory
    )

    print("\nOriginal:", question)

    print("Rewritten:", rewritten)


# Test scheme switching with blocked output

blocked_result = {

    "status": "output_blocked",

    "intent": "scheme_details",

    "entity": "Distribution of Gypsum - Oil Seeds",

    "sources": [
        {
            "scheme": "Distribution of Gypsum - Oil Seeds"
        }
    ]

}


memory.add_message(
    "Explain Distribution of Gypsum - Oil Seeds",
    "Explain Distribution of Gypsum - Oil Seeds",
    blocked_result
)


print("\n" + "=" * 60)
print("SCHEME SWITCHING TEST")
print("=" * 60)

print(
    "Current scheme:",
    memory.get_current_scheme()
)

print(
    "Rewritten question:",
    rewrite_question(
        "Who is eligible for it?",
        memory
    )
)


assert memory.get_current_scheme() == (
    "Distribution of Gypsum - Oil Seeds"
)

assert len(memory.get_history()) == 1


# Test memory clearing

memory.clear()

print("\n" + "=" * 60)
print("MEMORY CLEAR TEST")
print("=" * 60)

print("Current scheme:", memory.get_current_scheme())

print("History:", memory.get_history())

assert memory.get_current_scheme() is None

assert len(memory.get_history()) == 0

print("\nMemory switching and clearing tests passed.")