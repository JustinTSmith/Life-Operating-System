
import os

def get_plan():
    base = os.getenv("LIFEOS_PATH")
    try:
        goals = open(base + "/Goals/active.md").read().splitlines()
        goals = [g for g in goals if g.startswith("-")]
    except:
        goals = []

    return {
        "priorities": [g.replace("-","").strip() for g in goals][:3]
    }
