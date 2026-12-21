"""Genie's ordering rules, enforced in code around the model's tool calls.

The MCP server already refuses unsafe dishes and orders without a confirmation id.
These checks add the conversational half that only the chat knows about:

1. place_order only runs if the user's *current* message is a clear yes, and the
   preview it refers to was shown in an *earlier* turn. The model can't preview
   and place in one breath, and can't treat "show me the cart" as consent.
2. Above Rs 2,000, the user must say yes twice, in two separate messages, before
   Genie may send confirm_high_value=true.

If the model tries anything else, the call is not executed; the model gets an
error explaining what to do instead (show the preview, or ask again).
"""

import re
from dataclasses import dataclass, field

_YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|ya|haan|ha|han|ji|confirm(ed)?|place (it|the order)|order it|go ahead|do it|"
    r"sure|ok(ay)?|sounds good|perfect|correct|that'?s (right|fine|correct))\b",
    re.IGNORECASE,
)
_NO = re.compile(r"\b(no|nope|nahi|nah|don'?t|do not|cancel|wait|stop|change|instead|but)\b", re.IGNORECASE)

CART_CHANGING_TOOLS = {"add_to_cart", "update_cart_item", "clear_cart"}


def is_affirmative(message: str) -> bool:
    """A short, unambiguous yes. "yes but make it two" is not consent to order."""
    text = message.strip()
    return bool(_YES.search(text)) and not _NO.search(text) and len(text) <= 80


@dataclass
class OrderGate:
    """Per-chat state, saved between turns."""

    preview_id: str | None = None  # confirmation id from the last preview shown
    preview_turn: int = -1  # turn number in which it was shown
    preview_total: int = 0
    high_value: bool = False
    yes_count: int = 0  # how many separate turns the user said yes to this preview
    turn: int = 0
    log: list[str] = field(default_factory=list)

    def start_turn(self, user_message: str) -> None:
        self.turn += 1
        if self.preview_id and self.preview_turn < self.turn and is_affirmative(user_message):
            self.yes_count += 1
        elif self.preview_id and not is_affirmative(user_message):
            self.yes_count = 0  # any other reply resets consent

    def record_tool(self, name: str, ok: bool, data) -> None:
        if name == "preview_order" and ok:
            self.preview_id = data["confirmation_id"]
            self.preview_turn = self.turn
            self.preview_total = data["cart"]["total"]
            self.high_value = bool(data["requires_high_value_confirmation"])
            self.yes_count = 0
        elif (name in CART_CHANGING_TOOLS and ok) or (name == "place_order" and ok):
            self.preview_id = None  # the cart changed or the order is placed: old consent is void
            self.yes_count = 0

    def check(self, name: str, args: dict) -> str | None:
        """Return a reason to block this tool call, or None to allow it."""
        if name != "place_order":
            return None
        if not self.preview_id or args.get("confirmation_id") != self.preview_id:
            return "BLOCKED_BY_GENIE: call preview_order, show the preview to the user and wait for their yes."
        if self.preview_turn >= self.turn:
            return "BLOCKED_BY_GENIE: the user hasn't seen this preview yet. Show it and ask them to confirm."
        if self.yes_count < 1:
            return "BLOCKED_BY_GENIE: the user hasn't clearly said yes to this preview. Ask them to confirm."
        if self.high_value:
            if self.yes_count < 2:
                return (
                    f"BLOCKED_BY_GENIE: the total is Rs {self.preview_total}, above Rs 2,000. Ask the user to "
                    "confirm this amount once more before placing the order."
                )
            args["confirm_high_value"] = True
        elif args.get("confirm_high_value"):
            args["confirm_high_value"] = False
        return None

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "log"}

    @classmethod
    def from_dict(cls, d: dict | None) -> "OrderGate":
        return cls(**(d or {}))
