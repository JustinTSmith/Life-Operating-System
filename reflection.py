
from agents.reflection_agent import ask_reflection
from memory.store import init_db, save_entry
from agents.memory_agent import analyze_patterns

def main():
    init_db()
    entry = ask_reflection()
    save_entry(entry)

    insight = analyze_patterns()

    print("\n=== MEMORY INSIGHT ===")
    print(insight)

if __name__ == "__main__":
    main()
