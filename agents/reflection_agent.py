
from datetime import datetime

def ask_reflection():
    return {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "energy": int(input("Energy 1-10: ") or 0),
        "completed": input("Completed: "),
        "food": input("Food: "),
        "mood": input("Mood: ")
    }
