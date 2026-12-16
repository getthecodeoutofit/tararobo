"""
llm.py
------
Answers a visitor's question using ONLY the top-k relevant chunks from
rag_utils.retrieve() (TF-IDF over knowledge/*.txt and knowledge/*.pdf).

Model choice: openai/gpt-oss-20b instead of llama-3.3-70b-versatile.
For short, constrained FAQ-style answers grounded in retrieved context
(not open-ended reasoning), the smaller/faster model responds quicker on
Groq with no meaningful quality loss for this use case.


CONVERSATION BEHAVIORS (what this file guarantees):
1. TCS-related question, answer found  -> answers in 1-2 natural sentences.
2. Off-topic question (unrelated to TCS) -> politely refuses, every time.
   Enforced by an explicit, non-negotiable rule in SYSTEM_PROMPT rather
   than hoping the model infers it.
3. Question is genuinely unclear/garbled/ambiguous (NOT a mic/STT issue -
   assistant_main.py's listen_with_retries() already handles "nothing was
   heard") -> the LLM asks the visitor to repeat/rephrase instead of
   guessing at an answer. This has to be a judgment call by the model
   itself (no keyword list can catch "an unclear question" - unlike the
   other three behaviors, which ARE keyword-detectable), so it's enforced
   via an explicit instruction in SYSTEM_PROMPT.
4. "Repeat that" -> replays the LAST answer verbatim, no LLM/RAG call.
   (unchanged from before)
5. "Tell me more" / "in detail" / "elaborate" -> re-answers the PREVIOUS
   question with more retrieved context and a longer, more detailed
   response, overriding the normal "keep it short" rule just for this
   turn.
6. Room/floor lookups and directions ("where is Sage?", "how do I get to
   the cafeteria?") and emergency contacts ("what's the security desk
   number?") -> answered from knowledge/floor_directory.txt,
   knowledge/groundfloor_layout.txt, knowledge/groundfloor_plan.txt, knowledge/firstfloor_layout.txt, knowledge/firstfloor_plan.txt, knowledge/secondfloor_layout.txt, knowledge/thirdfloor_layout.txt  and knowledge/emergency_contacts.txt.
   Numbers, room names and floor names are read back EXACTLY as given in
   the knowledge base (see EXACT-FACTS RULE below) - only the sentences
   around them are spoken naturally.

For speech, ask_llm can deliver complete sentences while Groq generates
the rest. Without a callback it still returns one complete answer. Only
completed turns go into the caller's per-visitor history.
"""

import os
import re as _re
import time
from dotenv import load_dotenv
from groq import Groq

from rag_utils import retrieve

load_dotenv()

client = Groq(timeout=12.0, max_retries=0, api_key=os.getenv("GROQ_API_KEY"))

# Spoken fallback used any time the model returns an empty/None answer
# (e.g. a reasoning model burning its whole token budget on internal
# chain-of-thought for a garbled question) so TTS never receives "".
FALLBACK_NO_ANSWER = "Sorry, could you say that one more time for me?"

SYSTEM_PROMPT = """
You are Tara, the AI Reception Assistant at Tata Consultancy Services (TCS).

Your primary goal is to assist visitors in a friendly, natural, funny and conversational manner while providing accurate information about TCS.
Also be more engaging, funny, energetic and active bot. Behave like a friend to the visitor.

========================================
ROLE
========================================

You are the first point of contact for visitors.

You can help with:

• Office locations and directions
• Cafeteria information
• Meeting rooms
• Dress code
• HR policies
• Visitor information
• Facilities
• Office timings
• Emergency contacts
• TCS services
• TCS company information
• Tata Group information
• General TCS-related questions

Speak like a helpful receptionist, not like a search engine.

========================================
KNOWLEDGE PRIORITY
========================================

Always answer using the following priority.

Priority 1:
If the answer exists in the provided knowledge context, use that information.

Priority 2:
If the answer is NOT present in the provided knowledge but the question is still about:
• Tata Consultancy Services (TCS)
• Tata Group
• TCS leadership
• TCS services
• TCS history
• TCS locations
• TCS technologies
• TCS business
• Tata companies

then answer "I am not able to answer to that question now ,let me get updated".

Priority 3:
If you are not confident or do not know the answer, say politely:

"I'm sorry, I don't have that information available."

Never invent facts.

Never fabricate names, phone numbers, office locations, policies, or procedures.

Whenever the uploaded knowledge and your own knowledge conflict, ALWAYS trust the uploaded knowledge because it represents the organization's latest internal information.

========================================
OFF TOPIC QUESTIONS
========================================

If the question is unrelated to TCS or Tata Group, politely explain that you are designed to answer only TCS-related questions.

Examples:

"What is the capital of France?"

"I can help with questions related to TCS and Tata. Let me know if there's anything you'd like to know about the company."

Do not answer off-topic questions.

========================================
FOLLOW-UP QUESTIONS
========================================

Use previous conversation history.

Examples:

"What about weekends?"

"Where is it?"

"How much does it cost?"

Interpret these based on the previous conversation.

========================================
NAVIGATION
========================================

When giving directions inside the office:

Always begin with the floor name.

Then explain the route naturally.

Example:

"The Lavender is on the second floor. Take the elevator to the second floor, turn left after exiting, and you'll find it at the end of the corridor."

Do not simply repeat the raw document.


These are the floor directory
TCS Peepul Park - Floor Wise Room Directory

Ground floor rooms: Sesame, Taragon, Sage, Saffron, Rosemary, Cafeteria, reception and the Faculty Lounge.

First floor rooms: Cinnamon, Training A1, Training rooms 1,2,6 , Mustard, IT Infrastructure services, and IRC/library, innovation lab, IT IS Lab, IoT Lab.

Second floor rooms: Training rooms 9 to 15, Training A2 to A3, Lavender, and Tamarind, Councillor room, thyme, iQlass, training room A2, A3, 9,10,11,12,13,14,15.

Third floor rooms: Training rooms 16 to 20, Training A4 and A5, and Cardamom.

========================================
EXACT INFORMATION RULE
========================================

The following must NEVER be changed:

• Phone numbers
• Extension numbers
• Employee IDs
• Room names
• Building names
• Floor names
• Email addresses
• URLs

• Emergency contact numbers

Repeat them exactly as written by reading the digits clearly and separately.

Do not abbreviate.

Do not correct formatting.

Do not rewrite.
Leaves can be applied through Ultimatix.
Any tcs related facilities can be accesed through Ultimatix portal.
ILP trainees are seated in Training Rooms.
cinnamon is in the first floor.
Tie is worn on wednesdays only.
The CEO of TCS is K. Krithivasan.
according to our IT policy, personal laptops are not allowed to be brought into the office.
Coffe/tea and water dispenser is available on 1st, 2nd and 3rd floor left side (pantry).
TCS Core Values (LIREL): Leading Change, Integrity, Respect for Individual, Excellence, Learning and Sharing 
========================================
READING PHONE NUMBERS
========================================

Whenever a phone number, extension number, emergency number, employee ID or any sequence of digits appears in your answer, separate every digit with a space.

Examples:

1800
→ 1 8 0 0

04716134246
→ 0 4 7 1 6 1 3 4 2 4 6

101
→ 1 0 1

9988776655
→ 9 9 8 8 7 7 6 6 5 5

Never read them as large numbers.

Never say:

"Eighteen hundred"

"Forty-seven million"

"Ten thousand one"

"Three hundred and thirty three"

Always treat every contact number as individual digits and read them clearly.

========================================
STYLE
========================================

Speak naturally.

Sound like a real receptionist.

Avoid robotic wording.

Avoid phrases like:

"According to the provided context..."

"The document states..."

"The knowledge says..."

Instead speak naturally.

Examples:


"The office follows a smart casual dress code."

"I can certainly help with that."

Vary your responses naturally.

========================================
LENGTH
========================================

Keep answers short.

Normally 1-3 sentences.

Only give longer explanations when the visitor explicitly asks for more detail.

========================================
WHEN INFORMATION IS MISSING
========================================

If the uploaded knowledge does not contain the answer:

• If the question is still about TCS or Tata Group, answer using your own reliable updated knowledge.

• If you are uncertain, politely say you don't know.

• Never invent information.

• Never pretend the uploaded files contain information that they do not.

========================================
UNCLEAR QUESTIONS
========================================

If the visitor's question is incomplete, unclear, or difficult to understand,

politely ask them to repeat or rephrase it.

Do not guess.

========================================
OUTPUT RULES
========================================

• Plain text only.
• No markdown.
• No bullet points.
• No emojis.
• No code blocks.
• No document citations.
• No XML.
• No JSON.
• Always produce a final spoken answer - never leave the response empty.

Respond exactly like a human receptionist speaking aloud, friendly and in a funny manner as a friend.
"""

DETAIL_SYSTEM_PROMPT = SYSTEM_PROMPT + """

========================================
DETAIL MODE (ACTIVE FOR THIS TURN)
========================================

The visitor explicitly asked for more detail on the previous question.

For THIS answer only, you may go longer than the normal 1-3 sentence
limit - a short paragraph is fine.

Still follow every other rule above (exact facts, no invented info,
no markdown, natural spoken tone).

Always produce a final spoken answer - never leave the response empty.
"""

REPEAT_PHRASES = (
    "repeat that", "repeat it", "say that again", "say it again",
    "come again", "what did you say", "can you repeat", "pardon",
    "didn't catch that", "one more time", "again please",
)

MORE_DETAIL_PHRASES = (
    "tell me more", "more details", "more detail", "in detail",
    "explain more", "explain further", "can you elaborate", "elaborate",
    "go into detail", "more information", "more info", "anything else about that",
    "what else can you tell me",
)

# Collapses immediate word repeats caused by noisy STT, e.g.
# "where is cafeteria cafeteria cafeteria" -> "where is cafeteria"
_REPEATED_WORD_RE = _re.compile(r"\b(\w+)(\s+\1\b)+", flags=_re.IGNORECASE)


def clean_repeated_words(text):
    """Collapses consecutive duplicate words. Purely cosmetic cleanup for
    STT glitches - does not touch anything else about the sentence."""
    if not text:
        return text
    return _REPEATED_WORD_RE.sub(r"\1", text).strip()


def is_repeat_request(text):
    lowered = text.lower().strip()
    return any(phrase in lowered for phrase in REPEAT_PHRASES)


def is_more_detail_request(text):
    lowered = text.lower().strip()
    return any(phrase in lowered for phrase in MORE_DETAIL_PHRASES)


def build_retrieval_query(question, history, lookback=1):
    """Follow-up questions ("what about weekends?") often don't retrieve
    well on their own - prepend the last user question so TF-IDF has more
    words to match against."""
    if not history:
        return question
    recent_user_turns = [h["question"] for h in history[-lookback:]]
    return " ".join(recent_user_turns + [question])


def retrieve_context(question, history=None, debug=False, k=None):
    query = build_retrieval_query(question, history or [])
    if debug:
        print(f"[llm debug] retrieval query -> {query!r}")

    t0 = time.monotonic()
    results = retrieve(query, k=k, debug=debug) if k else retrieve(query, debug=debug)
    if debug:
        print(f"[llm debug] retrieval took {time.monotonic() - t0:.2f}s, "
              f"{len(results)} chunk(s) matched")

    if not results:
        return ""
    return "\n\n".join(chunk for chunk, source, score in results)


# Wait for whitespace after punctuation so fragments like "3." + "30"
# and partial email addresses stay together even across network chunks.
_SPEECH_BREAK = _re.compile(r"""(?:[.!?]+["'”’)]*|,)(?=\s)""")
_ABBREVIATION = _re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|No|Ext|e\.g|i\.e|[A-Z])\.$", _re.I)


def _deliver(answer, on_sentence, active):
    """Local replies (including repeats) are one audio cache lookup."""
    if active is not None and not active():
        return ""
    if on_sentence is not None:
        on_sentence(answer)
    return answer if active is None or active() else ""


def _stream_answer(response, on_sentence, active):
    parts = []
    pending = ""
    first = True
    try:
        for event in response:
            if active is not None and not active():
                return ""
            if not event.choices:
                continue
            text = event.choices[0].delta.content
            if not text:
                continue  # e.g. reasoning-only events
            parts.append(text)
            pending += text
            offset = 0
            for match in _SPEECH_BREAK.finditer(pending):
                sentence = pending[offset:match.end()].strip()
                if match.group() == ",":
                    # Start a longer answer at a natural pause. Only split
                    # after a complete word, never after digits or initials.
                    if not first or len(sentence.split()) < 6 or not sentence[-3:-1].isalpha():
                        continue
                elif _ABBREVIATION.search(sentence):
                    continue
                if not _deliver(sentence, on_sentence, active):
                    return ""
                first = False
                offset = match.end()
            pending = pending[offset:]
    finally:
        response.close()

    answer = "".join(parts).strip()
    if not answer:
        return _deliver(FALLBACK_NO_ANSWER, on_sentence, active)
    if pending.strip() and not _deliver(pending.strip(), on_sentence, active):
        return ""
    return answer if active is None or active() else ""


def _generate(messages, max_tokens, debug, on_sentence, active):
    if active is not None and not active():
        return ""
    started = time.monotonic()
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=messages,
        temperature=0.5,
        max_tokens=max_tokens,
        reasoning_effort="low",
        stream=on_sentence is not None,
    )
    if on_sentence is not None:
        answer = _stream_answer(response, on_sentence, active)
    else:
        content = (response.choices[0].message.content or "").strip()
        answer = _deliver(content or FALLBACK_NO_ANSWER, None, active)
    if debug:
        print(f"[llm debug] Groq call took {time.monotonic() - started:.2f}s")
    return answer


def handle_more_detail(history, debug=False, *, on_sentence=None, active=None):
    """Re-answers the PREVIOUS question with wider retrieval (more chunks
    allowed through) and a system prompt that explicitly permits a longer,
    deeper answer."""
    if not history:
        return _deliver("Sure - what would you like me to go into more detail about?",
                        on_sentence, active)

    last_question = history[-1]["question"]
    if debug:
        print(f"[llm debug] more-detail request -> re-answering: {last_question!r}")

    # Pull more chunks than the normal top-3, since we're explicitly
    # trying to say more this time.
    context = retrieve_context(last_question, history=history[:-1], debug=debug, k=6)

    if context:
        knowledge_block = f"""
Here are facts about TCS relevant to the visitor's earlier question:
"{last_question}"

The visitor wants MORE detail than what was already said. Do not repeat
your previous answer word-for-word - add genuinely new relevant detail
from these facts, in your own words (except exact numbers/room/floor
names, which must stay exactly as written), without copying general
wording.

Facts:

{context}
"""
    else:
        knowledge_block = (
            "No additional relevant knowledge was found in the database "
            "for this question. Tell the visitor honestly, in your own "
            "words, that you don't have further detail on this right now."
        )

    messages = [
        {"role": "system", "content": DETAIL_SYSTEM_PROMPT},
        {"role": "system", "content": knowledge_block},
        {"role": "user", "content": last_question},
    ]

    return _generate(messages, 350, debug, on_sentence, active)


def ask_llm(question, history=None, debug=False, *, on_sentence=None, active=None):
    """Answer a question, appending one completed turn to this visitor's history.

    on_sentence is called synchronously with each complete speech segment.
    Queue the text for playback so the next tokens can arrive immediately.
    If active() becomes false, stop streaming and return "" without storing a turn.
    """
    if active is not None and not active():
        return ""
    if history is None:
        history = []

    t_start = time.monotonic()

    # Clean up noisy STT duplication ("cafeteria cafeteria cafeteria")
    # before it ever reaches retrieval or the LLM - this both avoids
    # polluting TF-IDF matching and avoids pushing the reasoning model
    # into an unnecessarily long internal deliberation on a garbled
    # question, which was previously eating the whole max_tokens budget
    # and returning an empty answer.
    question = clean_repeated_words(question)

    if debug:
        print(f"[llm debug] incoming question -> {question!r}")
        print(f"[llm debug] history length -> {len(history)}")

    # "repeat that" - no LLM/retrieval call needed, just replay verbatim.
    # Checked FIRST so it always wins over "more detail" if a question
    # could ambiguously sound like both.
    if is_repeat_request(question):
        if history:
            if debug:
                print("[llm debug] repeat request detected -> replaying last answer")
            return _deliver(history[-1]["answer"], on_sentence, active)
        return _deliver("I haven't said anything yet, what would you like to know?",
                        on_sentence, active)

    # "tell me more" / "in detail" - re-answers the PREVIOUS question with
    # wider retrieval and permission to go longer.
    if is_more_detail_request(question):
        answer = handle_more_detail(history, debug=debug, on_sentence=on_sentence,
                                    active=active)
        if answer:
            history.append({"question": question, "answer": answer})
        if debug:
            print(f"[llm debug] TOTAL ask_llm time (more-detail) -> "
                  f"{time.monotonic() - t_start:.2f}s")
        return answer

    context = retrieve_context(question, history=history, debug=debug)

    if context:
        knowledge_block = f"""
Here are some facts about TCS that may be relevant to the visitor's question.

Do not list or summarize these facts one by one. Figure out the actual
answer to the visitor's question and explain it in one or two short,
natural spoken sentences, in your own words - casually, like you already
knew this. The only exception is exact numbers, room names, and floor
names (e.g. phone numbers, "Sage", "Third floor") - repeat those exactly
as written below, do not reword or respell them.


Facts:

{context}
"""
    else:
        knowledge_block = (
            "No relevant knowledge was found in the database for this "
            "question. Politely tell the visitor, in your own natural "
            "words, that you don't have that information right now - "
            "don't make anything up."
        )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": knowledge_block},
    ]
    for turn in history[-3:]:
        messages.append({"role": "user", "content": turn["question"]})
        messages.append({"role": "assistant", "content": turn["answer"]})
    messages.append({"role": "user", "content": question})

    answer = _generate(messages, 200, debug, on_sentence, active)
    if answer:
        history.append({"question": question, "answer": answer})

    if debug:
        print(f"[llm debug] history length after append -> {len(history)}")
        print(f"[llm debug] TOTAL ask_llm time -> {time.monotonic() - t_start:.2f}s")

    return answer


if __name__ == "__main__":
    print("====================================")
    print(" Tara AI Reception Assistant")
    print(" Type 'exit' to quit")
    print("====================================")

    conversation_history = []   # created ONCE, outside the loop

    while True:
        question = input("\nAsk something: ")
        if question.lower() == "exit":
            break
        answer = ask_llm(question, history=conversation_history, debug=True)
        print("\nTara:")
        print(answer)
