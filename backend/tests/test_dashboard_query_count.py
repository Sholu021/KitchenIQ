from sqlalchemy import event

from app.models.models import Organization
from app.services.analytics_service import demand_forecast

from app.models.models import Product


def test_demand_forecast_select_count_does_not_grow_with_product_count(db):
    organization = Organization(name="Forecast Query Count Test")
    db.add(organization)
    db.flush()
    organization_id = organization.id

    db.add_all([
        Product(
            organization_id=organization_id,
            name=f"Ingredient {index:02d}",
            unit="kg",
            current_stock=20,
            reorder_level=2,
            cost_price=10,
            selling_price=15,
            is_finished_product=False,
        )
        for index in range(25)
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = demand_forecast(db, organization_id)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 25
    assert len(statements) == 2
