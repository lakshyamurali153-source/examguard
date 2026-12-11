"""Integrity score = 100 minus points from each rule. Also returns each rule's contribution."""
import config


def score_session(events):
    """events = list of dicts with event_type and status."""
    rules, total = [], 0.0
    for etype, weight in config.SCORE_WEIGHTS.items():
        confirmed = sum(1 for e in events if e["event_type"] == etype and e["status"] == "CONFIRMED")
        uncertain = sum(1 for e in events if e["event_type"] == etype and e["status"] == "UNCERTAIN")
        points = (confirmed + uncertain * config.UNCERTAIN_FACTOR) * weight
        points = round(min(points, config.MAX_PER_RULE), 1)
        total += points
        rules.append({"event_type": etype, "confirmed": confirmed, "uncertain": uncertain,
                      "weight": weight, "contribution": points})
    score = max(0.0, round(100 - total, 1))
    risk = "LOW" if score >= 80 else "MEDIUM" if score >= 50 else "HIGH"
    return {"config_version": config.SCORING_VERSION, "score": score, "risk": risk,
            "total_deduction": round(total, 1), "rules": rules}
