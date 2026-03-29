
from memory.store import get_recent_entries

def weekly_review():
    entries = get_recent_entries(7)
    return {"entries":entries}
