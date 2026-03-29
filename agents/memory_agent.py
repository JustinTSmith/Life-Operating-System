
from memory.store import get_recent_entries

def analyze_patterns():
    entries = get_recent_entries()

    if not entries:
        return None

    energies = [e[2] for e in entries if e[2]]

    if not energies:
        return None

    avg = sum(energies)/len(energies)

    return {"avg_energy":avg}
