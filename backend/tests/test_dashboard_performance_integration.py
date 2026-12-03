from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1.dashboard import executive_summary
from app.models.models import Product
from app.services.dashboard_service import _measure_dashboard_phase


def test_dashboard_phase_helper_logs_elapsed_time(caplog):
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
