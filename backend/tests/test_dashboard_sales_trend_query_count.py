from datetime import date, datetime, time, timedelta

from sqlalchemy import event

from app.models.models import Organization, Sale
from app.services.dashboard_service import get_last_seven_days_sales_trend


def test_last_seven_days_sales_trend_uses_one_grouped_query_and_zero_fills(db):
    organization = Organization(name="Sales Trend Query Test")
    other_organization = Organization(name="Other Sales Trend Query Test")
    db.add_all([organization, other_organization])
    db.flush()
    organization_id = organization.id

    today = date(2026, 12, 3)
    first_day = today - timedelta(days=6)
    db.add_all([
        Sale(
            organization_id=organization.id,
            sale_date=datetime.combine(first_day, time(hour=10)),
            total_amount=125.50,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=datetime.combine(first_day, time(hour=16)),
            total_amount=74.50,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=datetime.combine(today, time(hour=9)),
            total_amount=300.00,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=datetime.combine(today, time(hour=11)),
            total_amount=999.00,
        ),
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = get_last_seven_days_sales_trend(db, organization_id, today=today)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert len(result) == 7
    assert result[0] == {"date": "Nov 27", "amount": 200.0}
    assert result[-1] == {"date": "Dec 03", "amount": 300.0}
    assert all(item["amount"] == 0.0 for item in result[1:-1])
    assert len(statements) == 1
