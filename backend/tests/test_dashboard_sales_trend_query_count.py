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



def test_last_seven_days_sales_trend_uses_ist_midnight_boundaries(db):
    organization = Organization(name="IST Seven Day Boundary Test")
    other_organization = Organization(name="Other IST Boundary Test")
    db.add_all([organization, other_organization])
    db.flush()
    organization_id = organization.id

    # The seven-day window is Nov 27-Dec 3 in IST. IST midnight is 18:30 UTC
    # on the preceding date; the final boundary is exclusive.
    db.add_all([
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 11, 26, 18, 29, 59),
            total_amount=999,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 11, 26, 18, 30, 0),
            total_amount=20,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 29, 59),
            total_amount=30,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 30, 0),
            total_amount=40,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 18, 29, 59),
            total_amount=50,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 18, 30, 0),
            total_amount=888,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=datetime(2026, 12, 3, 8, 0, 0),
            total_amount=777,
        ),
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = get_last_seven_days_sales_trend(
            db,
            organization_id,
            today=date(2026, 12, 3),
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result == [
        {"date": "Nov 27", "amount": 20.0},
        {"date": "Nov 28", "amount": 0.0},
        {"date": "Nov 29", "amount": 0.0},
        {"date": "Nov 30", "amount": 0.0},
        {"date": "Dec 01", "amount": 0.0},
        {"date": "Dec 02", "amount": 30.0},
        {"date": "Dec 03", "amount": 90.0},
    ]
    assert len(statements) == 1
