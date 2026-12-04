from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1.dashboard import executive_summary
from app.models.models import Product
from app.services.dashboard_service import _measure_dashboard_phase


def test_dashboard_phase_helper_logs_elapsed_time(caplog, monkeypatch):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    with caplog.at_level("INFO", logger="app.services.dashboard_service"):
        result = _measure_dashboard_phase(
            "inventory_valuation",
            lambda: {"inventory_value": 10.0},
        )

    assert result == {"inventory_value": 10.0}
    assert "DASHBOARD_PHASE phase=inventory_valuation elapsed_ms=" in caplog.text


def test_executive_summary_query_count_with_real_services_and_tenant_scope(
    db,
    seed_test_data,
):
    org_a_id = seed_test_data["org_a_id"]
    org_b_id = seed_test_data["org_b_id"]

    db.add_all(
        [
            Product(
                organization_id=org_a_id,
                name="Org A Flour",
                unit="kg",
                current_stock=5,
                reorder_level=0,
                cost_price=2,
            ),
            Product(
                organization_id=org_b_id,
                name="Org B Flour",
                unit="kg",
                current_stock=500,
                reorder_level=0,
                cost_price=50,
            ),
        ]
    )
    db.commit()

    statements = []

    def count_selects(
        conn,
        cursor,
        statement,
        parameters,
        context,
        executemany,
    ):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            statements.append(statement)

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", count_selects)
    try:
        result = executive_summary(
            db=db,
            current_user=SimpleNamespace(organization_id=org_a_id),
        )
    finally:
        event.remove(bind, "before_cursor_execute", count_selects)

    # Exercise the complete endpoint calculation: inventory valuation,
    # low-stock lookup, cash-flow summary, gross-margin trend and turnover
    # all execute against the real SQLite test database (none are mocked).
    assert len(statements) == 13

    # Org B's product must not leak into Org A's executive metrics.
    assert result["total_products"] == 1
    assert result["inventory_value"] == 10.0
    assert result["low_stock_products"] == 0



def test_inventory_valuation_subphases_preserve_fefo_result(
    db, seed_test_data, caplog, monkeypatch
):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    from datetime import date, datetime, timedelta

    from app.models.models import Batch, Product
    from app.services.analytics_service import calculate_inventory_value

    organization_id = seed_test_data["org_a_id"]
    product = Product(
        organization_id=organization_id,
        name="FEFO Test Flour",
        unit="kg",
        current_stock=10,
        cost_price=2,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    legacy_finished_product = Product(
        organization_id=organization_id,
        name="Legacy Finished Item",
        unit="each",
        current_stock=3,
        cost_price=4,
        is_finished_product=True,
    )
    other_org_product = Product(
        organization_id=seed_test_data["org_b_id"],
        name="Other Tenant Product",
        unit="kg",
        current_stock=500,
        cost_price=50,
        is_finished_product=False,
    )
    db.add_all([legacy_finished_product, other_org_product])
    db.flush()

    db.add_all(
        [
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="FEFO-OLDER",
                expiry_date=date.today() + timedelta(days=2),
                quantity=4,
                remaining_quantity=4,
                purchase_price=3,
                received_at=datetime.now(),
            ),
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="FEFO-LATER",
                expiry_date=date.today() + timedelta(days=10),
                quantity=10,
                remaining_quantity=10,
                purchase_price=5,
                received_at=datetime.now(),
            ),
        ]
    )
    db.commit()

    with caplog.at_level("INFO", logger="app.services.analytics_service"):
        result = calculate_inventory_value(db=db, organization_id=organization_id)

    # Batch quantities exceed the product ledger, so FEFO valuation is
    # capped at 10 units. Legacy finished stock uses cost_price, and the
    # other tenant's product must not contribute to any total.
    assert result == {
        "inventory_value": 54.0,
        "raw_material_value": 42.0,
        "finished_goods_value": 12.0,
        "active_batches": 2,
        "total_units": 13.0,
    }

    for phase in (
        "product_query_execute",
        "product_result_fetch",
        "batch_query_execute",
        "batch_result_fetch",
        "batch_grouping",
        "fefo_valuation",
    ):
        assert (
            f"INVENTORY_VALUATION_PHASE phase={phase} elapsed_ms="
            in caplog.text
        )


def test_inventory_health_diagnostics_cover_component_phases(
    db, seed_test_data, caplog, monkeypatch
):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    from app.services.analytics_service import calculate_inventory_health_score

    organization_id = seed_test_data["org_a_id"]

    with caplog.at_level("INFO", logger="app.services.analytics_service"):
        result = calculate_inventory_health_score(
            db=db,
            organization_id=organization_id,
            low_stock_products=[],
        )

    assert result["score"] == 100
    assert result["grade"] == "A"

    for phase in (
        "expiring_batches",
        "expiring_query_fetch",
        "expiring_result_build",
        "dead_stock",
        "dead_stock_query_execute",
        "dead_stock_result_fetch",
        "dead_stock_processing",
        "inventory_health",
        "forecast_products_fetch",
        "consumption_aggregation",
        "forecast_calculation",
        "status_classification",
        "health_score_calculation",
    ):
        assert (
            f"INVENTORY_HEALTH_PHASE phase={phase} elapsed_ms="
            in caplog.text
        )


def test_dead_stock_query_filters_by_calendar_date_without_changing_results(
    db, seed_test_data, caplog, monkeypatch
):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    from datetime import date, datetime, time, timedelta, UTC

    from app.models.models import Batch, Product
    from app.services.analytics_service import get_dead_stock

    organization_id = seed_test_data["org_a_id"]
    today = date.today()
    product = Product(
        organization_id=organization_id,
        name="Dead Stock Boundary Test",
        unit="kg",
        current_stock=10,
        reorder_level=0,
        cost_price=2,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    cutoff_day = today - timedelta(days=30)
    db.add_all(
        [
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="DEAD-STOCK-30-DAY",
                expiry_date=today + timedelta(days=60),
                quantity=4,
                remaining_quantity=4,
                purchase_price=3,
                received_at=datetime.combine(
                    cutoff_day, time(12, 0), tzinfo=UTC
                ),
            ),
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="DEAD-STOCK-29-DAY",
                expiry_date=today + timedelta(days=60),
                quantity=6,
                remaining_quantity=6,
                purchase_price=5,
                received_at=datetime.combine(
                    today - timedelta(days=29), time(12, 0), tzinfo=UTC
                ),
            ),
        ]
    )
    db.commit()

    with caplog.at_level("INFO", logger="app.services.analytics_service"):
        result = get_dead_stock(db=db, organization_id=organization_id)

    assert len(result) == 1
    assert result[0]["product"] == "Dead Stock Boundary Test"
    assert result[0]["batch_number"] == "DEAD-STOCK-30-DAY"
    assert result[0]["remaining_quantity"] == 4
    assert result[0]["purchase_price"] == 3
    assert result[0]["inventory_value"] == 12
    assert result[0]["days_in_stock"] == 30
    assert result[0]["expiry_date"] == today + timedelta(days=60)
    assert "dead_stock_query_execute" in caplog.text
    assert "dead_stock_result_fetch" in caplog.text



def test_performance_diagnostics_require_explicit_opt_in(monkeypatch):
    from app.core.performance_diagnostics import diagnostics_enabled

    monkeypatch.delenv("ENABLE_PERFORMANCE_DIAGNOSTICS", raising=False)
    assert diagnostics_enabled() is False

    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    assert diagnostics_enabled() is True


def test_db_roundtrip_diagnostic_returns_404_when_disabled(monkeypatch):
    import pytest
    from fastapi import HTTPException

    from app.api.v1.dashboard import diagnostic_db_roundtrip

    monkeypatch.delenv("ENABLE_PERFORMANCE_DIAGNOSTICS", raising=False)
    with pytest.raises(HTTPException) as exc_info:
        diagnostic_db_roundtrip()

    assert exc_info.value.status_code == 404
