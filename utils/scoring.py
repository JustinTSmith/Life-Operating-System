
def score_task(task, identity, memory):
    score = len(task)

    if "diet" in task.lower():
        score += 5
    if "training" in task.lower():
        score += 4

    if memory and memory.get("avg_energy",7) < 5:
        score -= 3

    return score
