from datetime import date, datetime, timedelta, UTC
from types import SimpleNamespace

from sqlalchemy import event

from app.models.models import Batch, Organization, Product, PurchaseOrder, Sale, Supplier
from app.services import analytics_service, dashboard_service


def test_expiring_batches_eager_loads_products_in_one_select(db):
    organization = Organization(name="Expiry Eager Load Test")
    db.add(organization)
    db.flush()

    product = Product(
        organization_id=organization.id,
        name="Milk",
        unit="litre",
        current_stock=12,
        reorder_level=2,
    )
    db.add(product)
    db.flush()

    db.add_all([
        Batch(
            organization_id=organization.id,
            product_id=product.id,
            batch_number=f"MILK-{index}",
            expiry_date=date.today() + timedelta(days=index),
            remaining_quantity=2,
            purchase_price=30,
        )
        for index in (1, 2, 3)
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = analytics_service.get_expiring_batches(
            db=db,
            organization_id=organization.id,
            days=7,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 3
    assert {item["product_name"] for item in result} == {"Milk"}
    assert len(statements) == 2  # organization lookup + eager-loaded batch/product query


def test_dashboard_overview_uses_one_po_and_one_sales_aggregate(db, monkeypatch):
    organization = Organization(name="Dashboard Overview Aggregate Test")
    db.add(organization)
    db.flush()

    supplier = Supplier(
        organization_id=organization.id,
        name="Overview Test Supplier",
        email="overview-supplier@example.com",
    )
    db.add(supplier)
    db.flush()

    db.add_all([
        PurchaseOrder(
            organization_id=organization.id,
            supplier_id=supplier.id,
            po_number=f"OVERVIEW-{status}",
            status=status,
        )
        for status in ("DRAFT", "PENDING_APPROVAL", "SENT")
    ])

    now = datetime.now(UTC)
    db.add_all([
        Sale(
            organization_id=organization.id,
            sale_date=now - timedelta(minutes=2),
            total_amount=100,
            gross_profit=40,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=now + timedelta(hours=1),
            total_amount=900,
            gross_profit=360,
        ),
    ])
    db.commit()

    monkeypatch.setattr(
        dashboard_service,
        "calculate_inventory_value",
        lambda **kwargs: {
            "inventory_value": 1000.0,
            "active_batches": 2,
            "total_units": 10.0,
        },
    )
    monkeypatch.setattr(
        dashboard_service,
        "get_low_stock_products",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        dashboard_service,
        "calculate_inventory_health_score",
        lambda **kwargs: {"score": 95, "grade": "A"},
    )
    monkeypatch.setattr(
        dashboard_service,
        "unread_count",
        lambda **kwargs: 4,
    )

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = dashboard_service.dashboard_overview(
            db=db,
            organization_id=organization.id,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result["purchase_orders"] == {
        "draft": 1,
        "pending_approval": 1,
        "sent": 1,
    }
    assert result["sales"]["today"] == 100
    assert result["sales"]["this_week"] == 100
    assert result["sales"]["this_month"] == 100
    assert result["sales"]["orders_today"] == 1
    # Preserve the existing all-time gross-profit behavior, including future-dated rows.
    assert result["sales"]["gross_profit"] == 400
    # One conditional PO aggregate and one conditional sales aggregate.
    assert len(statements) == 3  # organization lookup + PO aggregate + sales aggregate
