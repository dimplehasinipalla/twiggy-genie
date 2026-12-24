"""Genie's ordering rules, enforced in code around the model's tool calls.

The MCP server already refuses unsafe dishes and orders without a confirmation id.
These checks add the conversational half that only the chat knows about:

1. place_order only runs if the user's *current* message is a clear yes, and the
   preview it refers to was shown in an *earlier* turn. The model can't preview
   and place in one breath, and can't treat "show me the cart" as consent.
2. Above Rs 2,000, the user must say yes twice, in two separate messages, before
   Genie may send confirm_high_value=true. The server adds its own two stages on top
   (see services/orders.py), so other MCP clients are held to the same rule.

If the model tries anything else, the call is not executed; the model gets an
error explaining what to do instead (show the preview, or ask again).
"""

import re
from dataclasses import dataclass, field

# Consent must be the *whole* message. "Yes", "haan ji", "ok, go ahead please" are consent;
# "Yes, make it two", "Okay, remove the dessert", "Sure, show me cheaper options" and
# "Perfect, what is the delivery time?" are not: they start like a yes but ask for something else.
_CONSENT_PHRASES = [
    # English
    "yes",
    "yeah",
    "yep",
    "yup",
    "ya",
    "yea",
    "yess",
    "yesss",
    "ok",
    "okay",
    "okk",
    "okey",
    "k",
    "sure",
    "confirm",
    "confirmed",
    "i confirm",
    "go ahead",
    "do it",
    "proceed",
    "place it",
    "place the order",
    "place my order",
    "place order",
    "order it",
    "book it",
    "sounds good",
    "looks good",
    "perfect",
    "correct",
    "right",
    "thats right",
    "thats correct",
    "thats fine",
    "fine",
    "done",
    "lets go",
    "go for it",
    "absolutely",
    "definitely",
    "of course",
    # Hinglish (roman script)
    "haan",
    "han",
    "haa",
    "ha",
    "hanji",
    "haanji",
    "ji",
    "ji haan",
    "theek hai",
    "thik hai",
    "thik h",
    "kar do",
    "kardo",
    "karo",
    "order kar do",
    "order karo",
    "chalega",
    "chalo",
    "bilkul",
    "pakka",
    # Hindi (Devanagari, e.g. from voice input)
    "हाँ",
    "हां",
    "हा",
    "जी",
    "जी हाँ",
    "जी हां",
    "ठीक है",
    "कर दो",
    "करो",
    "ऑर्डर कर दो",
    "बिल्कुल",
]
# Words that may surround a yes without changing its meaning.
_FILLER = {
    "please",
    "pls",
    "plz",
    "thanks",
    "thank",
    "you",
    "thankyou",
    "ty",
    "sir",
    "bhai",
    "genie",
    "so",
    "then",
    "now",
    "just",
    "yes",
    "ji",
    "na",
    "abhi",
    "please.",
    "धन्यवाद",
}

_PHRASES = sorted((tuple(p.split()) for p in _CONSENT_PHRASES), key=len, reverse=True)
_WORD = re.compile(r"[a-z0-9\u0900-\u097F]+")

CART_CHANGING_TOOLS = {"add_to_cart", "update_cart_item", "clear_cart"}

# "keep the total under Rs 300", "below ₹300", "within 300", "max 300", "300 ke andar", "300 se kam".
# A number of minutes, km or people is not money: "under 30 minutes" is a time limit.
_AMOUNT = (
    r"(?:rs\.?|inr|₹)?\s*(\d[\d,]{1,6})(?![\d,])"
    r"(?!\s*(?:min|mins|minute|minutes|km|kms|hr|hrs|hour|hours|people|persons|plates|items|%))"
    # "under Rs 150 each" is a price per dish (a search filter), not a limit on the total.
    r"(?!\s*(?:each|per\b|a (?:dish|plate|item)))"
    r"(?:\s*(?:rs|rupees|/-))?"
)
_CAP_BEFORE = re.compile(
    r"\b(?:under|below|within|less than|lesser than|not more than|no more than|max(?:imum)?|at most|up ?to|"
    r"budget(?: of| is| to)?|limit(?: of| is| to)?|(?:raise|increase|change|set|make)\s+(?:it|the limit|my limit)\s+to)\s+"
    + _AMOUNT,
    re.IGNORECASE,
)
_CAP_AFTER = re.compile(_AMOUNT + r"\s+(?:ke andar|ke under|tak|se kam|or less|max)\b", re.IGNORECASE)
_NO_PLACE = re.compile(
    r"\b(?:do not|don'?t|dont|not to|never|no need to)\s+(?:place|order|confirm|book|checkout|check out)\b"
    r"|\border\s+mat\b|\bmat\s+(?:karo|karna)\b|\bwithout (?:placing|ordering)\b",
    re.IGNORECASE,
)


def spending_cap(message: str) -> int | None:
    """The most the user will spend, if this message states it ("keep the total under Rs 300")."""
    text = (message or "").replace("’", "'")
    found = [int(m.group(1).replace(",", "")) for rx in (_CAP_BEFORE, _CAP_AFTER) for m in rx.finditer(text)]
    found = [n for n in found if n >= 10]
    return min(found) if found else None


# A limit is saved for the whole order (and the cart buttons) only when the user talks about the
# total, a limit or a budget: "keep the total under 300", "my limit is 400". "Something spicy under
# 300" is a search for this turn.
_SAVED_LIMIT_WORDS = re.compile(
    r"\b(?:total|limit|budget|spend|spending|bill)\b|\bkeep\b.{0,40}\b(?:under|below|within)\b", re.I
)
_CLEAR_LIMIT = re.compile(
    r"\b(?:remove|clear|drop|forget|ignore|lift|cancel|no|without)\s+(?:the\s+|my\s+|any\s+|a\s+)?"
    r"(?:spending\s+|budget\s+|price\s+)?(?:limit|cap)\b|\bno\s+budget\b",
    re.IGNORECASE,
)


_NEGATED_LIMIT_CHANGE = re.compile(
    r"\b(?:do not|don'?t|never)\s+(?:please\s+)?"
    r"(?:remove|clear|drop|forget|ignore|lift|cancel|change|raise|increase|lower|set|reduce)\b", re.I
)


def stated_limit(message: str) -> int | None:
    """A limit for the whole order, to save: 'keep the total under Rs 300', 'raise my limit to 400'."""
    if _NEGATED_LIMIT_CHANGE.search((message or "").replace("’", "'")):
        return None
    cap = spending_cap(message)
    return cap if cap is not None and _SAVED_LIMIT_WORDS.search(message or "") else None


def clears_limit(message: str) -> bool:
    """'Remove my limit', 'no limit', 'ignore the budget cap'."""
    text = (message or "").replace("’", "'")
    return not _NEGATED_LIMIT_CHANGE.search(text) and bool(_CLEAR_LIMIT.search(text))


def amounts_in(message: str) -> set[int]:
    return {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", message or "")}


def forbids_placing(message: str) -> bool:
    """'Do not place the order', 'don't order yet', 'abhi order mat karo'."""
    return bool(_NO_PLACE.search((message or "").replace("’", "'")))


def is_affirmative(message: str) -> bool:
    """True only when the whole message is a yes ("Yes!", "haan ji", "ok go ahead please").

    Anything else in the message (a change, a question, a number) means it is not consent
    to place the order: "Yes, make it two" asks for a change first, so it is not a yes.
    """
    text = (message or "").strip().lower().replace("’", "'").replace("'", "")
    if not text or "?" in text or len(text) > 60:
        return False
    words = _WORD.findall(text)
    i, said_yes = 0, False
    while i < len(words):
        phrase = next((p for p in _PHRASES if tuple(words[i : i + len(p)]) == p), None)
        if phrase:
            said_yes = True
            i += len(phrase)
        elif words[i] in _FILLER:
            i += 1
        else:
            return False  # something other than a yes: a change, a question, a number...
    return said_yes


@dataclass
class OrderGate:
    """Per-chat state, saved between turns."""

    preview_id: str | None = None  # confirmation id from the last preview shown
    preview_turn: int = -1  # turn number in which it was shown
    live_turn: int = -1  # last turn whose reply asked about this preview (shown, or the Rs 2,000 re-ask)
    preview_total: int = 0
    high_value: bool = False
    yes_count: int = 0  # how many separate turns the user said yes to this preview
    turn: int = 0
    relaxed_ids: list[str] = field(default_factory=list)  # alternatives offered when a search found nothing
    relaxed_turn: int = -1  # the turn they were offered in
    log: list[str] = field(default_factory=list)

    def start_turn(self, user_message: str) -> None:
        self.turn += 1
        if self.preview_id and self.preview_turn < self.turn and is_affirmative(user_message):
            self.yes_count += 1
        elif self.preview_id and not is_affirmative(user_message):
            self.yes_count = 0  # any other reply resets consent

    def record_tool(self, name: str, ok: bool, data) -> None:
        if (
            name == "search_restaurants"
            and ok
            and (data.get("alternatives") or (not data.get("count") and data.get("ask")))
        ):
            self.relaxed_ids = [a["dish_id"] for a in data["alternatives"]]
            self.relaxed_turn = self.turn
        if name == "preview_order" and ok:
            self.preview_id = data["confirmation_id"]
            self.preview_turn = self.live_turn = self.turn
            self.preview_total = data["cart"]["total"]
            self.high_value = bool(data["requires_high_value_confirmation"])
            self.yes_count = 0
        elif name == "place_order" and not ok and "HIGH_VALUE_NEEDS_CONFIRMATION" in str(data):
            self.live_turn = self.turn  # this reply asks about the same preview once more
        elif (name in CART_CHANGING_TOOLS and ok) or (name == "place_order" and ok):
            self.preview_id = None  # the cart changed or the order is placed: old consent is void
            self.yes_count = 0

    def check(self, name: str, args: dict) -> str | None:
        """Return a reason to block this tool call, or None to allow it."""
        if name == "add_to_cart" and self.relaxed_turn == self.turn:
            # A search this turn found no exact match, so anything added now would give up one of the
            # user's preferences (budget, time, spice, cuisine), whether it is one of the offered
            # alternatives or a dish found by quietly widening the search. That is the user's call:
            # they must choose in a later message.
            return (
                "BLOCKED_BY_GENIE: nothing matched all the user's preferences, so any dish now relaxes one. "
                "Show the alternatives and ask which the user prefers; add one only after they choose."
            )
        if name != "place_order":
            return None
        if not self.preview_id or args.get("confirmation_id") != self.preview_id:
            return "BLOCKED_BY_GENIE: call preview_order, show the preview to the user and wait for their yes."
        if self.preview_turn >= self.turn:
            return "BLOCKED_BY_GENIE: the user hasn't seen this preview yet. Show it and ask them to confirm."
        if self.live_turn < self.turn - 1:
            # Genie's last reply was about something else (the user asked a question, or a change
            # was refused): a yes now can't be read as consent to a preview further up the chat.
            return (
                "BLOCKED_BY_GENIE: that preview is no longer the latest thing the user saw. Call preview_order "
                "again, show it and ask them to confirm."
            )
        if self.yes_count < 1:
            return "BLOCKED_BY_GENIE: the user hasn't clearly said yes to this preview. Ask them to confirm."
        if self.high_value:
            # The server runs the two stages: after the first yes this call is stage one (it answers
            # HIGH_VALUE_NEEDS_CONFIRMATION with the exact total); only a second, separate yes may
            # send confirm_high_value=true. The model can't skip a stage by setting the flag itself.
            args["confirm_high_value"] = self.yes_count >= 2
        elif args.get("confirm_high_value"):
            args["confirm_high_value"] = False
        return None

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "log"}

    @classmethod
    def from_dict(cls, d: dict | None) -> "OrderGate":
        return cls(**(d or {}))
