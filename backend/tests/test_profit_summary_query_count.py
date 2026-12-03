from datetime import datetime, timedelta, UTC
from types import SimpleNamespace

from sqlalchemy import event

from app.api.v1 import dashboard
from app.models.models import Organization, Sale


def test_profit_summary_uses_two_aggregates_and_preserves_org_scope(db):
    organization = Organization(name="Profit Summary Query Test")
    other_organization = Organization(name="Other Profit Summary Query Test")
    db.add_all([organization, other_organization])
    db.flush()

    now = datetime.now(UTC)
    db.add_all([
        Sale(
            organization_id=organization.id,
            sale_date=now - timedelta(minutes=10),
            total_amount=100,
            cost_of_goods_sold=30,
            gross_profit=70,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=now - timedelta(minutes=5),
            total_amount=200,
            cost_of_goods_sold=70,
            gross_profit=130,
        ),
        Sale(
            organization_id=other_organization.id,
            sale_date=now - timedelta(minutes=3),
            total_amount=999,
            cost_of_goods_sold=1,
            gross_profit=998,
        ),
        Sale(
            organization_id=organization.id,
            sale_date=now + timedelta(hours=1),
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
