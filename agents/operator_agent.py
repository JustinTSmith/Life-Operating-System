
from utils.scoring import score_task
from agents.memory_agent import analyze_patterns
from utils.personality import apply_operator_personality

def build_briefing(identity, plan, reality):
    memory = analyze_patterns()

    tasks = plan["priorities"] + reality["reminders_today"]

    scored = [(t, score_task(t, identity, memory)) for t in tasks]
    scored.sort(key=lambda x: x[1], reverse=True)

    one = scored[0][0] if scored else "Define priority"

    if memory and memory.get("avg_energy",7) < 5:
        note = "Protect energy. Reduce load."
        supporting = [one]
    else:
        note = "Execute with discipline."
        supporting = [t[0] for t in scored[1:3]]

    raw = f"""
🧠 IDENTITY
{identity['primary']}

🎯 ONE THING
{one}

📌 SUPPORT
{chr(10).join("- "+s for s in supporting)}

⚡ NOTE
{note}
"""

    return apply_operator_personality(raw)
