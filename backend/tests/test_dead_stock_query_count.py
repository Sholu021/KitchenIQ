from datetime import datetime, timedelta, timezone

from sqlalchemy import event

from app.models.models import Batch, Organization, Product
from app.services.analytics_service import get_dead_stock


def test_dead_stock_eager_loads_products_without_per_batch_selects(db):
    organization = Organization(name="Dead Stock Query Count Test")
    db.add(organization)
    db.flush()
    organization_id = organization.id

    product = Product(
        organization_id=organization_id,
        name="Aged Coffee Beans",
        unit="kg",
        current_stock=10,
        cost_price=100,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    received_at = datetime.now(timezone.utc) - timedelta(days=45)
    db.add_all([
        Batch(
            organization_id=organization_id,
            product_id=product.id,
            batch_number=f"AGED-{index}",
            quantity=2,
            remaining_quantity=2,
            purchase_price=80,
            received_at=received_at,
        )
        for index in range(12)
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = get_dead_stock(db, organization_id, days=30)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 12
    assert {item["product"] for item in result} == {"Aged Coffee Beans"}
    assert len(statements) == 1
