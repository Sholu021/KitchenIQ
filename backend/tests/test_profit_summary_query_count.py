from datetime import date, datetime, timedelta, UTC
from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1 import dashboard
from app.models.models import Organization, Sale


def test_profit_summary_uses_two_aggregates_and_preserves_org_scope(db, monkeypatch):
    # Freeze the API's clock and IST calendar boundaries so this test behaves
    # identically even when CI runs around 00:00 IST.
    fixed_now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls(
                    fixed_now.year,
                    fixed_now.month,
                    fixed_now.day,
                    fixed_now.hour,
                    fixed_now.minute,
                    fixed_now.second,
                    fixed_now.microsecond,
                )
            return fixed_now.astimezone(tz)

    monkeypatch.setattr(dashboard, "datetime", FrozenDateTime)
    monkeypatch.setattr(dashboard, "get_ist_today", lambda: date(2026, 12, 4))
    monkeypatch.setattr(
        dashboard,
        "get_ist_date_bounds",
        lambda day: (
            datetime(2026, 12, 3, 18, 30, tzinfo=UTC),
            datetime(2026, 12, 4, 18, 30, tzinfo=UTC),
        ),
    )
    monkeypatch.setattr(
        dashboard,
        "get_ist_month_bounds",
        lambda day: (
            datetime(2026, 11, 30, 18, 30, tzinfo=UTC),
            datetime(2026, 12, 31, 18, 30, tzinfo=UTC),
        ),
    )

    organization = Organization(name="Profit Summary Query Test")
    other_organization = Organization(name="Other Profit Summary Query Test")
    db.add_all([organization, other_organization])
    db.flush()

    db.add_all([
        Sale(
            organization_id=organization.id,
            sale_date=fixed_now - timedelta(minutes=10),
            total_amount=100,
            cost_of_goods_sold=30,
            gross_profit=70,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=fixed_now - timedelta(minutes=5),
            total_amount=200,
            cost_of_goods_sold=70,
            gross_profit=130,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=fixed_now - timedelta(minutes=3),
            total_amount=999,
            cost_of_goods_sold=1,
            gross_profit=998,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=fixed_now + timedelta(hours=1),
            total_amount=500,
            cost_of_goods_sold=100,
            gross_profit=400,
        ),
    ])
    db.commit()

    statements = []

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", count_selects)
    try:
        result = dashboard.get_profit_summary(
            db=db,
            current_user=SimpleNamespace(organization_id=organization.id),
        )
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", count_selects)

    expected = {
        "revenue": 300.0,
        "cogs": 100.0,
        "profit": 200.0,
        "margin": 66.67,
    }
    assert result["today"] == expected
    assert result["month"] == expected
    # One organization-context lookup plus the two period aggregates.
    assert len(statements) == 3
