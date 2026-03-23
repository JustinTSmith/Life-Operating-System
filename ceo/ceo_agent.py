
from ceo.weekly_review import weekly_review
from ceo.strategy_engine import generate_strategy

def run_ceo():
    review = weekly_review()
    strat = generate_strategy(review)

    print("\n=== CEO STRATEGY ===")
    print(strat)
