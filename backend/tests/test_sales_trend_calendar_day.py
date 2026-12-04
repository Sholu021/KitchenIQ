from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import event

from app.models.models import Organization, Sale
from app.services import report_service


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        instant = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        return instant if tz is None else instant.astimezone(tz)


def test_sales_trend_rejects_days_outside_supported_range(client, seed_test_data):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "staff_a@test.com", "password": "testpass"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.cookies['kitcheniq_access']}"}

    for days in (0, -1, 366):
        response = client.get(
            f"/api/v1/dashboard/sales-trend?days={days}",
            headers=headers,
        )
        assert response.status_code == 422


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
            sale_date=datetime(2026, 12, 3, 4, 30, 0),
            total_amount=50,
            gross_profit=10,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 8, 30, 0),
            total_amount=888,
            gross_profit=888,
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

def test_sales_trend_seven_days_uses_ist_calendar_buckets_and_one_query(
    db,
    monkeypatch,
):
    organization = Organization(name="Seven Day IST Chart Test")
    other_organization = Organization(name="Other Seven Day IST Chart Test")
    db.add_all([organization, other_organization])
    db.flush()
    organization_id = organization.id

    # Dec 3, 2026 IST: the seven calendar dates are Nov 27-Dec 3.
    db.add_all([
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 11, 26, 18, 29, 59),
            total_amount=999,
            gross_profit=999,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 11, 26, 18, 30, 0),
            total_amount=20,
            gross_profit=5,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 29, 59),
            total_amount=30,
            gross_profit=7,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 2, 18, 30, 0),
            total_amount=40,
            gross_profit=10,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 4, 29, 59),
            total_amount=50,
            gross_profit=13,
        ),
        Sale(
            organization_id=organization_id,
            sale_date=datetime(2026, 12, 3, 8, 30, 0),
            total_amount=888,
            gross_profit=888,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=datetime(2026, 12, 3, 8, 0, 0),
            total_amount=777,
            gross_profit=777,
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
            days=7,
            calendar_day=True,
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    assert result == [
        {
            "date": "2026-11-27",
            "revenue": 20.0,
            "profit": 5.0,
            "orders": 1,
            "average_order_value": 20.0,
        },
        *[
            {
                "date": day,
                "revenue": 0.0,
                "profit": 0.0,
                "orders": 0,
                "average_order_value": 0,
            }
            for day in (
                "2026-11-28",
                "2026-11-29",
                "2026-11-30",
                "2026-12-01",
            )
        ],
        {
            "date": "2026-12-02",
            "revenue": 30.0,
            "profit": 7.0,
            "orders": 1,
            "average_order_value": 30.0,
        },
        {
            "date": "2026-12-03",
            "revenue": 90.0,
            "profit": 23.0,
            "orders": 2,
            "average_order_value": 45.0,
        },
    ]
    assert len(statements) == 1



def test_postgresql_sales_trend_builds_ist_grouped_query_and_excludes_future_sales(
    monkeypatch,
):
    """Exercise the PostgreSQL-specific query against the CI PostgreSQL service."""
    import os

    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.core.database import Base

    postgres_url = os.getenv("TEST_POSTGRES_URL")
    if not postgres_url:
        pytest.skip("TEST_POSTGRES_URL is not configured")

    engine = create_engine(postgres_url)
    Base.metadata.create_all(bind=engine)
    try:
        with Session(engine) as db:
            organization = Organization(name="Postgres IST Sales Trend")
            other_organization = Organization(name="Postgres Other Tenant")
            db.add_all([organization, other_organization])
            db.flush()
            organization_id = organization.id

            # Sale.sale_date is TIMESTAMP WITH TIME ZONE in PostgreSQL.
            # Frozen now is 12:00 IST / 06:30 UTC. The 08:30 UTC row is
            # later today and must not appear in the current-day bucket.
            db.add_all([
                Sale(
                    organization_id=organization_id,
                    sale_date=datetime(2026, 12, 2, 18, 29, 59, tzinfo=ZoneInfo("UTC")),
                    total_amount=10,
                    gross_profit=2,
                ),
                Sale(
                    organization_id=organization_id,
                    sale_date=datetime(2026, 12, 2, 18, 30, 0, tzinfo=ZoneInfo("UTC")),
                    total_amount=100,
                    gross_profit=25,
                ),
                Sale(
                    organization_id=organization_id,
                    sale_date=datetime(2026, 12, 3, 4, 30, 0, tzinfo=ZoneInfo("UTC")),
                    total_amount=50,
                    gross_profit=10,
                ),
                Sale(
                    organization_id=organization_id,
                    sale_date=datetime(2026, 12, 3, 8, 30, 0, tzinfo=ZoneInfo("UTC")),
                    total_amount=888,
                    gross_profit=888,
                ),
                Sale(
                    organization_id=other_organization.id,
                    sale_date=datetime(2026, 12, 3, 4, 0, 0, tzinfo=ZoneInfo("UTC")),
                    total_amount=999,
                    gross_profit=999,
                ),
            ])
            db.commit()

            monkeypatch.setattr(report_service, "datetime", FrozenDateTime)
            result = report_service.sales_trend(
                db,
                organization_id,
                days=1,
                calendar_day=True,
            )

            assert result == [{
                "date": "2026-12-03",
                "revenue": 150.0,
                "profit": 35.0,
                "orders": 2,
                "average_order_value": 75.0,
            }]
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
