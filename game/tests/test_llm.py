"""Headless tests for llm.py's pure prompt-building (no network calls)."""

import llm

SUP = {"name": "Test Farm", "persona": "Maria, warm and chatty."}


def test_system_prompt_omits_relationship_lines_when_score_is_none():
    prompt = llm._system_prompt(SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9)
    assert "history with this specific buyer" not in prompt


def test_system_prompt_reflects_a_trusted_relationship():
    prompt = llm._system_prompt(
        SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9, relationship_score=90,
    )
    assert "trusted regulars" in prompt


def test_system_prompt_reflects_a_hostile_relationship():
    prompt = llm._system_prompt(
        SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9, relationship_score=5,
    )
    assert "bad history" in prompt


def test_system_prompt_is_neutral_at_default_relationship():
    prompt = llm._system_prompt(
        SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9, relationship_score=50,
    )
    assert "no strong history" in prompt


def test_system_prompt_never_leaks_the_raw_relationship_number():
    prompt = llm._system_prompt(
        SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9, relationship_score=15.0,
    )
    assert "15" not in prompt


def test_system_prompt_forbids_promising_terms_other_than_price_and_lead_time():
    # price and (now) lead time are legitimately negotiable and clamped by
    # negotiation.py; quantity and quality are not, so the model must be told
    # not to narrate concessions on those (bonus units, a quality upgrade) that
    # nothing in the deterministic layer would actually apply.
    prompt = llm._system_prompt(SUP, fair_price=1.0, floor=0.8, qty=10, round_num=0, max_rounds=9)
    assert "ONLY things you can actually negotiate" in prompt
    assert "bonus" in prompt or "extra units" in prompt


# ---- customer-side (buyer at the window) prompt ----

CUST = {"name": "Foodie", "persona": "a discerning foodie."}


def test_customer_prompt_states_the_list_price_and_ceiling():
    prompt = llm._customer_system_prompt(
        CUST, "Ramen", list_price=6.50, ceiling=9.00, round_num=0, max_rounds=4,
    )
    assert "$6.50" in prompt
    assert "$9.00" in prompt
    assert "Ramen" in prompt


def test_customer_prompt_voices_the_persona():
    prompt = llm._customer_system_prompt(
        CUST, "Ramen", list_price=6.50, ceiling=9.00, round_num=0, max_rounds=4,
    )
    assert "discerning foodie" in prompt


def test_customer_prompt_forbids_paying_above_the_ceiling():
    prompt = llm._customer_system_prompt(
        CUST, "Ramen", list_price=6.50, ceiling=9.00, round_num=0, max_rounds=4,
    )
    assert "never" in prompt.lower() and "ceiling" in prompt.lower()
