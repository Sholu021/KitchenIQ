"""Cross-organization isolation regression tests for tenant-scoped list APIs.

Each test authenticates as Organization A while only Organization B owns the
sentinel records. A response must never expose those records.
"""
from datetime import date

import pytest

from app.models.models import (
    AuditLog,
    Batch,
    Notification,
    Product,
    PurchaseOrder,
    Recipe,
    Sale,
    Supplier,
    WastageLog,
)


@pytest.fixture
def foreign_tenant_records(db, seed_test_data):
    org_id = seed_test_data["org_b_id"]
    product = Product(
        organization_id=org_id,
        name="ORG-B-PRIVATE-PRODUCT",
        sku="ORG-B-PRIVATE-SKU",
        unit="kg",
        current_stock=12,
        reorder_level=2,
        cost_price=10,
        selling_price=20,
    )
    supplier = Supplier(
        organization_id=org_id,
        name="ORG-B-PRIVATE-SUPPLIER",
        email="private-supplier-org-b@example.test",
    )
    db.add_all([product, supplier])
    db.flush()

    batch = Batch(
        organization_id=org_id,
        product_id=product.id,
        batch_number="ORG-B-PRIVATE-BATCH",
        expiry_date=date(2099, 1, 1),
        quantity=12,
        remaining_quantity=12,
        purchase_price=10,
    )
    recipe = Recipe(
        organization_id=org_id,
        name="ORG-B-PRIVATE-RECIPE",
        finished_product_id=product.id,
        yield_quantity=1,
        yield_unit="portion",
        selling_price=20,
    )
    purchase_order = PurchaseOrder(
        organization_id=org_id,
        supplier_id=supplier.id,
        po_number="ORG-B-PRIVATE-PO",
        status="DRAFT",
        total_amount=20,
    )
    sale = Sale(organization_id=org_id, total_amount=20)
    wastage = WastageLog(
        organization_id=org_id,
        product_id=product.id,
        quantity=1,
        reason="ORG-B-PRIVATE-WASTAGE",
    )
    notification = Notification(
        organization_id=org_id,
        title="ORG-B-PRIVATE-NOTIFICATION",
        message="Must not leak across organizations",
    )
    audit_log = AuditLog(
        organization_id=org_id,
        user_id=seed_test_data["owner_b"].id,
        action="ORG-B-PRIVATE-AUDIT",
        entity_type="test",
    )
    db.add_all([
        batch, recipe, purchase_order, sale, wastage, notification, audit_log
    ])
    db.commit()
    return {
        "product": product,
        "supplier": supplier,
        "batch": batch,
        "recipe": recipe,
        "purchase_order": purchase_order,
        "sale": sale,
        "wastage": wastage,
        "notification": notification,
        "audit_log": audit_log,
    }


@pytest.fixture
def org_a_headers(client, seed_test_data):
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "manager_a@test.com", "password": "testpass"},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.cookies['kitcheniq_access']}"}


@pytest.mark.parametrize(
    ("endpoint", "sentinel"),
    [
        ("/api/v1/products", "ORG-B-PRIVATE-PRODUCT"),
        ("/api/v1/suppliers", "ORG-B-PRIVATE-SUPPLIER"),
        ("/api/v1/batches", "ORG-B-PRIVATE-BATCH"),
        ("/api/v1/recipes", "ORG-B-PRIVATE-RECIPE"),
        ("/api/v1/purchase-orders", "ORG-B-PRIVATE-PO"),
        ("/api/v1/sales", "ORG-B-PRIVATE"),
        ("/api/v1/wastage", "ORG-B-PRIVATE-WASTAGE"),
        ("/api/v1/notifications", "ORG-B-PRIVATE-NOTIFICATION"),
        ("/api/v1/audit", "ORG-B-PRIVATE-AUDIT"),
    ],
)
def test_list_endpoints_do_not_expose_other_organizations(
    client, foreign_tenant_records, org_a_headers, endpoint, sentinel
):
    response = client.get(endpoint, headers=org_a_headers)
    assert response.status_code == 200, response.text
    assert sentinel not in response.text


@pytest.mark.parametrize("method,resource,key", [
    ("GET", "recipes", "recipe"),
    ("GET", "purchase-orders", "purchase_order"),
    ("PATCH", "products", "product"),
    ("DELETE", "products", "product"),
    ("PATCH", "suppliers", "supplier"),
    ("DELETE", "suppliers", "supplier"),
])
def test_owner_cannot_access_foreign_record(client, db, foreign_tenant_records, method, resource, key):
    login = client.post("/api/v1/auth/login", json={"email": "owner_a@test.com", "password": "testpass"})
    assert login.status_code == 200
    item = foreign_tenant_records[key]
    before = {c.name: getattr(item, c.name) for c in item.__table__.columns}
    options = {"json": {"name": "Unauthorized change"}} if method == "PATCH" else {}
    response = client.request(method, f"/api/v1/{resource}/{item.id}",
                              headers={"X-CSRF-Token": login.cookies["kitcheniq_csrf"]}, **options)
    assert response.status_code == 404
    assert "ORG-B-PRIVATE" not in response.text
    db.expire_all()
    saved = db.get(type(item), before["id"])
    assert saved is not None
    assert {name: getattr(saved, name) for name in before} == before
