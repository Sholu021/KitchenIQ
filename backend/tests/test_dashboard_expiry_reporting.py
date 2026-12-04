from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.models.models import Batch, Organization, Product
import app.services.analytics_service as analytics_service
import app.api.v1.dashboard as dashboard_api


def test_expiring_batches_use_ist_date_and_only_raw_materials(db, monkeypatch):
    business_timezone = ZoneInfo("Asia/Kolkata")
    fixed_now = datetime(2026, 12, 4, 0, 15, tzinfo=business_timezone)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(analytics_service, "datetime", FixedDateTime)

    organization = Organization(name="Expiry Scope Test")
    db.add(organization)
    db.flush()

    raw_product = Product(
        organization_id=organization.id,
        name="Raw Milk",
        unit="litre",
        current_stock=10,
        cost_price=50,
        is_finished_product=False,
    )
    finished_product = Product(
        organization_id=organization.id,
        name="Finished Dessert",
        unit="pcs",
        current_stock=5,
        cost_price=80,
        is_finished_product=True,
    )
    db.add_all([raw_product, finished_product])
    db.flush()

    db.add_all([
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-DAY-7",
            expiry_date=fixed_now.date() + timedelta(days=7),
            quantity=5,
            remaining_quantity=5,
            purchase_price=40,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-DAY-8",
            expiry_date=fixed_now.date() + timedelta(days=8),
            quantity=5,
            remaining_quantity=5,
            purchase_price=40,
        ),
        Batch(
            organization_id=organization.id,
            product_id=finished_product.id,
            batch_number="FINISHED-DAY-3",
            expiry_date=fixed_now.date() + timedelta(days=3),
            quantity=2,
            remaining_quantity=2,
            purchase_price=60,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-ZERO-STOCK",
            expiry_date=fixed_now.date() + timedelta(days=2),
            quantity=2,
            remaining_quantity=0,
            purchase_price=40,
        ),
    ])
    db.commit()

    result = analytics_service.get_expiring_batches(
        db=db,
        organization_id=organization.id,
        days=7,
    )

    assert [item["batch_number"] for item in result] == ["RAW-DAY-7"]
    assert result[0]["days_remaining"] == 7



def test_inventory_summary_uses_shared_valuation_and_raw_material_risk_scope(
    db, monkeypatch
):
    today = date(2026, 12, 4)
    monkeypatch.setattr(dashboard_api, "get_ist_today", lambda: today)
    monkeypatch.setattr(
        dashboard_api.BusinessHealthService,
        "business_health",
        staticmethod(
            lambda db, organization_id: {"score": 90, "grade": "A"}
        ),
    )

    organization = Organization(name="Inventory Valuation Scope Test")
    db.add(organization)
    db.flush()

    raw_product = Product(
        organization_id=organization.id,
        name="Raw Ingredient",
        unit="kg",
        current_stock=10,
        cost_price=50,
        is_finished_product=False,
    )
    finished_product = Product(
        organization_id=organization.id,
        name="Finished Product",
        unit="pcs",
        current_stock=2,
        cost_price=70,
        is_finished_product=True,
    )
    db.add_all([raw_product, finished_product])
    db.flush()

    db.add_all([
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-EXPIRED",
            expiry_date=today - timedelta(days=1),
            quantity=1,
            remaining_quantity=1,
            purchase_price=30,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-DAY-7",
            expiry_date=today + timedelta(days=7),
            quantity=2,
            remaining_quantity=2,
            purchase_price=40,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-DAY-20",
            expiry_date=today + timedelta(days=20),
            quantity=1,
            remaining_quantity=1,
            purchase_price=60,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-DAY-31",
            expiry_date=today + timedelta(days=31),
            quantity=6,
            remaining_quantity=6,
            purchase_price=25,
        ),
        Batch(
            organization_id=organization.id,
            product_id=raw_product.id,
            batch_number="RAW-ZERO",
            expiry_date=today + timedelta(days=5),
            quantity=1,
            remaining_quantity=0,
            purchase_price=90,
        ),
        Batch(
            organization_id=organization.id,
            product_id=finished_product.id,
            batch_number="FINISHED-DAY-5",
            expiry_date=today + timedelta(days=5),
            quantity=1,
            remaining_quantity=1,
            purchase_price=100,
        ),
    ])
    db.commit()

    result = dashboard_api.get_inventory_summary(
        db=db,
        current_user=SimpleNamespace(organization_id=organization.id),
    )

    # Batch-aware value: raw batches 320 + finished batch/legacy stock 170.
    assert result["total_stock_value"] == 490.0
    assert result["expiring_7_days"] == 1
    assert result["expiring_30_days"] == 1
    # Only raw-material batches expiring today through day 30 count as at risk.
    assert result["inventory_value_at_risk"] == 140.0


def test_inventory_summary_low_stock_matches_dashboard_raw_material_rule(
    db, monkeypatch
):
    today = date(2026, 12, 4)
    monkeypatch.setattr(dashboard_api, "get_ist_today", lambda: today)
    monkeypatch.setattr(
        dashboard_api.BusinessHealthService,
        "business_health",
        staticmethod(
            lambda db, organization_id: {"score": 90, "grade": "A"}
        ),
    )

    organization = Organization(name="Low Stock KPI Consistency Test")
    db.add(organization)
    db.flush()

    products = [
        Product(
            organization_id=organization.id,
            name="Raw Low Stock",
            unit="kg",
            current_stock=4,
            reorder_level=5,
            cost_price=10,
            is_finished_product=False,
        ),
        Product(
            organization_id=organization.id,
            name="Raw Out of Stock",
            unit="kg",
            current_stock=0,
            reorder_level=5,
            cost_price=10,
            is_finished_product=False,
        ),
        Product(
            organization_id=organization.id,
            name="Finished Out of Stock",
            unit="pcs",
            current_stock=0,
            reorder_level=5,
            cost_price=20,
            is_finished_product=True,
        ),
        Product(
            organization_id=organization.id,
            name="Raw Without Reorder Threshold",
            unit="kg",
            current_stock=0,
            reorder_level=0,
            cost_price=10,
            is_finished_product=False,
        ),
        Product(
            organization_id=organization.id,
            name="Healthy Raw Stock",
            unit="kg",
            current_stock=10,
            reorder_level=5,
            cost_price=10,
            is_finished_product=False,
        ),
    ]
    db.add_all(products)
    db.commit()

    result = dashboard_api.get_inventory_summary(
        db=db,
        current_user=SimpleNamespace(organization_id=organization.id),
    )
    dashboard_low_stock = analytics_service.get_low_stock_products(
        db=db,
        organization_id=organization.id,
    )

    assert result["low_stock_products"] == 2
    assert result["low_stock_products"] == len(dashboard_low_stock)
    # Preserve the existing all-product out-of-stock KPI definition.
    assert result["out_of_stock_products"] == 3



def test_dashboard_expiry_lists_separate_expired_from_upcoming_batches(
    db, monkeypatch
):
    from app.services import dashboard_service

    today = date(2026, 12, 4)
    monkeypatch.setattr(dashboard_service, "get_ist_today", lambda: today)

    organization = Organization(name="Dashboard Expiry Classification Test")
    other_organization = Organization(name="Other Expiry Tenant")
    db.add_all([organization, other_organization])
    db.flush()

    raw_product = Product(
        organization_id=organization.id,
        name="Raw Ingredient",
        unit="kg",
        current_stock=20,
        cost_price=10,
        is_finished_product=False,
    )
    other_product = Product(
        organization_id=other_organization.id,
        name="Other Tenant Ingredient",
        unit="kg",
        current_stock=5,
        cost_price=10,
        is_finished_product=False,
    )
    db.add_all([raw_product, other_product])
    db.flush()

    batch_specs = [
        ("EXPIRED", raw_product, today - timedelta(days=1), 1),
        ("TODAY", raw_product, today, 1),
        ("DAY-7", raw_product, today + timedelta(days=7), 1),
        ("DAY-8", raw_product, today + timedelta(days=8), 1),
        ("DAY-30", raw_product, today + timedelta(days=30), 1),
        ("DAY-31", raw_product, today + timedelta(days=31), 1),
        ("ZERO-STOCK", raw_product, today + timedelta(days=2), 0),
        ("OTHER-TENANT", other_product, today + timedelta(days=2), 2),
    ]
    for batch_number, product, expiry_date, remaining_quantity in batch_specs:
        db.add(
            Batch(
                organization_id=organization.id,
                product_id=product.id,
                batch_number=batch_number,
                expiry_date=expiry_date,
                quantity=max(remaining_quantity, 1),
                remaining_quantity=remaining_quantity,
                purchase_price=10,
            )
        )
    db.commit()

    expiring = dashboard_service.get_expiring_items(db, organization.id)
    expired = dashboard_service.get_expired_items(db, organization.id)

    assert [item["days_left"] for item in expiring] == [0, 7, 8, 30]
    assert expired["count"] == 1
    assert [item["days_left"] for item in expired["items"]] == [-1]
    assert not any(item["days_left"] < 0 for item in expiring)
    assert all(item["days_left"] < 0 for item in expired["items"])


def test_expired_items_count_is_not_limited_by_preview(db, monkeypatch):
    from app.services import dashboard_service

    today = date(2026, 12, 4)
    monkeypatch.setattr(dashboard_service, "get_ist_today", lambda: today)

    organization = Organization(name="Expired Count Preview Limit Test")
    db.add(organization)
    db.flush()

    product = Product(
        organization_id=organization.id,
        name="Expired Ingredient",
        unit="kg",
        current_stock=20,
        cost_price=10,
        is_finished_product=False,
    )
    db.add(product)
    db.flush()

    db.add_all([
        Batch(
            organization_id=organization.id,
            product_id=product.id,
            batch_number=f"EXPIRED-{index}",
            expiry_date=today - timedelta(days=index + 1),
            quantity=1,
            remaining_quantity=1,
            purchase_price=10,
        )
        for index in range(12)
    ])
    db.commit()

    result = dashboard_service.get_expired_items(db, organization.id)

    assert result["count"] == 12
    assert len(result["items"]) == 10
    assert all(item["days_left"] < 0 for item in result["items"])
