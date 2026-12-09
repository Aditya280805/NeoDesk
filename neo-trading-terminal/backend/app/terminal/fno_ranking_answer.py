"""Render a saved ranking answer without inventing numbers or recalculating returns."""
from datetime import datetime
from decimal import Decimal

from app.terminal.catalogue import IST

STATE = {
    "live": "The saved ranking is within the freshness window.",
    "partial": "Coverage is partial. The result applies only to eligible calls in this saved run.",
    "stale": "This ranking is stale. The figures describe the saved run.",
    "market_closed": "The market is closed. These are the last saved results.",
}


def ranking_answer(query, result):
    metric = result["metric_definitions"][query.sort_by]["label"]
    run = result["run"]
    if not run:
        return f"No completed Covered Call ranking is available for {metric.lower()}."
    cutoff = datetime.fromisoformat(run["input_cutoff"]).astimezone(IST)
    coverage = run["coverage"]
    ranked = coverage.get("ranked", 0)
    candidates = coverage.get("candidates", 0)
    flagged = coverage.get("flagged", 0)
    match = next((row for row in run["opportunities"] if not row["flags"]
                  and row["metrics"].get(query.sort_by) is not None), None)
    state = STATE.get(result["ranking_state"], "Current ranking freshness is unavailable.")
    observation = f"Saved as of {cutoff:%d %b %Y, %H:%M:%S} IST. {ranked} of {candidates} candidates ranked, {flagged} flagged across the run."
    if match is None:
        result_text = f"No eligible calls with a usable {metric.lower()} matched the requested filters."
    else:
        value = Decimal(str(match["metrics"][query.sort_by]))
        result_text = (
            f"Highest {metric.lower()} in this query: {match['underlying']}, "
            f"₹{match['metrics']['strike']} strike, {match['expiry']} expiry, {value:.2f}% before costs."
        )
    sentences = [state, observation, result_text]
    if query.sort_by == "annualized_yield_pct":
        sentences.append("Simple annualization compares different times to expiry. It scales the observed premium yield to a year.")
    return " ".join(sentences)
