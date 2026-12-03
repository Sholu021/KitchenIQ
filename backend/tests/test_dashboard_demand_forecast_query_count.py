from types import SimpleNamespace

from sqlalchemy import event

from app.models.models import Organization, Product
from app.api.v1.dashboard import demand_forecast as dashboard_demand_forecast


def test_dashboard_demand_forecast_reuses_grouped_service_and_preserves_response(db):
    organization = Organization(name="Dashboard Forecast Route Test")
    db.add(organization)
    db.flush()
    organization_id = organization.id

    db.add_all([
        Product(
            organization_id=organization_id,
            name=f"Forecast Product {index:02d}",
            unit="kg",
            current_stock=20,
            reorder_level=2,
            cost_price=10,
            selling_price=15,
            is_finished_product=False,
        )
        for index in range(20)
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = dashboard_demand_forecast(
            db=db,
            current_user=SimpleNamespace(organization_id=organization_id),
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result["forecast_days"] == 30
    assert result["count"] == 20
    assert len(result["products"]) == 20
    assert all(
        set(item) == {
            "product_id",
            "product_name",
            "current_stock",
            "avg_daily_usage",
            "forecast_7_days",
            "forecast_15_days",
            "forecast_30_days",
            "days_remaining",
        }
        for item in result["products"]
    )
    assert len(statements) == 2
