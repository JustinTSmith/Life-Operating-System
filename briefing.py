
from agents.identity_agent import get_identity
from agents.planning_agent import get_plan
from agents.reality_agent import get_reality
from agents.operator_agent import build_briefing
from integrations.telegram import send_telegram

def main(return_text=False):
    identity = get_identity()
    plan = get_plan()
    reality = get_reality()

    briefing = build_briefing(identity, plan, reality)

    print("\n=== DAILY OPERATOR BRIEFING ===\n")
    print(briefing)

    send_telegram(briefing)

    if return_text:
        return briefing

if __name__ == "__main__":
    main()
