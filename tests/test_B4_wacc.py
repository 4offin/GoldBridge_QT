"""B4 — WACC block tests (synthetic inputs, offline)."""
import pytest

from rdcf.blocks import wacc as b4
from rdcf.models import MissingDataError
from tests.test_B3_assumptions import BASE, LATEST, make_fund, make_market

TAX = (0.18 + 0.17 + 0.18) / 3
BETA_U = 1.10 / (1 + (1 - TAX) * 15000 / 210000)    # relevers to 1.10


def test_relever_formula():
    assert b4.relever_beta(1.0, 0.25, 50, 100) == pytest.approx(1.375)
    assert b4.relever_beta(0.8, 0.25, 0, 100) == pytest.approx(0.8)


def test_golden_wacc():
    w = b4.compute(make_fund(), make_market(beta_u=BETA_U), TAX)
    assert w.market_cap == pytest.approx(210000)
    assert w.debt == 15000 and w.cash == 15000
    assert w.levered_beta == pytest.approx(1.10)
    assert w.cost_of_equity == pytest.approx(0.09150)
    assert w.kd_pretax == pytest.approx(0.04) and w.average_debt == pytest.approx(15000)
    assert w.kd_aftertax == pytest.approx(0.04 * (1 - TAX))
    expected = 0.09150 * 210000 / 225000 + 0.04 * (1 - TAX) * 15000 / 225000
    assert w.wacc == pytest.approx(expected, abs=1e-12)
    assert w.flags == []


def test_zero_debt_no_kd():
    latest = dict(LATEST, debt=0)
    annual = {k: dict(v) for k, v in BASE.items() if k != "interest"}   # interest not needed
    w = b4.compute(make_fund(annual, latest), make_market(beta_u=1.0), TAX)
    assert w.kd_pretax is None and w.kd_aftertax is None
    assert w.weight_debt == 0 and w.weight_equity == 1
    assert w.wacc == pytest.approx(0.042 + 1.0 * 0.045)


def test_interest_missing_with_debt_stops():
    annual = {k: dict(v) for k, v in BASE.items() if k != "interest"}
    with pytest.raises(MissingDataError, match="interest expense"):
        b4.compute(make_fund(annual), make_market(beta_u=BETA_U), TAX)


def test_missing_shares_stops():
    latest = {k: v for k, v in LATEST.items() if k != "diluted_shares"}
    with pytest.raises(MissingDataError):
        b4.compute(make_fund(latest=latest), make_market(), TAX)


def test_flags_kd_band_and_few_firms():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["interest"][2025] = 2000     # Kd = 13.3% > Rf + 6pp
    w = b4.compute(make_fund(annual), make_market(beta_u=BETA_U, firms=5), TAX)
    assert any("check cost of debt" in f for f in w.flags)
    assert any("5 firms" in f for f in w.flags)
    annual["interest"][2025] = 300      # Kd = 2% < Rf - 1pp
    w = b4.compute(make_fund(annual), make_market(beta_u=BETA_U), TAX)
    assert any("check cost of debt" in f for f in w.flags)
