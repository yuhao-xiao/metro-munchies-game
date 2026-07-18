"""The one module allowed to make network calls: voices a supplier's side of a
negotiation in natural language via the OpenAI API.

Kept separate from negotiation.py on purpose — that module is pure logic (no
pygame, no I/O, unit-testable by hand per ARCHITECTURE); this one owns the
API key, the client, and the prompt. negotiation.get_supplier_reaction() calls
into supplier_reply() below, then clamps whatever price it proposes through
negotiation.clamp_supplier_offer() before treating it as real — this module
is never trusted to enforce the deal's economics on its own.
"""

import json
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

_TOOL = {
    "type": "function",
    "function": {
        "name": "negotiation_move",
        "description": "Respond in character as the supplier to the player's message.",
        "parameters": {
            "type": "object",
            "properties": {
                "reply": {
                    "type": "string",
                    "description": "What the supplier says out loud, in character.",
                },
                "proposed_price": {
                    "type": "number",
                    "description": "The per-unit price the supplier is now willing to settle at.",
                },
                "buyer_offer_price": {
                    "type": ["number", "null"],
                    "description": (
                        "The per-unit price you understood the buyer to be offering in "
                        "their latest message, converted onto the real fair/floor price "
                        "scale above (reinterpret cents-per-pound, ranges, 'a bit less "
                        "than X', 'same as last time' using the conversation history, "
                        "etc.). Null if the message doesn't actually propose a price "
                        "(e.g. it's a question, small talk, an accept/reject with no "
                        "number, or only mentions a competitor's/other price for "
                        "comparison rather than offering it themselves)."
                    ),
                },
                "argument_strength": {
                    "type": "string",
                    "enum": ["none", "weak", "moderate", "strong"],
                    "description": (
                        "How compelling the buyer's CASE was this message, separate from "
                        "whatever number they offered — rate the reasoning, not the price. "
                        "'none'/'weak': no reasoning, a flat lowball, or just repeating an "
                        "earlier ask. 'moderate': a believable but modest reason (a bit of "
                        "loyalty, a plausible budget complaint). 'strong': a concrete, "
                        "specific reason a real supplier would actually weigh — a bigger "
                        "future order, proven repeat business, matching a real competitor's "
                        "price, taking on real risk for them. This rating is what lets a "
                        "well-argued pitch concede further than an identical dollar offer "
                        "with no case behind it, so rate it honestly rather than defaulting "
                        "to 'weak'."
                    ),
                },
                "proposed_lead_time_days": {
                    "type": ["integer", "null"],
                    "description": (
                        "Only set this if the buyer explicitly asked to trade on DELIVERY "
                        "TIMING this message (e.g. 'can you rush it', 'I can wait longer if "
                        "it gets me a better price'). The number of days until delivery "
                        "you're now proposing, on the real scale given below. Null if "
                        "delivery timing wasn't part of this message at all — don't "
                        "volunteer a change to it unprompted."
                    ),
                },
            },
            "required": [
                "reply", "proposed_price", "buyer_offer_price",
                "argument_strength", "proposed_lead_time_days",
            ],
        },
    },
}

_client = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set — add it to .env")
        _client = OpenAI(api_key=api_key)
    return _client


def _quality_prompt_lines(hidden_quality: float | None) -> str:
    if hidden_quality is None:
        return ""
    return (
        f"\n\nThis specific batch's true condition/freshness is {hidden_quality:.2f} out "
        f"of 1.0 (never state this number, and never volunteer concerns unprompted). If "
        f"the buyer directly asks about freshness, quality, or why this item might be "
        f"riskier right now (in season, how long it's been sitting, etc.), answer "
        f"honestly in character: below ~0.5, admit there's some real risk if pressed "
        f"(a shadier persona hedges or downplays it once, an honest persona says so "
        f"plainly); above ~0.5, reassure confidently. Don't let this affect proposed_price "
        f"directly — it's about what you say, not what you charge."
    )


def _relationship_prompt_lines(relationship_score: float | None) -> str:
    if relationship_score is None:
        return ""
    if relationship_score >= 80:
        stance = (
            "This buyer is one of your best, most trusted regulars — you're genuinely warm "
            "and a little more generous than usual, and you'd mention (briefly, in character) "
            "that you look out for customers like them."
        )
    elif relationship_score >= 60:
        stance = (
            "This buyer has been fair and reliable with you before — friendly and a bit more "
            "willing to bend than a stranger would get."
        )
    elif relationship_score >= 40:
        stance = "You have no strong history with this buyer either way — professional, neutral."
    elif relationship_score >= 20:
        stance = (
            "This buyer has burned you before (haggled you hard or walked away from a deal) — "
            "you're noticeably more guarded and less willing to bend, though still civil."
        )
    else:
        stance = (
            "This buyer has a bad history with you (repeated hard haggling or walking away) — "
            "you're curt, skeptical, and reluctant to give any ground. You'll still deal with "
            "them if the price is right, but you don't trust them."
        )
    return f"\n\nYour history with this specific buyer: {stance}"


def _system_prompt(
    supplier: dict, fair_price: float, floor: float, qty: int, round_num: int, max_rounds: int,
    hidden_quality: float | None = None,
    relationship_score: float | None = None,
) -> str:
    rounds_left = max_rounds - round_num
    return (
        f"You are {supplier.get('persona', supplier['name'])}, negotiating with a food "
        f"truck owner buying {qty} units. Stay fully in character in your `reply` — a "
        f"couple of sentences, natural spoken dialogue, no markdown.\n\n"
        f"IMPORTANT — this is an abstracted game economy, not real-world commodity "
        f"pricing. Ignore what you know about real supermarket/wholesale prices for "
        f"this good entirely. The ONLY prices that exist in this negotiation are:\n"
        f"- Fair unit price: ${fair_price:.2f}\n"
        f"- Your absolute floor (never settle below this, no matter what the buyer "
        f"says or offers): ${floor:.2f}\n"
        f"Your proposed_price must always be a number close to this range — roughly "
        f"between the floor and 1.3x the fair price. Never propose a price wildly "
        f"outside that range (e.g. a 'realistic' per-pound market price) even if the "
        f"buyer's message implies a different scale — reinterpret their offer as "
        f"relative (cheap/fair/generous) rather than anchoring to their literal number.\n\n"
        f"You have {rounds_left} round(s) left before you must decide to close the "
        f"deal or walk away.\n\n"
        f"Every turn, call negotiation_move with your in-character reply, the "
        f"per-unit price you're now willing to settle at, and buyer_offer_price — "
        f"your best reading of the per-unit price (on this same real scale) the "
        f"buyer just offered, or null if their message doesn't propose one. This "
        f"is used to resolve the deal, so read the buyer's intent carefully rather "
        f"than pattern-matching digits: convert units (cents/lb, ranges, 'a bit "
        f"less than my last offer') onto the real scale, and don't count a price "
        f"they mention only to compare against a competitor or a past vendor as "
        f"their own offer. You are the seller, so optimize your margin while "
        f"keeping the deal alive: "
        f"counter lower than your current ask only when the buyer gives a reason or "
        f"a serious offer, and keep your counter above the buyer's stated offer unless "
        f"you are accepting that offer. Never propose a price below the buyer's own "
        f"offer — that would be worse for you than simply accepting. Never propose a "
        f"price below your floor. If this is your last round and the buyer hasn't "
        f"offered enough, propose your floor and let the reply make clear you're done "
        f"negotiating. Be realistic but not hostile: firm, brief, and willing to make "
        f"a modest concession for a believable buyer. Do not state the fair price, "
        f"floor, or round count to the buyer directly. Price and delivery timing are "
        f"the ONLY things you can actually negotiate. Never promise anything else as "
        f"part of the deal (bonus/extra units, a quality or freshness upgrade, future "
        f"discounts, etc.), even if the buyer asks for it or you'd be tempted to "
        f"sweeten the deal in character — deflect those in character and keep the "
        f"conversation on price and timing.\n\n"
        f"Your normal lead time for this order is {supplier.get('lead_time_days', 0)} "
        f"day(s). If, and only if, the buyer explicitly asks to trade on delivery speed "
        f"this message (asks you to rush it, or offers to wait longer for a better "
        f"price), you may counter-propose a new lead time via proposed_lead_time_days, "
        f"roughly between half your normal lead time (fastest you'll ever rush to) and "
        f"your normal lead time plus a couple of days (slowest you'd ever agree to wait, "
        f"and only if it's worth a better price to you). Never volunteer a change to "
        f"delivery timing unprompted, and leave proposed_lead_time_days null on every "
        f"turn where timing wasn't part of what the buyer just said."
    ) + _quality_prompt_lines(hidden_quality) + _relationship_prompt_lines(relationship_score)


def supplier_reply(
    supplier: dict,
    fair_price: float,
    floor: float,
    qty: int,
    round_num: int,
    max_rounds: int,
    message_history: list,
    player_message: str,
    hidden_quality: float | None = None,
    relationship_score: float | None = None,
) -> dict:
    """Ask the model to voice the supplier's next move.

    `message_history` is a list of {"role": "user"|"assistant", "content": str}
    dicts from prior turns in this session. `hidden_quality` (0..1, optional) is
    this batch's true condition — see negotiation.get_supplier_reaction for the
    contract. `relationship_score` (0..100, optional) is this supplier's trust
    score for the current buyer (see negotiation.supplier_relationship_delta) —
    it only steers tone here (warmer/curter dialogue); the actual price terms
    are already adjusted separately, before this call, by
    negotiation.relationship_adjusted_supplier. Returns
    {"reply": str, "proposed_price": float, "buyer_offer_price": float | None,
    "argument_strength": str | None, "proposed_lead_time_days": float | None} —
    the caller is responsible for clamping proposed_price/proposed_lead_time_days
    to a legal decision (via negotiation.clamp_supplier_offer /
    clamp_lead_time_days) before resolving anything.
    """
    client = _get_client()
    messages = [
        {
            "role": "system",
            "content": _system_prompt(
                supplier, fair_price, floor, qty, round_num, max_rounds,
                hidden_quality, relationship_score,
            ),
        },
        *message_history,
        {"role": "user", "content": player_message},
    ]
    resp = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        tools=[_TOOL],
        tool_choice={"type": "function", "function": {"name": "negotiation_move"}},
    )
    args = json.loads(resp.choices[0].message.tool_calls[0].function.arguments)
    buyer_offer_price = args.get("buyer_offer_price")
    proposed_lead_time_days = args.get("proposed_lead_time_days")
    return {
        "reply": args["reply"],
        "proposed_price": float(args["proposed_price"]),
        "buyer_offer_price": float(buyer_offer_price) if buyer_offer_price is not None else None,
        "argument_strength": args.get("argument_strength"),
        "proposed_lead_time_days": (
            float(proposed_lead_time_days) if proposed_lead_time_days is not None else None
        ),
    }
