from datetime import timedelta

from sqlalchemy import event

from app.models.models import Batch, Organization, Product
from app.services.dashboard_service import (
    get_expired_items,
    get_expiring_items,
    get_ist_today,
)


def _seed_expiry_batches(db, expiry_date):
    organization = Organization(name="Expiry Query Test")
    db.add(organization)
    db.flush()

    products = [
        Product(
            organization_id=organization.id,
            name=f"Ingredient {index}",
            unit="kg",
            current_stock=10,
            reorder_level=2,
            cost_price=5,
            selling_price=8,
            is_finished_product=False,
        )
        for index in range(3)
    ]
    db.add_all(products)
    db.flush()

    batches = [
        Batch(
            organization_id=organization.id,
            product_id=product.id,
            batch_number=f"BATCH-{index}",
            expiry_date=expiry_date,
            quantity=5,
            remaining_quantity=4,
            purchase_price=5,
        )
        for index, product in enumerate(products)
    ]
    db.add_all(batches)
    db.flush()
    # Ensure Product instances are not already in the identity map; otherwise
    # lazy many-to-one loads can be hidden by the test fixture's cached objects.
    db.expunge_all()
    return organization.id


def _count_queries(db, operation):
    statements = []

    def before_cursor_execute(
        connection,
        cursor,
        statement,
        parameters,
        context,
        executemany,
    ):
        statements.append(statement)

    event.listen(db.bind, "before_cursor_execute", before_cursor_execute)
    try:
        result = operation()
    finally:
        event.remove(db.bind, "before_cursor_execute", before_cursor_execute)

    return result, statements


def test_get_expiring_items_eager_loads_products_without_n_plus_one(db):
    today = get_ist_today()
    organization_id = _seed_expiry_batches(db, today + timedelta(days=3))

    result, statements = _count_queries(
        db,
        lambda: get_expiring_items(db, organization_id),
    )

    assert len(result) == 3
    assert [item["name"] for item in result] == [
        "Ingredient 0",
        "Ingredient 1",
        "Ingredient 2",
    ]
    assert len(statements) == 1


def test_get_expired_items_eager_loads_products_without_n_plus_one(db):
    today = get_ist_today()
    organization_id = _seed_expiry_batches(db, today - timedelta(days=3))

    result, statements = _count_queries(
        db,
        lambda: get_expired_items(db, organization_id),
    )

    assert result["count"] == 3
    assert len(result["items"]) == 3
    assert [item["name"] for item in result["items"]] == [
        "Ingredient 0",
        "Ingredient 1",
        "Ingredient 2",
    ]
    assert len(statements) == 2
