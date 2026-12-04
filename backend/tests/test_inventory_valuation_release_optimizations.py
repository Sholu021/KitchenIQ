from datetime import date, datetime, time, timedelta, UTC

from app.models.models import Batch, Product
from app.services.analytics_service import calculate_inventory_value, get_dead_stock


def test_projected_inventory_valuation_preserves_fefo_and_tenant_isolation(
    db, seed_test_data
):
    organization_id = seed_test_data["org_a_id"]
    product = Product(
        organization_id=organization_id,
        name="FEFO Test Flour",
        unit="kg",
        current_stock=10,
        cost_price=2,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    legacy_finished_product = Product(
        organization_id=organization_id,
        name="Legacy Finished Item",
        unit="each",
        current_stock=3,
        cost_price=4,
        is_finished_product=True,
    )
    other_org_product = Product(
        organization_id=seed_test_data["org_b_id"],
        name="Other Tenant Product",
        unit="kg",
        current_stock=500,
        cost_price=50,
        is_finished_product=False,
    )
    db.add_all([legacy_finished_product, other_org_product])
    db.flush()

    db.add_all(
        [
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="FEFO-OLDER",
                expiry_date=date.today() + timedelta(days=2),
                quantity=4,
                remaining_quantity=4,
                purchase_price=3,
                received_at=datetime.now(),
            ),
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="FEFO-LATER",
                expiry_date=date.today() + timedelta(days=10),
                quantity=10,
                remaining_quantity=10,
                purchase_price=5,
                received_at=datetime.now(),
            ),
        ]
    )
    db.commit()

    result = calculate_inventory_value(db=db, organization_id=organization_id)

    assert result == {
        "inventory_value": 54.0,
        "raw_material_value": 42.0,
        "finished_goods_value": 12.0,
        "active_batches": 2,
        "total_units": 13.0,
    }


def test_dead_stock_sql_calendar_filter_preserves_30_day_boundary(
    db, seed_test_data
):
    organization_id = seed_test_data["org_a_id"]
    today = date.today()
    product = Product(
        organization_id=organization_id,
        name="Dead Stock Boundary Test",
        unit="kg",
        current_stock=10,
        reorder_level=0,
        cost_price=2,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    cutoff_day = today - timedelta(days=30)
    db.add_all(
        [
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="DEAD-STOCK-30-DAY",
                expiry_date=today + timedelta(days=60),
                quantity=4,
                remaining_quantity=4,
                purchase_price=3,
                received_at=datetime.combine(
                    cutoff_day, time(12, 0), tzinfo=UTC
                ),
            ),
            Batch(
                organization_id=organization_id,
                product_id=product.id,
                batch_number="DEAD-STOCK-29-DAY",
                expiry_date=today + timedelta(days=60),
                quantity=6,
                remaining_quantity=6,
                purchase_price=5,
                received_at=datetime.combine(
                    today - timedelta(days=29), time(12, 0), tzinfo=UTC
                ),
            ),
        ]
    )
    db.commit()

    result = get_dead_stock(db=db, organization_id=organization_id)

    assert len(result) == 1
    assert result[0]["product"] == "Dead Stock Boundary Test"
    assert result[0]["batch_number"] == "DEAD-STOCK-30-DAY"
    assert result[0]["remaining_quantity"] == 4
    assert result[0]["purchase_price"] == 3
    assert result[0]["inventory_value"] == 12
    assert result[0]["days_in_stock"] == 30
    assert result[0]["expiry_date"] == today + timedelta(days=60)
