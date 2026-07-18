"""Pure haggling math for the supply phase (and, in M4, the customer register).

No pygame, no scene state — the scenes hold the round-by-round state (current
ask, current offer, round number) and call these functions to get the other
party's response, so the whole thing is unit-testable by hand.

Supplier model: there's a *fair* unit price (base price x the supplier's
multiplier, minus any bulk discount the quantity earns). The supplier opens above
fair and will concede toward the buyer's offer each round, but never below a
floor. A firmer (more reliable) supplier holds a higher floor.
"""

import hashlib
import math
import re


OPEN_MARKUP = 0.10  # opening ask sits this fraction above fair
MAX_ROUNDS = 9  # a hard cap on patience; players can accept or walk any round before this
DEFAULT_SUPPLIER_RELATIONSHIP = 50.0
# odds that a persona willing to beat the buyer's own ask actually gives them
# that better price, instead of just meeting the ask exactly every time (see
# clamp_supplier_offer) — some personas get to feel genuinely generous, most don't.
GENEROUS_ACCEPT_CHANCE = 0.35
# Extra concession pulled into a "counter" beyond what the raw numbers alone would
# give, scaled by how compelling the LLM judged the buyer's argument this turn (see
# argument_concession_bonus/clamp_supplier_offer) — a persuasive case moves the
# price further than an identical dollar offer with no reasoning behind it.
ARGUMENT_CONCESSION_BONUS = {
    None: 0.0,
    "none": 0.0,
    "weak": 0.0,
    "moderate": 0.12,
    "strong": 0.28,
}
# Legal range a supplier can be talked into rushing/delaying delivery, as an offset
# from their normal lead_time_days (see clamp_lead_time_days) — a negotiation lever
# distinct from price.
LEAD_TIME_RUSH_FRACTION = 0.5  # fastest legal offer: half the normal lead time
LEAD_TIME_DELAY_CAP_DAYS = 2  # slowest legal offer: normal lead time + this many days
_EPS = 1e-6

_MONEY_RE = re.compile(
    r"(?ix)"
    r"\$\s*(\d+(?:\.\d+)?)"
    r"|(\d+(?:\.\d+)?)\s*(?:dollars?|bucks?|/u|per\s+unit|a\s+unit|unit)"
    r"|(\d+(?:\.\d+)?)\s*cents?"
    r"|(\d+\.\d+)"
)
_SELF_OFFER_BEFORE_RE = re.compile(
    r"(?ix)"
    r"(?:"
    r"how\s+about|what\s+about|"
    r"i\s*(?:'|’)?ll|i\s+will|i\s+can|i\s+would|i\s*(?:'|’)?d|"
    r"pay(?:\s+you)?|i\s+offered|offer(?:ing)?|my\s+offer\s+is|"
    r"settle(?:\s+(?:at|on))?|make\s+it|can\s+do|do"
    r")"
    r"(?:\s+(?:you|for|at|on|it|is))*\s*$"
)
_SELF_OFFER_AFTER_RE = re.compile(
    r"(?ix)^\s*(?:"
    r"is\s+my\s+offer|is\s+all\s+i\s+can\s+do|"
    r"final\s+offer|works\s+for\s+me|"
    r"/u|per\s+unit|a\s+unit|unit"
    r")"
)
_COMPARISON_CONTEXT_RE = re.compile(
    r"(?ix)\b(?:"
    r"competitors?|vendors?|suppliers?|market|elsewhere|other|someone|"
    r"they|them|their|last|yesterday|down\s+the\s+street|cheaper|charges?|charged|offered"
    r")\b"
)
_QTY_RE = re.compile(
    r"(?ix)"
    r"(\d+)\s*(?:lb|lbs|pounds?|units?|x)\b"
    r"|\b(?:take|order|buy|get)\s+(\d+)\b"
    r"|\bbump\s+(?:it\s+|the\s+order\s+)?(?:up\s+)?to\s+(\d+)\b"
    r"|\bmake\s+it\s+(\d+)\b"
    r"|\b(?:increase|raise)\s+(?:it\s+|the\s+order\s+)?to\s+(\d+)\b"
)


def bulk_discount(supplier: dict, qty: int) -> float:
    """Best discount fraction unlocked by ordering `qty` (0 if none)."""
    best = 0.0
    for tier in supplier.get("bulk_discount_tiers", []):
        if qty >= tier["qty"]:
            best = max(best, tier["discount"])
    return best


def fair_unit_price(supplier: dict, base_price: float, qty: int) -> float:
    return base_price * supplier["price_multiplier"] * (1.0 - bulk_discount(supplier, qty))


def opening_ask(supplier: dict, base_price: float, qty: int) -> float:
    return round(fair_unit_price(supplier, base_price, qty) * (1.0 + OPEN_MARKUP), 4)


def price_floor(supplier: dict, base_price: float, qty: int) -> float:
    """Lowest unit price the supplier will accept. Reliability firms it up: a
    0.99-reliability supplier barely budges, a 0.90 one concedes more."""
    fair = fair_unit_price(supplier, base_price, qty)
    give = 0.06 + (1.0 - supplier["reliability"]) * 1.2  # ~0.07 (firm) .. ~0.18 (soft)
    return round(fair * (1.0 - give), 4)


def clamp_relationship(score: float) -> float:
    return max(0.0, min(100.0, score))


def supplier_relationship_label(score: float) -> str:
    """Human-readable relationship tier for the market UI."""
    score = clamp_relationship(score)
    if score >= 80:
        return "trusted"
    if score >= 60:
        return "friendly"
    if score >= 40:
        return "neutral"
    if score >= 20:
        return "strained"
    return "hostile"


def relationship_adjusted_supplier(supplier: dict, score: float | None) -> dict:
    """Return a copy whose negotiation terms reflect supplier relationship.

    This only changes haggling math. It does not change real fulfillment
    reliability/quality rolls elsewhere in the supply scene.
    """
    if score is None:
        score = DEFAULT_SUPPLIER_RELATIONSHIP
    score = clamp_relationship(score)
    out = dict(supplier)
    if score >= DEFAULT_SUPPLIER_RELATIONSHIP:
        warm = (score - DEFAULT_SUPPLIER_RELATIONSHIP) / DEFAULT_SUPPLIER_RELATIONSHIP
        out["price_multiplier"] = supplier["price_multiplier"] * (1.0 - 0.04 * warm)
        out["reliability"] = max(0.75, supplier["reliability"] - 0.05 * warm)
    else:
        cold = (DEFAULT_SUPPLIER_RELATIONSHIP - score) / DEFAULT_SUPPLIER_RELATIONSHIP
        out["price_multiplier"] = supplier["price_multiplier"] * (1.0 + 0.06 * cold)
        out["reliability"] = min(0.99, supplier["reliability"] + 0.07 * cold)
    return out


def supplier_relationship_delta(
    event: str,
    unit_price: float | None = None,
    opening_price: float | None = None,
) -> float:
    """Relationship movement for a negotiation outcome."""
    if event == "paid_ask":
        return 5.0
    if event == "haggle_deal":
        if unit_price is None or opening_price is None or opening_price <= _EPS:
            return 1.0
        discount = max(0.0, (opening_price - unit_price) / opening_price)
        if discount <= 0.03:
            return 3.0
        if discount <= 0.10:
            return 1.0
        return -2.0
    if event == "walk_away":
        return -4.0
    if event == "supplier_walk":
        return -8.0
    return 0.0


def supplier_counter(
    supplier: dict,
    base_price: float,
    qty: int,
    prev_ask: float,
    offer: float,
    round_num: int,
) -> dict:
    """One negotiation step.

    Returns {"decision": "accept"|"counter"|"walk", "price": unit_price}.
    - accept: deal at `price` per unit.
    - counter: supplier's new ask is `price`; the buyer can raise/hold/walk.
    - walk: supplier ends the negotiation with no deal.
    """
    floor = price_floor(supplier, base_price, qty)

    if offer >= prev_ask - _EPS:  # buyer met (or beat) the standing ask
        return {"decision": "accept", "price": round(prev_ask, 2)}

    new_ask = max(floor, (prev_ask + offer) / 2.0)

    if offer >= new_ask - _EPS:  # buyer's offer covers the concession
        return {"decision": "accept", "price": round(max(offer, floor), 2)}

    if round_num + 1 >= MAX_ROUNDS:  # last round: take it if it clears the floor
        if offer >= floor - _EPS:
            return {"decision": "accept", "price": round(offer, 2)}
        return {"decision": "walk", "price": round(floor, 2)}

    return {"decision": "counter", "price": round(new_ask, 4)}


# ---- customer side (M4): haggle a premium above list at the register ----
CUSTOMER_MAX_MARKUP = 1.6  # nobody pays more than 1.6x the list price
CUSTOMER_ROUNDS = 2


def customer_ceiling(list_price: float, budget: float, patience_frac: float) -> float:
    """The most this customer will pay right now: capped by budget and by a markup
    over list, and softened when they're impatient (a low patience bar = less
    willing to be upsold)."""
    cap = min(budget, list_price * CUSTOMER_MAX_MARKUP)
    return round(cap * (0.65 + 0.35 * max(0.0, min(1.0, patience_frac))), 2)


def customer_reaction(
    list_price: float,
    offer_price: float,
    budget: float,
    patience_frac: float,
    round_num: int,
) -> dict:
    """Customer's response to a proposed price at the window.

    Returns {"decision": "accept"|"counter"|"leave", "price": ...}.
    - A price at/below list is always accepted (never turn away a fair sale).
    - Above their ceiling they counter with what they'd pay, or walk if pushed
      too hard on the final round.
    """
    if offer_price <= list_price + _EPS:
        return {"decision": "accept", "price": round(offer_price, 2)}

    ceiling = customer_ceiling(list_price, budget, patience_frac)
    if offer_price <= ceiling + _EPS:
        return {"decision": "accept", "price": round(offer_price, 2)}

    if round_num + 1 >= CUSTOMER_ROUNDS:
        return {"decision": "leave", "price": round(ceiling, 2)}

    return {"decision": "counter", "price": round(ceiling, 2)}


# ---- LLM-voiced customer negotiation ----------------------------------------
# The mirror of the supplier haggle below, roles flipped: the player is the
# *seller* pitching a price for a plated dish and the customer is the LLM-voiced
# *buyer*. The LLM only ever supplies a `reply` and a `proposed_price` (what the
# customer will pay); clamp_customer_offer() re-derives the authoritative
# accept/counter/leave from customer_ceiling()/round_num, so no persuasive
# message can push a customer above their ceiling.
CUSTOMER_MAX_ROUNDS = 4  # a few chat rounds at the window before they decide


def clamp_customer_offer(
    list_price: float,
    budget: float,
    patience_frac: float,
    seller_ask: float | None,
    proposed_price: float,
    round_num: int,
) -> dict:
    """Force an LLM-proposed customer price into a legal decision.

    `seller_ask` is the price the player just pitched (None if their message
    named no number); `proposed_price` is what the LLM's reply implied the
    customer would pay. Returns {"decision": "accept"|"counter"|"leave", "price"}:
    - accept: sale at `price`.
    - counter: the customer's new standing offer is `price` (below the ask); the
      player can raise the pitch or accept it.
    - leave: the customer walks with no sale (pushed above their ceiling on the
      final round).
    """
    ceiling = customer_ceiling(list_price, budget, patience_frac)

    # No number named yet — nothing to resolve; hold at the list-price offer.
    if seller_ask is None:
        return {"decision": "counter", "price": round(list_price, 2)}

    # Never turn away a fair sale: an ask at or below list is always taken.
    if seller_ask <= list_price + _EPS:
        return {"decision": "accept", "price": round(seller_ask, 2)}

    # The ask is within what this customer will bear — pay it.
    if seller_ask <= ceiling + _EPS:
        return {"decision": "accept", "price": round(seller_ask, 2)}

    # Asked above the ceiling.
    if round_num + 1 >= CUSTOMER_MAX_ROUNDS:
        return {"decision": "leave", "price": round(ceiling, 2)}

    # Counter with the most they'll pay, guided by (but capped by) the LLM's
    # proposal — never above the ceiling, the list price, or what was even asked.
    counter = min(seller_ask, min(ceiling, max(list_price, proposed_price)))
    return {"decision": "counter", "price": round(counter, 2)}


def get_customer_reaction(
    customer: dict,
    recipe_name: str,
    list_price: float,
    budget: float,
    patience_frac: float,
    round_num: int,
    message_history: list,
    player_message: str,
) -> dict:
    """Voice the customer's next move via the LLM, then clamp it to a legal deal.

    `message_history` is the prior turns of this session (see llm.customer_reply);
    `player_message` is the vendor's latest pitch. The LLM only ever supplies a
    `reply` and a `proposed_price` — this function turns that into an
    authoritative decision by running it through clamp_customer_offer() exactly as
    if it were a haggle offer, so the LLM cannot talk its way past the ceiling.

    Returns {"decision": "accept"|"counter"|"leave", "price": ..., "reply": str}.
    """
    import llm

    ceiling = customer_ceiling(list_price, budget, patience_frac)
    voiced = llm.customer_reply(
        customer, recipe_name, list_price, ceiling, round_num, CUSTOMER_MAX_ROUNDS,
        message_history, player_message,
    )
    # The LLM reads the vendor's ask in context (ranges, "same as before" via
    # message_history) better than a regex can. Only fall back to the regex when
    # the LLM itself didn't surface a number, as a safety net.
    seller_ask = voiced.get("seller_ask_price")
    if seller_ask is None:
        seller_ask = extract_unit_offer(player_message)
    resolved = clamp_customer_offer(
        list_price, budget, patience_frac, seller_ask, voiced["proposed_price"], round_num
    )
    reply = voiced["reply"]
    if seller_ask is not None and abs(voiced["proposed_price"] - resolved["price"]) >= 0.005:
        if resolved["decision"] == "accept":
            reply = f"Deal. ${resolved['price']:.2f} it is."
        elif resolved["decision"] == "counter":
            reply = f"That's steep. I'll go ${resolved['price']:.2f}, no more."
        else:
            reply = "That's too rich for me. I'll pass."
    return {**resolved, "reply": reply}


# ---- LLM-voiced supplier negotiation ----------------------------------------
# Same hidden numbers as the supplier haggle above (fair price, floor, rounds),
# but the counter-offer is voiced by an LLM instead of picked by the midpoint
# formula. The LLM never gets to set the real price on its own: whatever it
# proposes goes through clamp_supplier_offer(), which re-derives the legal
# decision from price_floor()/round_num exactly like supplier_counter() does.
# That's what stops a persuasive player message from talking a price below
# floor into existence.


def extract_unit_offer(message: str) -> float | None:
    """Regex best-effort parse of a buyer's per-unit offer from natural language.

    Used as a fallback in get_supplier_reaction() when the LLM's own reading
    of the buyer's offer (buyer_offer_price from llm.supplier_reply) comes
    back null — the LLM is the primary source of truth since it can use
    conversation context and unit conversions this regex can't.
    """
    candidates = []
    for match in _MONEY_RE.finditer(message):
        dollars, unit_price, cents, decimal = match.groups()
        if dollars:
            price = float(dollars)
        elif unit_price:
            price = float(unit_price)
        elif cents:
            val = float(cents)
            # Players often type "0.90 cents" when they mean "$0.90" in-game.
            price = val / 100.0 if val > 1.0 else val
        else:
            price = float(decimal)

        before = message[max(0, match.start() - 48):match.start()].lower()
        after = message[match.end():match.end() + 32].lower()
        context = f"{before} {after}"
        has_self_offer = bool(
            _SELF_OFFER_BEFORE_RE.search(before) or _SELF_OFFER_AFTER_RE.search(after)
        )
        is_comparison = bool(_COMPARISON_CONTEXT_RE.search(context))

        if has_self_offer:
            candidates.append((2, match.start(), price))
        elif not is_comparison and len(_MONEY_RE.findall(message)) == 1:
            candidates.append((1, match.start(), price))

    if not candidates:
        return None

    # Prefer explicit offer phrasing, then the latest matching price. That keeps
    # "last vendor was $2.30, but I can do $2.10" anchored to the player's offer.
    _score, _pos, price = max(candidates, key=lambda item: (item[0], item[1]))
    return round(price, 4)


def extract_qty_offer(message: str) -> int | None:
    """Best-effort parse of a buyer's proposed order size from natural language.

    Catches an explicit unit count ("60lb", "60 units") or a bump-the-order
    phrasing ("I'll take 60 instead", "bump it to 60"). Returns the largest
    match if several numbers read as a quantity, or None if nothing does — the
    caller (SupplyScene) decides whether/how to apply it to the real order.
    """
    matches = [int(g) for m in _QTY_RE.finditer(message) for g in m.groups() if g is not None]
    return max(matches) if matches else None


def generosity_roll(
    supplier: dict, qty: int, round_num: int, buyer_offer: float, proposed_price: float
) -> float:
    """Deterministic 0..1 roll for whether a generous persona's better-than-asked
    price actually reaches the buyer this turn (see clamp_supplier_offer).

    Hashed from the negotiation state rather than real randomness, so replaying
    the same inputs always gives the same outcome — reproducible and testable,
    same pattern as sourcing_risk.hidden_quality.
    """
    key = f"{supplier.get('name', '')}:{qty}:{round_num}:{buyer_offer:.4f}:{proposed_price:.4f}".encode()
    return int(hashlib.sha256(key).hexdigest(), 16) % 10_000 / 10_000.0


def argument_concession_bonus(argument_strength: str | None) -> float:
    """Extra fraction of the gap-to-target to concede this counter, based on how
    compelling the LLM judged the buyer's argument (not just what number they
    typed) — see ARGUMENT_CONCESSION_BONUS."""
    return ARGUMENT_CONCESSION_BONUS.get(argument_strength, 0.0)


def _pull_toward(ask: float, target: float, floor: float, argument_strength: str | None) -> float:
    """Pull a counter-ask an extra step toward `target` (never past `floor`),
    scaled by argument_concession_bonus. A no/weak argument leaves `ask`
    untouched; a strong one moves it noticeably closer to `target` on top of
    whatever the raw price math already gave."""
    bonus = argument_concession_bonus(argument_strength)
    if bonus <= 0.0:
        return ask
    pulled = ask - bonus * (ask - target)
    return max(floor, pulled)


def clamp_lead_time_days(supplier: dict, proposed_lead_time_days: float | None) -> int:
    """Force an LLM-proposed delivery lead time into a legal range.

    A supplier can be talked into rushing (or, in exchange for a better price,
    delaying) a delivery, but not conjuring instant shipping or stalling it
    indefinitely. Legal range is [normal lead time x LEAD_TIME_RUSH_FRACTION,
    normal lead time + LEAD_TIME_DELAY_CAP_DAYS], floored at 0 days. Returns the
    supplier's normal lead time unchanged if nothing was proposed.
    """
    base = supplier.get("lead_time_days", 0)
    if proposed_lead_time_days is None:
        return base
    fastest = max(0, math.ceil(base * LEAD_TIME_RUSH_FRACTION))
    slowest = base + LEAD_TIME_DELAY_CAP_DAYS
    return max(fastest, min(slowest, round(proposed_lead_time_days)))


def clamp_supplier_offer(
    supplier: dict,
    base_price: float,
    qty: int,
    prev_ask: float,
    proposed_price: float,
    round_num: int,
    buyer_offer: float | None = None,
    argument_strength: str | None = None,
) -> dict:
    """Force an LLM-proposed price into a legal decision.

    `proposed_price` is whatever number the LLM's reply implied it would
    settle at. Returns the same {"decision", "price"} shape as
    supplier_counter(): "accept" at the clamped price, "counter" with the
    price pulled back to a legal range, or "walk" if patience (MAX_ROUNDS) is
    spent and the proposal never cleared the floor.

    When the model wants to be more generous than what the buyer actually
    asked for (`proposed_price` at or below `buyer_offer`), that generosity
    only sometimes reaches the buyer (see generosity_roll/GENEROUS_ACCEPT_CHANCE)
    — most of the time the deal still settles at exactly `buyer_offer`, so a
    persona doesn't look reliably softer than the player's own ask.

    `argument_strength` ("none"/"weak"/"moderate"/"strong", optional) is the
    LLM's read on how compelling the buyer's case was this turn, independent of
    whatever number they offered — a well-reasoned pitch (loyalty, a bigger
    future order, matching a competitor) concedes further on a "counter" than
    an identical dollar offer with no reasoning behind it. It never overrides a
    terminal accept/walk decision or lets the price go below floor.
    """
    floor = price_floor(supplier, base_price, qty)

    if buyer_offer is not None and buyer_offer >= prev_ask - _EPS:
        return {"decision": "accept", "price": round(prev_ask, 2)}

    if buyer_offer is not None and round_num + 1 >= MAX_ROUNDS:
        if buyer_offer >= floor - _EPS:
            return {"decision": "accept", "price": round(buyer_offer, 2)}
        return {"decision": "walk", "price": round(floor, 2)}

    if buyer_offer is not None and buyer_offer >= floor - _EPS:
        if proposed_price <= buyer_offer + _EPS:
            if (
                proposed_price < buyer_offer - _EPS
                and generosity_roll(supplier, qty, round_num, buyer_offer, proposed_price) < GENEROUS_ACCEPT_CHANCE
            ):
                # this persona feels generous this turn and actually beats the buyer's own ask,
                # rather than just settling for exactly what was asked every single time
                return {"decision": "accept", "price": round(max(proposed_price, floor), 2)}
            return {"decision": "accept", "price": round(buyer_offer, 2)}
        min_counter = min(prev_ask, round(buyer_offer + 0.01, 4))
        clamped = min(prev_ask, max(min_counter, proposed_price))
        clamped = _pull_toward(clamped, min_counter, min_counter, argument_strength)
        return {"decision": "counter", "price": round(clamped, 4)}

    if proposed_price >= prev_ask - _EPS:
        return {"decision": "accept", "price": round(prev_ask, 2)}

    if round_num + 1 >= MAX_ROUNDS:
        if proposed_price >= floor - _EPS:
            return {"decision": "accept", "price": round(proposed_price, 2)}
        return {"decision": "walk", "price": round(floor, 2)}

    clamped = min(prev_ask, max(floor, proposed_price))
    clamped = _pull_toward(clamped, floor, floor, argument_strength)
    return {"decision": "counter", "price": round(clamped, 4)}


def get_supplier_reaction(
    supplier: dict,
    base_price: float,
    qty: int,
    prev_ask: float,
    round_num: int,
    message_history: list,
    player_message: str,
    hidden_quality: float | None = None,
    relationship_score: float | None = None,
) -> dict:
    """Voice the supplier's next move via the LLM, then clamp it to a legal deal.

    `message_history` is the prior turns of this session (see llm.supplier_reply);
    `player_message` is what the buyer just said. `hidden_quality` (0..1, see
    sourcing_risk.hidden_quality) is this specific batch's true condition — passed
    through so the LLM can react in character if the player probes about freshness,
    but it never changes the price math here; the game-state consequence (shorter
    shelf life) is applied separately, in the scene, at purchase time.
    `relationship_score` (0..100, see supplier_relationship_delta) is this
    supplier's trust in the buyer — the caller should already have applied it to
    `supplier`'s terms via relationship_adjusted_supplier before calling this, so
    here it only steers the LLM's tone (warmer/curter dialogue), never the price
    math twice. The LLM supplies a `reply`, a `proposed_price`, an optional
    `argument_strength` rating of the buyer's case, and an optional delivery-speed
    counter-proposal — this function is what turns those into an authoritative
    decision, by running the price through clamp_supplier_offer() (which the
    argument strength can nudge further, but never past floor) and the lead time
    through clamp_lead_time_days(), exactly as if they were haggle terms. The LLM
    cannot talk its way past the real floor/patience/lead-time math.

    Returns {"decision": "accept"|"counter"|"walk", "price": ..., "reply": str,
    "lead_time_days": int}.
    """
    import llm

    fair = fair_unit_price(supplier, base_price, qty)
    floor = price_floor(supplier, base_price, qty)
    voiced = llm.supplier_reply(
        supplier, fair, floor, qty, round_num, MAX_ROUNDS, message_history, player_message,
        hidden_quality=hidden_quality, relationship_score=relationship_score,
    )
    # The LLM reads the buyer's offer in context (units, ranges, "same as last
    # time" via message_history) far better than a regex can. Only fall back
    # to the regex when the LLM itself didn't surface a number, as a safety
    # net rather than the primary source of truth.
    buyer_offer = voiced.get("buyer_offer_price")
    if buyer_offer is None:
        buyer_offer = extract_unit_offer(player_message)
    resolved = clamp_supplier_offer(
        supplier, base_price, qty, prev_ask, voiced["proposed_price"], round_num, buyer_offer,
        argument_strength=voiced.get("argument_strength"),
    )
    lead_time_days = clamp_lead_time_days(supplier, voiced.get("proposed_lead_time_days"))
    # Only swap in a canned line if the model's own words state a number that no
    # longer matches the resolved price (the bug this guards against: dialogue
    # referencing a stale figure) — not just because the clamp adjusted the price
    # at all, which happens on almost every turn and would otherwise discard the
    # model's actual persona-flavored reply nearly every time a number is legible.
    reply = voiced["reply"]
    stated_price = extract_unit_offer(reply)
    if stated_price is not None and abs(stated_price - resolved["price"]) >= 0.005:
        if resolved["decision"] == "accept":
            reply = f"Deal. I can do ${resolved['price']:.2f}/unit."
        elif resolved["decision"] == "counter":
            reply = f"I can move, but not that far. I can do ${resolved['price']:.2f}/unit."
        else:
            reply = "That's below what I can take. I have to walk away from this one."
    return {**resolved, "reply": reply, "lead_time_days": lead_time_days}
