# =========================================================
# app.py - COMPLETE THITTAM STREAMING FRONTEND
# =========================================================

import json
import os
import re
import time

from html import escape
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import streamlit as st
from guide_ui import details
from response_insights import observe

from dotenv import load_dotenv
from groq import RateLimitError
from llm_provider import ProviderError

from memory_chat import (
    ConversationMemory,
    ask_with_memory
)


# =========================================================
# CONFIGURATION
# =========================================================

load_dotenv()

st.set_page_config(

    page_title="Thittam · Scheme Guide",

    layout="wide",

    initial_sidebar_state="auto"

)

STREAMING_ENABLED = os.getenv(

    "THITTAM_STREAMING",

    "0"

).lower() in {

    "1",

    "true",

    "yes"

}


# =========================================================
# SESSION STATE
# =========================================================

state = st.session_state

if "guide_history" not in state:

    state.guide_history = []

    state.guide_memory = ConversationMemory(
        max_history=5
    )

    state.pending = None

    state.recent = []


# =========================================================
# HTML RENDERING
# =========================================================

def html(markup):

    st.markdown(
        markup,
        unsafe_allow_html=True
    )


# =========================================================
# COMPLETE UI STYLING
# =========================================================

html("""
<style>

:root {
    --pine: #104F40;
    --muted: #596962;
    --line: #DEDFD6;
    --background: #FFFEFA;
    --sidebar: #EFF2EB;
    --accent: #995326;
}

.stApp {
    background: var(--background);
    color: #1C332C;
}

[data-testid="stBottom"] > div {
    background: var(--background);
}

[data-testid="stHeader"] {
    background: transparent;
    height: 2.6rem;
}

[data-testid="stMainBlockContainer"] {
    max-width: 880px;
    padding: 3.2rem 2rem 6rem;
}

[data-testid="stBottomBlockContainer"] {
    max-width: 880px;
    padding: 1rem 2rem 1.2rem;
}

[data-testid="stSidebar"] {
    background: var(--sidebar);
    border-right: 1px solid var(--line);
}

[data-testid="stSidebarUserContent"] {
    padding: 1.5rem 1.45rem;
}

[data-testid="stSidebar"] .stButton button {
    justify-content: flex-start;
    text-align: left;
}

[data-testid="stSidebar"] hr {
    border-color: #D5DDD2;
}

/* BUTTONS */

.stButton button,
.stLinkButton a {
    border-radius: 8px;
    min-height: 42px;
    border-color: #CDD6CE;
    transition: background-color 0.2s ease,
                border-color 0.2s ease;
}

.stButton button[kind="primary"] {
    background: #135943;
    border-color: #135943;
    color: white;
}

.stButton button[kind="primary"]:hover {
    background: #0D4334;
    border-color: #0D4334;
    color: white;
}

.stButton button[kind="tertiary"] {
    border: none;
    padding: 5px 2px;
}

.stButton button p,
.stLinkButton a p {
    font-size: 14px;
    font-weight: 500;
}

.stButton button:hover {
    border-color: #568573;
    color: #154F40;
}

.stButton button:focus-visible {
    outline: 3px solid #BD772B;
}

/* BRANDING */

.wordmark {
    display: flex;
    align-items: center;
    gap: 11px;
    margin: 0 0 24px;
}

.wordmark b {
    font: bold 31px Georgia, serif;
    letter-spacing: -1.2px;
    color: var(--pine);
}

.wordmark small {
    display: block;
    font-size: 12px;
    color: var(--muted);
}

.label,
.kicker {
    font: 600 11px/1.4 system-ui;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    color: #52695E;
}

.label {
    margin: 14px 0 0;
}

.kicker {
    color: var(--accent);
}

/* TOP BAR */

.bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
    padding-bottom: 15px;
    border-bottom: 1px solid var(--line);
    color: #436257;
    font-size: 13px;
}

.bar strong {
    color: var(--pine);
    font-size: 16px;
}

/* HERO */

.hero {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 15px;
    padding: 45px 0 28px;
}

.hero h1,
.title {
    font: normal clamp(34px,4vw,49px)/1.08 Georgia,serif;
    letter-spacing: -1.6px;
    color: #123F33;
    margin: 10px 0 16px;
    padding: 0;
}

.hero p {
    font: normal 16px/1.6 system-ui;
    color: var(--muted);
    margin: 0;
    max-width: 430px;
}

.hero svg {
    width: 36%;
    flex-shrink: 0;
}

.title {
    font-size: 34px;
    margin: 0 0 14px;
}

/* USER CHAT */

.userline {
    display: flex;
    justify-content: flex-end;
    margin: 20px 0 8px;
}

.userline span {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    background: #E7F0E9;
    color: #173E31;
    border-radius: 17px 17px 3px 17px;
    padding: 12px 18px;
    max-width: 80%;
    line-height: 1.55;
    font-size: 16px;
}

/* ASSISTANT CHAT */

.byline {
    color: var(--pine);
    font: 600 14px system-ui;
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 6px 0;
}

.byline svg {
    width: 24px;
    height: 24px;
}

.copy {
    font: normal 16px/1.65 system-ui, sans-serif;
    white-space: normal;
    overflow-wrap: anywhere;
    color: #263A33;
    max-width: 76ch;
    margin: 0;
    padding: 0;
}

.copy b {
    color: #153F33;
    font-weight: 600;
}

.copy .response-heading {
    font: 600 16px/1.5 system-ui, sans-serif;
    color: var(--pine);
    margin: 14px 0 4px;
}

.copy .response-heading:first-child {
    margin-top: 0;
    font-size: 21px;
    letter-spacing: -0.4px;
}

.copy .response-text {
    margin: 0 0 8px;
}

.copy .response-bullet {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    margin: 5px 0;
    line-height: 1.6;
}

.copy .bullet-dot {
    color: #247755;
    font-weight: 600;
    flex-shrink: 0;
    min-width: 1ch;
    font-variant-numeric: tabular-nums;
}

.copy .office {
    display: grid;
    grid-template-columns: 5em minmax(0, 1fr);
    gap: 10px;
    margin: 4px 0;
}

.copy > :last-child {
    margin-bottom: 0;
}

/* STREAMING */

.stream-status {
    font: 13px system-ui;
    color: #60766A;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 4px 0;
}

.stream-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #247755;
    animation: pulse 1.3s ease-in-out infinite;
}

@keyframes pulse {
    0%, 100% {
        opacity: 0.35;
    }

    50% {
        opacity: 1;
    }
}

.copy.streaming > :last-child > .content::after {
    display: inline-block;
    content: "";
    width: 2px;
    height: 1em;
    margin-right: -5px;
    margin-left: 3px;
    vertical-align: middle;
    background: #176849;
    animation: blink 0.8s step-end infinite;
}

@keyframes blink {
    50% {
        opacity: 0;
    }
}

@media (prefers-reduced-motion: reduce) {

    .stream-dot,
    .copy.streaming > :last-child > .content::after {
        animation: none;
    }

}

/* SUGGESTED QUESTIONS */

.st-key-examples button {
    justify-content: flex-start !important;
    text-align: left;
    border: 0;
    border-bottom: 1px solid var(--line);
    border-radius: 0;
    padding: 13px 0;
    background: transparent;
}

.st-key-examples button p {
    font-size: 16px;
    font-weight: 400;
}

.st-key-examples button > div,
.st-key-examples button > div > div {
    justify-content: flex-start !important;
    width: 100%;
}

.st-key-examples button:hover {
    background: #F4F6EF;
}

/* MOBILE LAYOUT */

@media(max-width:700px) {

    [data-testid="stMainBlockContainer"],
    [data-testid="stBottomBlockContainer"] {

        padding-left: 1rem;
        padding-right: 1rem;
    }

    .hero {
        padding: 20px 0 12px;
    }

    .hero svg {
        display: none;
    }

    .bar {
        font-size: 12px;
    }

    .userline span {
        max-width: 88%;
    }

}

</style>
""")
st.html(Path(__file__).parent / "ui_assets" / "guide.css")


# =========================================================
# THITTAM LOGO
# =========================================================

mark = """
<svg width="40" height="40"
viewBox="0 0 40 40" aria-hidden="true">

<rect width="40" height="40"
rx="11" fill="#125641"/>

<circle cx="20" cy="11"
r="4.6" fill="#EFB45F"/>

<path
d="M6 17Q25 18 32 30
M6 23Q18 23 24 33
M8 29L15 33
M34 17Q26 17 22 20
M34 23L29 25"
fill="none"
stroke="#F8F5E6"
stroke-width="2.3"
stroke-linecap="round"/>

</svg>
"""

mark = " ".join(mark.split())


# =========================================================
# AGRICULTURAL LANDSCAPE SVG
# =========================================================

fields = "".join(

    f'<path d="M{8+i*15} 161 '
    f'Q{25+i*12} 128 {157+i*3} 100"/>'

    for i in range(19)

)

land = f"""
<svg viewBox="0 0 300 182" aria-hidden="true">

<defs>
<clipPath id="hill">
<path d="M6 134Q135 55 294 125V159H6Z"/>
</clipPath>
</defs>

<circle cx="195" cy="62"
r="34" fill="#EDB568"/>

<path fill="#C4D6BF"
d="M10 111L66 79 82 83
126 54 194 96 245 75 292 111Z"/>

<path fill="#749D84"
d="M9 112L57 98 112 72
150 92 172 82 236 115Z"/>

<path fill="#306D55"
d="M7 116Q70 80 170 111
Q244 78 293 113V146H7Z"/>

<g clip-path="url(#hill)"
fill="none" stroke="#458169"
stroke-width="2">

<rect width="300" height="180"
fill="#E6EACB"/>

{fields}

</g>

<path
d="M6 119Q143 109 294 159H6Z"
fill="#135743"/>

<path
d="M6 127Q100 122 232 159
M6 137Q110 135 169 159
M6 148L100 159"
stroke="#9AB998"
stroke-width="2"
fill="none"/>

<g fill="#144839">

<path d="M54 110L57 54H59L60 110Z"/>

<path
d="M58 55Q30 38 24 66
Q36 55 58 55
Q35 57 41 79
Q47 64 58 55
Q71 64 71 78
Q83 59 58 55
Q78 47 89 63
Q83 36 58 55
Q71 35 78 37
Q61 27 58 55
Q53 32 35 35
Q52 43 58 55"/>

</g>

<path
d="M124 31q5 -2 9 4q4 -6 10 -5
M98 44q5 -2 8 3q3 -5 9 -4"
stroke="#265441"
fill="none"
stroke-width="1.7"/>

</svg>
"""

land = " ".join(land.split())


# =========================================================
# SOURCE VALIDATION
# =========================================================

def official(url):

    try:

        parsed = urlsplit(url)

        return (

            parsed.scheme == "https"

            and parsed.netloc == "www.tn.gov.in"

            and parsed.path == "/scheme_details.php"

            and bool(
                parse_qs(parsed.query).get("id")
            )

        )

    except (
        TypeError,
        ValueError,
        AttributeError
    ):

        return False


# =========================================================
# LOAD SCHEME DIRECTORY
# =========================================================

try:

    path = (
        Path(__file__).parent
        / "data"
        / "clean_schemes.json"
    )

    rows = json.loads(
        path.read_text(
            encoding="utf-8-sig"
        )
    )

    catalog = {

        row["scheme_name"]: row

        for row in rows

        if isinstance(row, dict)
        and row.get("scheme_name")

    }

except (
    OSError,
    ValueError,
    TypeError
):

    catalog = {}


# =========================================================
# CONVERSATION CONTROLS
# =========================================================

def reset():

    state.guide_history = []

    state.guide_memory.clear()

    state.recent = []

    state.pending = None

    state.picker = None
    state.answer_graphs = {}
    for key in list(state):
        if key.startswith(("raw_", "show_graph_", "graph_choice_")):
            del state[key]


def queue(question):

    state.pending = question


def pick():

    if state.picker:

        queue(
            "Explain " + state.picker
        )

        state.picker = None


# =========================================================
# SIDEBAR
# =========================================================

with st.sidebar:

    html(

        f'<div class="wordmark">{mark}'

        '<div>'

        '<b>Thittam</b>'

        '<small>திட்டம் · Tamil Nadu</small>'

        '</div>'

        '</div>'

    )

    st.button(

        "New conversation",

        icon=":material/add:",

        type="primary",

        on_click=reset,

        use_container_width=True

    )

    html(

        '<div class="label">'

        'Scheme directory'

        '</div>'

    )

    if catalog:

        st.selectbox(

            "Find a scheme",

            sorted(
                catalog,
                key=str.casefold
            ),

            index=None,

            placeholder=(
                f"Search {len(catalog)} schemes"
            ),

            key="picker",

            on_change=pick,

            label_visibility="collapsed"

        )

    else:

        st.caption(
            "Local directory unavailable. "
            "Check your cleaned scheme data."
        )

    active = (
        state.guide_memory.get_current_scheme()
    )

    if active:

        html(
            '<div class="label">'
            'Current scheme'
            '</div>'
        )

        html(f'<div class="current-scheme">{escape(active)}</div>')

    if any(
        name != active
        for name in state.recent
    ):

        html(
            '<div class="label">'
            'Recently viewed'
            '</div>'
        )

        for index, name in enumerate(
            state.recent
        ):

            if name == active:

                continue

            st.button(

                name,

                key=f"recent_{index}",

                type="tertiary",

                on_click=queue,

                args=("Explain " + name,),

                use_container_width=True

            )

    st.divider()

    diagnostics = st.toggle(

        "Show technical details",

        value=False

    )

    if diagnostics:

        st.caption(
            "Streaming enabled"
            if STREAMING_ENABLED
            else "Standard response mode"
        )

    html('<div class="notice"><strong>Independent educational prototype</strong>'
         'Thittam is not an official government service. Confirm eligibility and current scheme terms '
         'with the department before applying.</div>')

# =========================================================
# TOP NAVIGATION
# =========================================================

html(

    '<div class="bar">'

    '<strong>Thittam · Scheme guide</strong>'

    '<span>Tamil Nadu</span>'

    '</div>'

)


# =========================================================
# SAFE RESPONSE FORMATTING
# =========================================================

def inline_text(text):
    """Escape untrusted text before adding the supported emphasis tags."""
    safe = escape(text)
    safe = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", safe)
    return re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", safe)


def contact_rows(line):
    """Split only complete office sequences. Leave other instructions intact."""
    intro = re.match(r"(?i)(?:the )?application is to be submitted to:\s*", line)
    if not intro:
        return None

    parts = re.split(
        r"\s+at the (Village|Block|District) Level\b",
        line[intro.end():], flags=re.I
    )
    if len(parts) < 3 or parts[-1].strip(" ."):
        return None

    rows = [f'<div class="response-text"><span class="content">{escape(intro[0].strip())}</span></div>']
    for officer, level in zip(parts[::2], parts[1::2]):
        rows.append(
            f'<div class="office"><b>{escape(level)}</b>'
            f'<span class="content">{inline_text(officer.strip())}</span></div>'
        )
    return "".join(rows)


def format_answer(text):
    blocks = []
    indents = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue

        bullet = re.match(r"^([-*•]|\d+[.)])\s+(.+)$", line)
        if bullet:
            indent = len(raw.expandtabs(4)) - len(raw.expandtabs(4).lstrip())
            while indents and indent < indents[-1]:
                indents.pop()
            if not indents or indent > indents[-1]:
                indents.append(indent)
            offset = min(len(indents) - 1, 4) * 18
            marker = "•" if bullet[1] in "-*•" else bullet[1]
            blocks.append(
                f'<div class="response-bullet" style="padding-inline-start:{offset}px">'
                f'<span class="bullet-dot">{escape(marker)}</span>'
                f'<span class="content">{inline_text(bullet[2])}</span></div>'
            )
            continue

        indents.clear()
        heading = re.fullmatch(r"\*\*([^*]+)\*\*", line)
        markdown = re.match(r"^#{1,6}\s+(.+)$", line)
        if heading or markdown:
            title = heading[1] if heading else markdown[1]
            blocks.append(
                '<div class="response-heading">'
                f'<span class="content">{inline_text(title)}</span></div>'
            )
        else:
            blocks.append(
                contact_rows(line) or
                f'<div class="response-text"><span class="content">{inline_text(line)}</span></div>'
            )

    return "".join(blocks)


def answer_body(text):
    text = re.sub(r"(?m)^\*\*Funding\*\*$", "**Financial assistance**", text)
    text = re.sub(r"(?m)^\*\*Preference given to\*\*$", "**Preferred groups**", text)
    text = re.sub(r"(?<!\d)\. (?=(?:Preference will be given|Subject to availability|Applications must)\b)", ".\n", text)
    # Fold only a complete, explicitly labelled place list. Leave the restriction,
    # percentages and subsequent sentences visible outside the disclosure.
    places = re.search(r"(?i)\bdistricts of (?P<names>(?:[A-Za-z ]+, ){7,}[A-Za-z ]+)\.", text)
    if places:
        start, end = places.span("names")
        prefix = format_answer(text[:start].rstrip())
        suffix = format_answer(text[end + 1:])
        names = escape(places["names"])
        st.html(f'<div class="copy">{prefix}<details class="places">'
                f'<summary>View all districts</summary><p>{names}.</p></details>{suffix}</div>')
    else:
        st.html(f'<div class="copy">{format_answer(text)}</div>')


# =========================================================
# RENDER COMPLETED RESPONSE
# =========================================================

def render(question, result, index):

    html(

        '<div class="userline">'

        f'<span>{escape(question)}</span>'

        '</div>'

    )

    html(
        f'<div class="byline">{mark} Thittam</div>'
    )

    sources = [

        source

        for source in result.get("sources", [])

        if official(
            source.get("url", "")
        )

    ]

    source = (

        sources[0]

        if len(sources) == 1

        else {}

    )

    text = result.get("answer") or "No answer available."
    intent = result.get("intent")
    if result.get("status") == "success" and intent == "all_districts" and len(text.splitlines()) > 10:
        intro, _, districts = text.partition("\n")
        answer_body(intro)
        with st.expander("View all districts"):
            answer_body(districts)
    else:
        if result.get("status") == "success" and intent in ("funding", "eligibility", "application"):
            title = {"funding": "Financial assistance", "eligibility": "Eligibility",
                     "application": "Application procedure"}[intent]
            if not re.search(r"(?im)^\*\*(?:funding|financial assistance|eligibility|application procedure)\*\*$", text):
                heading, sep, body = text.partition("\n")
                label = f"**{title}**\n\n"
                text = (heading + "\n\n" + label + body if sep and heading.startswith("**")
                        else label + text)
        answer_body(text)

    # Official sources

    if source:

        st.link_button(

            "View official scheme record ↗",

            source["url"]

        )

    elif sources:

        with st.expander(

            f"Official records ({len(sources)})"

        ):

            for item in sources:

                st.link_button(

                    item["scheme"] + " ↗",

                    item["url"]

                )

    if diagnostics:
        details(result, sources, index, catalog)

    # Retry failed responses

    if result.get("status") == "error":

        st.button(

            "Try again",

            key=f"retry_{index}",

            on_click=queue,

            args=(question,)

        )


# =========================================================
# CHAT INPUT
# =========================================================

entry = st.chat_input(

    "Ask about a scheme…",

    max_chars=500

)

question = entry or state.pending


# =========================================================
# WELCOME SCREEN
# =========================================================

if not state.guide_history and not question:

    html(

        '<div class="hero">'

        '<div>'

        '<div class="kicker">'

        'Tamil Nadu scheme directory'

        '</div>'

        '<h1>'

        'Discover schemes that fit your needs.'

        '</h1>'

        '<p>'

        'Explore Tamil Nadu government schemes, eligibility, financial assistance and application procedures.'

        '</p>'

        '</div>'

        f'{land}'

        '</div>'

    )

    html(

        '<div class="label">'

        'Start with a question'

        '</div>'

    )

    sample_questions = [
        ("Explain Training to Farmers", "menu_book"),
        ("Who is eligible for Production of Foundation and Certified Seeds?", "group"),
        ("What schemes are available in Coimbatore?", "location_on"),
        ("What is the subsidy for Farmers Training?", "payments"),
        ("How do I apply for Training to Farmers?", "assignment"),
    ]

    with st.container(key="examples"):

        for prompt, icon in sample_questions:

            st.button(

                prompt,

                icon=f":material/{icon}:",

                on_click=queue,

                args=(prompt,),

                use_container_width=True

            )


# =========================================================
# CHAT HISTORY
# =========================================================

for index, (previous_question, previous_result) in enumerate(
    state.guide_history
):

    render(

        previous_question,

        previous_result,

        index

    )


# =========================================================
# FOLLOW-UP ACTIONS
# =========================================================

if active and not question:

    followup_questions = [

        (
            "Eligibility",
            "Who is eligible for it?"
        ),

        (
            "Funding",
            "How much is the subsidy?"
        ),

        (
            "How to apply",
            "How can I apply?"
        )

    ]

    with st.container(horizontal=True):

        last = state.guide_history[-1][1] if state.guide_history else {}
        for label, prompt in followup_questions:
            if last.get("status") == "success" and last.get("intent") == {
                "Eligibility": "eligibility", "Funding": "funding", "How to apply": "application"
            }[label]:
                continue

            st.button(

                label,

                on_click=queue,

                args=(prompt,)

            )


# =========================================================
# PROCESS NEW QUESTION
# =========================================================

if question:

    state.pending = None

    # -----------------------------------------------------
    # REAL-TIME STREAMING MODE
    # -----------------------------------------------------

    if STREAMING_ENABLED:

        from stream_client import request_stream

        html(

            '<div class="userline">'

            f'<span>{escape(question)}</span>'

            '</div>'

        )

        html(
            f'<div class="byline">{mark} Thittam</div>'
        )

        live_status = st.empty()

        live_answer = st.empty()

        # -------------------------------------------------
        # LIVE TOOL STATUS
        # -------------------------------------------------

        def display_status(message):

            safe_message = escape(str(message))

            live_status.html(

                '<div class="stream-status">'

                '<span class="stream-dot"></span>'

                f'<span>{safe_message}</span>'

                '</div>'

            )

        # -------------------------------------------------
        # LIVE TOKEN RENDERING
        # -------------------------------------------------

        def display_draft(text):

            now = time.monotonic()

            # Limit rendering to approximately 28 FPS.

            if now - display_draft.last >= 0.035:

                safe_text = format_answer(text)

                # Attach the cursor to the last content span, including list rows.
                live_answer.html(
                    f'<div class="copy streaming">{safe_text}</div>'
                )

                display_draft.last = now

        display_draft.last = 0

        display_status("Connecting to scheme records…")

        try:

            result = request_stream(

                question,

                state.guide_memory,

                display_draft,

                display_status

            )

        except Exception as error:

            print(

                "Streaming failed:",

                type(error).__name__

            )

            result = {

                "status": "error",

                "answer": (
                    "The response was interrupted. "
                    "Please try again."
                ),

                "sources": []

            }

        # Replace the draft before the history rerun, without a blank frame.
        live_answer.html(
            f'<div class="copy">{format_answer(result.get("answer"))}</div>'
        )
        live_status.empty()

    # -----------------------------------------------------
    # ORIGINAL NON-STREAMING MODE
    # -----------------------------------------------------

    else:

        with st.spinner(
            "Checking scheme records…"
        ):

            try:

                with observe() as finish:
                    result = finish(ask_with_memory(question, state.guide_memory))

            except ProviderError as error:
                result = {"status": "error", "answer": str(error), "sources": []}

            except RateLimitError as error:

                response = getattr(
                    error,
                    "response",
                    None
                )

                headers = getattr(
                    response,
                    "headers",
                    {}
                )

                delay = headers.get(
                    "retry-after",
                    ""
                )

                if str(delay).isdigit():

                    minutes = (
                        int(delay) + 59
                    ) // 60

                    hint = (
                        f" Try again in about "
                        f"{minutes} minutes."
                    )

                else:

                    hint = " Please try again later."

                result = {

                    "status": "error",

                    "answer": (
                        "The language service has reached "
                        "its usage limit."
                        + hint
                    ),

                    "sources": []

                }

            except Exception as error:

                print(

                    "Scheme lookup failed:",

                    type(error).__name__

                )

                result = {

                    "status": "error",

                    "answer": (
                        "We couldn't load the scheme records. "
                        "Check the connection and try again."
                    ),

                    "sources": []

                }

    # -----------------------------------------------------
    # RECENTLY VIEWED SCHEMES
    # -----------------------------------------------------

    if result.get("status") == "success":

        name = (
            state.guide_memory.get_current_scheme()
        )

        if name:

            state.recent = [

                name

            ] + [

                previous_name

                for previous_name in state.recent

                if previous_name != name

            ][:3]

    # -----------------------------------------------------
    # SAVE CHAT HISTORY
    # -----------------------------------------------------

    state.guide_history.append(

        (
            question,
            result
        )

    )

    st.rerun()
