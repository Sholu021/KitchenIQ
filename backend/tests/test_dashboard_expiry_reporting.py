from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.models.models import Batch, Organization, Product
import app.services.analytics_service as analytics_service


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
