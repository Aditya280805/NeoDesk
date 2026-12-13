import pytest

from app.terminal.fno_live_rankings import page
from app.terminal.fno_ranking_read import RankingQuestion
from app.terminal.options_evals import load_ranking_run


@pytest.mark.parametrize("message, field, value", [
    ("best calls", "sort_by", "annualized_yield_pct"),
    ("under 30 days", "max_days", 30),
    ("on my holdings", "holdings_only", True),
    ("I own these", "holdings_only", True),
    ("owned shares", "holdings_only", True),
    ("safest calls", "sort_by", "downside_cushion_pct"),
    ("cushion", "sort_by", "downside_cushion_pct"),
    ("less likely to be called", "sort_by", "prob_called"),
    ("won't get called", "sort_by", "prob_called"),
    ("least likely to be called away", "sort_by", "prob_called"),
    ("if assigned", "sort_by", "if_called_return_pct"),
    ("risk-adjusted", "sort_by", "risk_adjusted_yield"),
    ("covered calls on RELIANCE", "underlying", "RELIANCE"),
])
def test_phrases(message, field, value):
    assert getattr(RankingQuestion(message=message).ranking_query(), field) == value


def view(**filters):
    return page(load_ranking_run(), 0, 10, None, None, "prob_called", False, **filters)


def test_filters_and_private_holdings():
    assert [r["underlying"] for r in view()["opportunities"]] == ["BETA", "ALPHA"]
    for filters in [dict(max_days=30), dict(min_days=8), dict(min_cushion_pct=3),
                    dict(max_prob_called=".3"), dict(min_liquidity=70)]:
        result = view(**filters)
        assert result["total"] == sum(result["filter_exclusions"].values()) == 1
    holdings = {"ALPHA": dict(held_shares="300", free_shares="100", additional_lots=1),
                "BETA": dict(held_shares="500", free_shares="0", additional_lots=0)}
    result = view(holdings_only=True, holdings=holdings)
    assert result["filter_exclusions"] == {"insufficient_shares": 1}
    assert result["opportunities"][0]["lots_coverable"] == 1
    assert view(holdings_only=True)["filter_exclusions"] == {"coverage_unknown": 2}
    run = load_ranking_run()
    run["opportunities"][0]["metrics"]["prob_called"] = None
    result = page(run, 0, 10, None, None, "prob_called", False, max_prob_called=1)
    assert result["filter_exclusions"] == {"max_prob_called": 1}


def test_clean_rows_rank_before_soft_flagged_and_blocked():
    run = load_ranking_run()
    alpha, beta = run["opportunities"][0], run["opportunities"][1]
    assert float(alpha["metrics"]["annualized_yield_pct"]) > float(beta["metrics"]["annualized_yield_pct"])
    alpha["flags"] = ["wide_spread"]
    result = page(run, 0, 10, None, None, "annualized_yield_pct", True)
    order = [(r["underlying"], r["blocked"], bool(r["flags"])) for r in result["opportunities"]]
    assert order[0][0] == "BETA", order
    assert order[1][0] == "ALPHA" and not order[1][1], order
    assert all(row[1] for row in order[2:]), order
