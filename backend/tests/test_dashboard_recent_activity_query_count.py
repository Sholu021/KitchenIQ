from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1.dashboard import recent_activity
from app.models.models import (
    InventoryTransaction,
    Organization,
    Product,
    Sale,
)


def test_recent_activity_uses_three_org_scoped_queries(db):
    organization = Organization(name="Recent Activity Test")
    other_organization = Organization(name="Other Recent Activity Test")
    db.add_all([organization, other_organization])
    db.flush()
    organization_id = organization.id
    other_organization_id = other_organization.id

    product = Product(
        organization_id=organization_id,
        name="Tomatoes",
        unit="kg",
        current_stock=12,
        reorder_level=2,
        cost_price=20,
        selling_price=30,
        is_finished_product=False,
    )
    other_product = Product(
        organization_id=other_organization_id,
        name="Other Tomatoes",
        unit="kg",
        current_stock=12,
        reorder_level=2,
        cost_price=20,
        selling_price=30,
        is_finished_product=False,
    )
    db.add_all([product, other_product])
    db.flush()

    now = datetime(2026, 12, 3, 10, 0, 0)
    db.add_all([
        Sale(
            organization_id=organization_id,
            sale_date=now - timedelta(minutes=5),
            total_amount=450,
        ),
        Sale(
            organization_id=other_organization_id,
            sale_date=now,
            total_amount=999,
        ),
        InventoryTransaction(
            organization_id=organization_id,
            product_id=product.id,
            transaction_type="STOCK_OUT",
            quantity=-2,
            created_at=now,
        ),
        InventoryTransaction(
            organization_id=other_organization_id,
            product_id=other_product.id,
            transaction_type="STOCK_IN",
            quantity=10,
            created_at=now + timedelta(minutes=1),
        ),
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = recent_activity(
            db=db,
            current_user=SimpleNamespace(organization_id=organization_id),
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 2
    assert result[0]["type"] == "inventory"
    assert result[0]["title"] == "Stock Used"
    assert result[0]["subtitle"] == "Tomatoes"
    assert result[1]["type"] == "sale"
    assert result[1]["amount"] == 450.0
    assert len(statements) == 3
