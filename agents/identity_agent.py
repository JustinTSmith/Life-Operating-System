
import os, re

def get_identity():
    path = os.getenv("LIFEOS_PATH") + "/Identity/current.md"

    try:
        content = open(path).read()
    except:
        return {"primary":"Unknown","rules":[]}

    primary = "Unknown"
    rules = []

    for line in content.splitlines():
        if "Recovery Operator" in line:
            primary = "Recovery Operator"
        if "Guiding Rule" in line:
            continue
        if ">" not in line and len(line.strip()) > 5:
            rules.append(line.strip())

    return {"primary":primary,"rules":rules[:2]}
