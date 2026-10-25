import pytest

from app.costs.model import GB, TB, StorageRates, cost_report


def test_hand_calculated_cost_and_energy() -> None:
    """2 ТБ: 2048 ГБ · 2 руб = 4096 руб/мес; 2 ТБ · 6 Вт · 8760 ч / 1000 · 1.5 = 157.68 кВт·ч/год."""
    rates = StorageRates(rub_per_gb_month=2.0, w_per_tb=6.0, pue=1.5)
    assert rates.monthly_cost_rub(2 * TB) == pytest.approx(4096.0)
    assert rates.annual_energy_kwh(2 * TB) == pytest.approx(157.68)


def test_report_shares_and_redundant_cost() -> None:
    rates = StorageRates(1.0, 10.0, 1.0)
    report = cost_report(rates, total_bytes=100 * GB, redundant_bytes=25 * GB, dark_bytes=10 * GB)
    assert report.redundant_share == 0.25 and report.dark_share == 0.1
    assert report.monthly_cost_rub == pytest.approx(100.0)
    assert report.redundant_monthly_rub == pytest.approx(25.0)
    assert report.redundant_annual_kwh == pytest.approx(report.annual_energy_kwh / 4)


def test_empty_storage_and_invalid_input() -> None:
    report = cost_report(StorageRates(1, 1), 0, 0, 0)
    assert report.redundant_share == 0.0 and report.monthly_cost_rub == 0.0
    with pytest.raises(ValueError, match="не может превышать"):
        cost_report(StorageRates(1, 1), 10, 20, 0)
    with pytest.raises(ValueError, match="некорректны"):
        StorageRates(-1, 1)
    with pytest.raises(ValueError, match="некорректны"):
        StorageRates(1, 1, pue=0.5)
