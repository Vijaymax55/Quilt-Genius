"""Every user-facing string in one catalogue (English only). Templates and modules read from here,
so copy can be revised without touching code. `{pet}` is replaced with the learner's companion name.
Copy is identical across species and arms: only the pet's name is substituted.
"""
from __future__ import annotations

S = {
    # assistance panel framing, by tier (never a number, never the word "tier")
    "help.lead.1": "A small hint",
    "help.lead.2": "What it's asking, and where to start",
    "help.lead.3": "The answer, in words",
    "help.framing": "Ask {pet} anything about this question. Ask again and {pet} will explain more.",
    "tier.1": "{pet} is walking you through a full example.",
    "tier.2": "{pet} is showing an example with a few steps left for you.",
    "tier.3": "{pet} is giving hints along the way.",
    "tier.4": "{pet} is only asking questions.",
    "tier.5": "{pet} is staying quiet on this one. The Python docs are open to you.",
    "panel.disabled": "{pet} sits this one out. Assessment questions are yours alone.",
    "panel.no_more_hints": "That's every hint {pet} has for this one. Try the question below, or run your code and read what comes back.",
    "panel.check_question": "{pet} asks:",
    "panel.question_right": "Yes, that's it. Hold on to that and look at the question again.",
    "panel.question_wrong": "Not quite. Look at the code once more; the answer is in there.",
    "panel.chat_cap": "{pet} has said all it usefully can on this question for now. Give it a go with what you have.",
    "panel.typing_note": "You type all the code. {pet} explains, asks and points; it never writes it for you.",
    "panel.docs": "Python documentation",

    # pet reactions (pure state machine, authored)
    "pet.pleased": ["Nice. That's right.", "Correct. Good reading.", "Yes. Well worked."],
    "pet.proud.streak": "That topic is yours. Another patch for your quilt.",
    "pet.proud.module": "Module done. That's real ground covered.",
    "pet.proud.gate": "You passed that on your own. That's the bit that counts.",
    "pet.concerned": "Not this time. Here's where to look.",
    "pet.resting": "{pet} is resting. Pick up whenever you're ready.",
    "pet.idle": "",
    "pet.thinking": "{pet} is thinking...",
    "pet.meet": "Hi. I'm {pet}. I'll be next to you while you work. Whenever you're stuck, just ask me: I'll explain until it clicks. You'll do the typing.",

    # feedback (never "incorrect" alone)
    "fb.correct": "Correct.",
    "fb.predict.wrong": "Your prediction differs from what Python prints. Compare line by line: the first line that differs is where to look.",
    "fb.trace.wrong": "{n} of {total} values differ. Re-run the lines by hand, writing each variable down after every line.",
    "fb.code.wrong": "{passed} of {total} checks pass. Read the first failing check: it says what was expected and what your code produced.",
    "fb.code.error": "Your code stopped with {etype} on line {line}. Read the last line of the message first.",
    "fb.defect.line": "That isn't the line that fails. Find the line number in the traceback and read that line.",
    "fb.defect.reason": "Right line. Your reason needs to say what is wrong there and why it breaks.",
    "fb.explain.wrong": "Your explanation describes parts of the code. Say what the code is for as a whole, and how the parts get it there.",
    "fb.choose.wrong": "Think about what the task needs to do with the data most often.",
    "fb.choose.reason": "Good choice. Your reason should say why it fits this task.",
    "fb.review.wrong": "Look again at each version's output for an edge case.",
    "fb.spec.wrong": "The code produced from your specification fails {failed} check(s). What did your spec leave unsaid?",

    # flow
    "warmup.intro": "Warm-up: a quick look back at something you learned a while ago. Coins attached.",
    "gate.intro": "Checkpoint for {module}. One question, on your own: no hints, no skip. Passing opens the next module.",
    "gate.fail": "Not yet. You'll do a few more on {topic}, then try the checkpoint again.",
    "comprehension.intro": "In your own words. {pet} sits this one out.",
    "module.done": "Module complete. What you can do now that you couldn't before: {objective}",
    "module.no_content": "The questions for {module} are still being written. Your progress so far is saved.",
    "skip.confirm": "Skip this question for {cost} coins? It counts toward the module but never as correct.",
    "skip.short": "You need {cost} coins to skip.",
}


def t(key: str, pet: str = "", **kw) -> str:
    v = S[key]
    if isinstance(v, list):
        v = v[kw.pop("variant", 0) % len(v)]
    return v.format(pet=pet or "Your companion", **kw)
