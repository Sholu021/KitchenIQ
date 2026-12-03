from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import event

from app.models.models import Organization, Sale
from app.services import report_service


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        instant = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        return instant if tz is None else instant.astimezone(tz)


def test_sales_trend_today_uses_india_calendar_day_boundaries_and_one_aggregate(
    db,
    monkeypatch,
):
    organization = Organization(name="India Calendar Day Test")
    other_organization = Organization(name="Other Calendar Day Test")
    db.add_all([organization, other_organization])
    db.flush()
    organization_id = organization.id

    # Sale.sale_date values are stored as UTC timestamps. India midnight on
    # Dec 3 is 18:30 UTC on Dec 2; the end boundary is exclusive.
    db.add_all([
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 29, 59),
            total_amount=10,
            gross_profit=2,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 30, 0),
            total_amount=100,
            gross_profit=25,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 18, 29, 59),
            total_amount=50,
            gross_profit=10,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 18, 30, 0),
            total_amount=20,
            gross_profit=5,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=datetime(2026, 12, 3, 8, 0, 0),
            total_amount=999,
            gross_profit=999,
        ),
    ])
    db.commit()

    monkeypatch.setattr(report_service, "datetime", FrozenDateTime)
    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = report_service.sales_trend(
            db,
            organization_id,
            days=1,
            calendar_day=True,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result == [{
        "date": "2026-12-03",
        "revenue": 150.0,
        "profit": 35.0,
        "orders": 2,
        "average_order_value": 75.0,
    }]
    assert len(statements) == 1


def test_sales_trend_rolling_period_remains_available(db, monkeypatch):
    organization = Organization(name="Rolling Sales Trend Test")
    db.add(organization)
    db.flush()
    organization_id = organization.id

    db.add(Sale(
        organization_id=organization_id,
        sale_date=datetime(2026, 12, 3, 8, 0, 0),
        total_amount=80,
        gross_profit=20,
    ))
    db.commit()

    monkeypatch.setattr(report_service, "datetime", FrozenDateTime)
    result = report_service.sales_trend(db, organization_id, days=7)

    assert len(result) == 1
    assert result[0]["revenue"] == 80.0
    assert result[0]["profit"] == 20.0
