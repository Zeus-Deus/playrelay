"""A replaceable, observation-only policy for the Signal Garden sample."""


def decide(view: dict, order: int = 0) -> dict | None:
    if view["driver"] != "agent" or view["goal"]:
        return None
    if view["ui"]["menu"]:
        return {"action": "menu"}
    visible = view["entities"]
    pending = [entity for entity in visible if entity["kind"] == "beacon" and not entity["active"]]
    if pending:
        target = next((e for e in pending if e["in_range"]), pending[order % len(pending)])
    else:
        target = next(entity for entity in visible if entity["kind"] == "gate")
    return {"action": "interact" if target["in_range"] else "approach", "target": target["id"]}
