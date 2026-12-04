from datetime import datetime, UTC
from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1 import dashboard
from app.models.models import Organization, Product, Sale
from app.services import analytics_service


def test_executive_summary_uses_one_sales_aggregate_and_keeps_tenant_scope(db, monkeypatch):
    organization = Organization(name="Executive Summary Query Test")
    other_organization = Organization(name="Other Executive Summary Query Test")
    db.add_all([organization, other_organization])
    db.flush()

    db.add_all([
        Product(
            organization_id=organization.id,
            name="Rice",
            unit="kg",
            current_stock=10,
            reorder_level=2,
            cost_price=40,
            selling_price=60,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=datetime.now(UTC),
            total_amount=500,
            cost_of_goods_sold=150,
            gross_profit=350,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=datetime.now(UTC),
            total_amount=999,
            cost_of_goods_sold=1,
            gross_profit=998,
        ),
    ])
    db.commit()

    monkeypatch.setattr(
        dashboard,
        "calculate_inventory_value",
        lambda db, organization_id: {"inventory_value": 1000.0},
    )
    monkeypatch.setattr(
        dashboard,
        "get_low_stock_products",
        lambda db, organization_id: [],
    )
    monkeypatch.setattr(
        dashboard.BusinessHealthService,
        "business_health",
        lambda db, organization_id: {
            "score": 90,
            "grade": "A",
            "status": "Excellent",
        },
    )
    monkeypatch.setattr(
        dashboard,
        "get_inventory_turnover",
        lambda db, organization_id: {"inventory_turnover": 1.5},
    )

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = dashboard.executive_summary(
            db=db,
            current_user=SimpleNamespace(organization_id=organization.id),
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result["revenue"] == 500.0
    assert result["profit"] == 350.0
    assert result["total_orders"] == 1
    assert result["average_order_value"] == 500.0
    assert result["food_cost_percentage"] == 30.0
    # Organization lookup, sales aggregate, today's wastage, product count,
    # active batch count, and pending purchase-order count.
    assert len(statements) == 6


def test_inventory_health_score_reuses_supplied_low_stock_result(db, monkeypatch):
    supplied_low_stock = [{"id": 10}, {"id": 11}]

    def unexpected_low_stock_query(*args, **kwargs):
        raise AssertionError("low-stock query should be reused, not repeated")

    monkeypatch.setattr(
        analytics_service,
        "get_low_stock_products",
        unexpected_low_stock_query,
    )
    monkeypatch.setattr(
        analytics_service,
        "get_expiring_batches",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        analytics_service,
        "get_dead_stock",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        analytics_service,
        "inventory_health",
        lambda **kwargs: {"products": []},
    )

    result = analytics_service.calculate_inventory_health_score(
        db=db,
        organization_id=1,
        low_stock_products=supplied_low_stock,
    )

    assert result["low_stock"] == 2
    assert result["score"] == 84
