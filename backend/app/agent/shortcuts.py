"""Steps simple enough to need no LLM call: answering them in code is instant and exact.

1. A plain "yes" to a preview shown earlier: place the order (OrderGate still decides
   whether it is consent, and the server still checks the confirmation and the Rs 2,000 rule).
2. "make it two" / "quantity do kar do" with one dish in the cart: change the quantity and
   show a fresh preview.

3. An opening food request without any specifics gets one clarifying question.

Everything else goes to the model. The replies are short templates in plain words.
"""

import re

# Match the entire opening request. Extra details (a dish, diet, price or ETA)
# belong to the normal search flow. Follow-ups can rely on conversation history.
_VAGUE_FOOD = re.compile(
    r"(?:(?:can you|could you|please|pls|suggest|recommend|order|get|give|show|find|me|i want|i need) )*"
    r"(?:surprise me|(?:something|anything)(?: (?:nice|good|yummy|delicious|tasty|to eat))?|"
    r"(?:some )?food|i(?:'m| am) hungry)(?: please)?"
)
_VAGUE_HINGLISH = re.compile(r"kuch(?: (?:ac+h+a|badiya|badhiya|tasty))?(?: (?:batao|khilao|suggest karo))?")


def opening_question(message: str) -> str | None:
    text = " ".join(message.casefold().replace("’", "'").split()).strip(" .!?,")
    if _VAGUE_FOOD.fullmatch(text):
        return "What kind of food are you in the mood for — spicy, light or sweet?"
    if _VAGUE_HINGLISH.fullmatch(text):
        return "Kya khaana pasand karenge — spicy, halka ya meetha?"
    return None


_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
}  # fmt: skip
_N = r"(\d{1,2}|" + "|".join(_NUMBERS) + r")"
_QUANTITY = re.compile(
    r"^(?:(?:yes|ok|okay|haan|han|sure|actually)[\s,]+)?(?:please\s+)?"
    r"(?:make\s+(?:it|that|them)|change\s+(?:it|that|the\s+quantity)\s+to|quantity|qty)\s+" + _N +
    r"(?:\s+(?:kar\s*do|karo|please|pls|plates?|pieces?))*\s*[.!]*$",
    re.IGNORECASE,
)  # fmt: skip


def quantity_request(message: str) -> int | None:
    """The new quantity for 'make it two', 'Yes, make it 3', 'quantity do kar do'; else None."""
    match = _QUANTITY.match((message or "").strip())
    if not match:
        return None
    word = match.group(1).lower()
    n = int(word) if word.isdigit() else _NUMBERS[word]
    return n if 1 <= n <= 20 else None


_CARD_ADD = re.compile(r"^add (\d{1,2}) [x×] .+ \[(D\d{4})\]$", re.IGNORECASE)


def card_add_request(message: str) -> tuple[int, str] | None:
    """(quantity, dish_id) for the message an "Add" button sends: 'Add 1 × Pani Puri from X [D1234]'."""
    match = _CARD_ADD.match((message or "").strip())
    if not match:
        return None
    qty = int(match.group(1))
    return (qty, match.group(2).upper()) if 1 <= qty <= 20 else None


def asked_to_place(reply: str) -> bool:
    """Did Genie's last message ask whether to place the order (so a plain yes answers that)?"""
    text = (reply or "").lower()
    # Match the actual question, excluding earlier sentences and words like "replace".
    question = re.split(r"[.!?]", text.rsplit("?", 1)[0])[-1]
    return "?" in text and bool(re.search(
        r"\b(?:(?:(?:shall|should|can|may) i |(?:want|like) me to )?(?:place|confirm) (?:it|(?:this|the|your) order)|"
        r"proceed with (?:this|the|your) order|order (?:karu+n?|kar doon|kar du+n?))\b", question
    ))


def _money(n: int) -> str:
    return f"Rs {n:,}"


def preview_reply(preview: dict, added: bool = False) -> str:
    cart = preview["cart"]
    items = ", ".join(f"{i['quantity']} x {i['name']}" for i in cart["items"])
    text = (
        f"{'Added to your cart' if added else 'Updated'}: {items} from {cart['restaurant_name']}. "
        f"Total {_money(cart['total'])}, arriving in about {cart['eta_minutes']} min. "
    )
    if cart.get("over_budget"):
        over = cart["total"] - cart["budget"]
        text += (
            f"That's {_money(over)} above your usual budget of {_money(cart['budget'])}. "
            "Shall I place it anyway, or would you like to change it?"
        )
    else:
        text += "Shall I place this order?"
    if preview.get("requires_high_value_confirmation"):
        text += " (It's above Rs 2,000, so I'll ask you to confirm the amount once more.)"
    return text


def over_limit_reply(error_text: str) -> str:
    """A cart change refused because it would go over the limit the user set."""
    m = re.search(r"(\d+) x (.+?) would make the total Rs (\d+), Rs (\d+) above the Rs (\d+) limit", error_text)
    if not m:
        return "That would go over the spending limit you set, so I've kept your cart as it is."
    qty, name, total, over, limit = m.groups()
    return (
        f"{qty} x {name} would make the total {_money(int(total))}, {_money(int(over))} over the "
        f"{_money(int(limit))} limit you set, so I've kept your cart as it is. Would you like me to find "
        f"something that fits in {_money(int(limit))}, or raise your limit?"
    )


def placed_reply(order: dict) -> str:
    return (
        f"Done! Order {order['order_id']} is placed with {order['restaurant_name']}: total "
        f"{_money(order['total'])}, arriving in about {order['eta_minutes']} min. I'll keep the status updated here."
    )


def place_failed_reply(error_text: str) -> tuple[str, bool]:
    """(reply, keep_preview). keep_preview is True when the same preview can still be confirmed."""
    total = re.search(r"Rs ([\d,]+)", error_text or "")
    if "HIGH_VALUE_NEEDS_CONFIRMATION" in (error_text or ""):
        amount = f"Rs {total.group(1)}" if total else "this amount"
        return (f"Just to be sure: the total is {amount}, above Rs 2,000. Shall I place it for {amount}?", True)
    if "CONFIRMATION_USED" in (error_text or ""):
        return ("That order is already placed. You can track it here.", False)
    if "EXPIRED" in (error_text or ""):
        return ("That preview has expired. Shall I make a fresh one with the same items?", False)
    if "CART_CHANGED" in (error_text or "") or "SUPERSEDED" in (error_text or ""):
        return ("Your cart changed after that preview. Shall I show you the updated preview?", False)
    return ("Sorry, I couldn't place that order just now. Shall I show the preview again?", False)
