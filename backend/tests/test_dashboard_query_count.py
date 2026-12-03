from sqlalchemy import event

from app.models.models import Organization
from app.services.analytics_service import demand_forecast

from test_dashboard_performance_regressions import _product


def test_demand_forecast_select_count_does_not_grow_with_product_count(db):
    organization = Organization(name="Forecast Query Count Test")
    db.add(organization)
    db.flush()

    for index in range(25):
        _product(db, organization.id, f"Ingredient {index:02d}")
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = demand_forecast(db, organization.id)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 25
    assert len(statements) == 2
