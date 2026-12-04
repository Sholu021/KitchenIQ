from datetime import datetime, timedelta, UTC

from sqlalchemy import event

from app.models.models import Batch, Organization, Product, Recipe, Sale, SaleItem
from app.services.ai_service import serialize_kitchen_state


def test_ai_state_serializer_eager_loads_batches_and_sale_items(db):
    organization = Organization(name="AI Serializer Query Test")
    other_organization = Organization(name="Other AI Serializer Query Test")
    db.add_all([organization, other_organization])
    db.flush()

    product = Product(
        organization_id=organization.id,
        name="Tomatoes",
        unit="kg",
        current_stock=20,
        reorder_level=5,
        cost_price=30,
        selling_price=45,
        is_finished_product=False,
    )
    other_product = Product(
        organization_id=other_organization.id,
        name="Other Tomatoes",
        unit="kg",
        current_stock=20,
        reorder_level=5,
        cost_price=30,
        selling_price=45,
        is_finished_product=False,
    )
    db.add_all([product, other_product])
    db.flush()

    recipe = Recipe(
        organization_id=organization.id,
        name="Tomato Pasta",
        yield_quantity=1,
        yield_unit="serving",
        selling_price=150,
        finished_product_id=product.id,
    )
    db.add(recipe)
    db.flush()

    now = datetime.now(UTC)
    sales = [
        Sale(
            organization_id=organization.id,
            sale_date=now - timedelta(days=index),
            total_amount=150,
            cost_of_goods_sold=45,
            gross_profit=105,
        )
        for index in range(3)
    ]
    db.add_all(sales)
    db.flush()
    db.add_all([
        SaleItem(
            sale_id=sale.id,
            recipe_id=recipe.id,
            quantity=1,
            unit_price=150,
        )
        for sale in sales
    ])
    db.add_all([
        Batch(
            organization_id=organization.id,
            product_id=product.id,
            batch_number=f"TOM-{index}",
            remaining_quantity=5,
            purchase_price=30,
        )
        for index in range(3)
    ])
    db.add(
        Batch(
            organization_id=other_organization.id,
            product_id=other_product.id,
            batch_number="OTHER-TOM",
            remaining_quantity=5,
            purchase_price=30,
        )
    )
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        state = serialize_kitchen_state(db, organization.id)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert [item["name"] for item in state["products"]] == ["Tomatoes"]
    assert len(state["active_batches"]) == 3
    assert len(state["recent_sales_30_days"]) == 3
    assert all(
        item["items"][0]["recipe_name"] == "Tomato Pasta"
        for item in state["recent_sales_30_days"]
    )
    # Organization context, products, batches (joined product), sales, and
    # select-in-loaded sale items. Relationship loading adds no per-row queries.
    assert len(statements) == 5
