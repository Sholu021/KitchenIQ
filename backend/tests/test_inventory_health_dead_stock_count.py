from unittest.mock import MagicMock, patch

from app.models.models import Batch
from app.services.analytics_service import (
    calculate_inventory_health_score,
    count_dead_stock,
)


def test_count_dead_stock_uses_organization_scoped_scalar_count():
    db = MagicMock()
    db.query.return_value.filter.return_value.scalar.return_value = 7

    result = count_dead_stock(db=db, organization_id=42, days=30)

    assert result == 7
    db.query.assert_called_once()
    assert str(db.query.call_args.args[0]) == f"count({Batch.id})"
    filters = db.query.return_value.filter.call_args.args
    assert len(filters) == 4
    assert db.query.return_value.filter.return_value.scalar.call_count == 1


def test_inventory_health_score_uses_dead_stock_count_without_loading_batches():
    db = MagicMock()
    with (
        patch(
            "app.services.analytics_service.get_expiring_batches",
            return_value=[],
        ),
        patch(
            "app.services.analytics_service.inventory_health",
            return_value={"products": []},
        ),
        patch(
            "app.services.analytics_service.count_dead_stock",
            return_value=2,
        ) as count_dead_stock_mock,
    ):
        result = calculate_inventory_health_score(
            db=db,
            organization_id=42,
            low_stock_products=[],
        )

    count_dead_stock_mock.assert_called_once_with(db=db, organization_id=42)
    assert result["dead_stock"] == 2
    assert result["score"] == 80
    assert result["grade"] == "B"
