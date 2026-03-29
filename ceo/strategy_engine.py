
def generate_strategy(review):
    entries = review.get("entries",[])

    if not entries:
        return {"mode":"BASELINE"}

    energies = [e[2] for e in entries if e[2]]

    avg = sum(energies)/len(energies) if energies else 5

    if avg < 5:
        return {"mode":"RECOVERY","directive":"Reduce load"}
    else:
        return {"mode":"BUILD","directive":"Expand output"}
