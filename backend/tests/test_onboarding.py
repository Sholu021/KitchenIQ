from app.models.models import Product, Recipe, RecipeIngredient, Sale


def _auth_headers(client, email="owner_a@test.com"):
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "testpass"},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.cookies['kitcheniq_access']}"}


def _ingredient(db, organization_id, **overrides):
    values = {
        "organization_id": organization_id,
        "name": "Onboarding Flour",
        "sku": "ONBOARD-FLOUR",
        "unit": "kg",
        "current_stock": 0,
        "cost_price": 80,
        "selling_price": 100,
        "is_active": True,
        "is_finished_product": False,
    }
    values.update(overrides)
    product = Product(**values)
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


def test_onboarding_status_requires_authentication(client):
    response = client.get("/api/v1/onboarding/status")
    assert response.status_code == 401


def test_new_organization_has_no_completed_required_steps(client, seed_test_data):
    response = client.get(
        "/api/v1/onboarding/status",
        headers=_auth_headers(client),
    )

    assert response.status_code == 200
    assert response.json() == {
        "completed": False,
        "steps": {
            "ingredients": {"completed": False, "required": True},
            "opening_stock": {"completed": False, "required": True},
            "recipes": {"completed": False, "required": False},
            "first_sale": {"completed": False, "required": False},
            "ai_insights": {
                "completed": False,
                "required": False,
                "tracking_supported": False,
            },
        },
        "progress_percentage": 0,
        "required_steps_completed": 0,
        "required_steps_total": 2,
        "next_step": "ingredients",
    }


def test_ingredient_and_positive_stock_drive_required_progress(client, db, seed_test_data):
    ingredient = _ingredient(db, seed_test_data["org_a_id"])
    headers = _auth_headers(client)

    response = client.get("/api/v1/onboarding/status", headers=headers)
    assert response.json()["steps"]["ingredients"]["completed"] is True
    assert response.json()["steps"]["opening_stock"]["completed"] is False
    assert response.json()["progress_percentage"] == 50
    assert response.json()["next_step"] == "opening_stock"

    ingredient.current_stock = 4
    db.commit()

    response = client.get("/api/v1/onboarding/status", headers=headers)
    data = response.json()
    assert data["completed"] is True
    assert data["steps"]["opening_stock"]["completed"] is True
    assert data["progress_percentage"] == 100
    assert data["next_step"] is None


def test_inactive_and_finished_products_do_not_complete_ingredient_setup(client, db, seed_test_data):
    _ingredient(
        db,
        seed_test_data["org_a_id"],
        is_active=False,
        sku="ONBOARD-INACTIVE",
    )
    _ingredient(
        db,
        seed_test_data["org_a_id"],
        is_finished_product=True,
        sku="ONBOARD-FINISHED",
    )

    response = client.get(
        "/api/v1/onboarding/status",
        headers=_auth_headers(client),
    )
    assert response.json()["steps"]["ingredients"]["completed"] is False


def test_recipe_requires_at_least_one_valid_ingredient_line(client, db, seed_test_data):
    ingredient = _ingredient(db, seed_test_data["org_a_id"])
    finished = _ingredient(
        db,
        seed_test_data["org_a_id"],
        name="Pancake",
        sku="ONBOARD-PANCAKE",
        is_finished_product=True,
    )
    empty_recipe = Recipe(
        organization_id=seed_test_data["org_a_id"],
        name="Empty Recipe",
        yield_quantity=1,
        yield_unit="serving",
        selling_price=100,
        finished_product_id=finished.id,
    )
    db.add(empty_recipe)
    db.commit()
    headers = _auth_headers(client)

    response = client.get("/api/v1/onboarding/status", headers=headers)
    assert response.json()["steps"]["recipes"]["completed"] is False

    recipe_line = RecipeIngredient(
        recipe_id=empty_recipe.id,
        product_id=ingredient.id,
        quantity_required=0,
    )
    db.add(recipe_line)
    db.commit()

    response = client.get("/api/v1/onboarding/status", headers=headers)
    assert response.json()["steps"]["recipes"]["completed"] is False

    recipe_line.quantity_required = -0.25
    db.commit()
    response = client.get("/api/v1/onboarding/status", headers=headers)
    assert response.json()["steps"]["recipes"]["completed"] is False

    recipe_line.quantity_required = 0.25
    db.commit()
    response = client.get("/api/v1/onboarding/status", headers=headers)
    assert response.json()["steps"]["recipes"]["completed"] is True


def test_recipe_with_inactive_ingredient_is_not_complete(client, db, seed_test_data):
    inactive_ingredient = _ingredient(
        db,
        seed_test_data["org_a_id"],
        is_active=False,
        sku="ONBOARD-INACTIVE-RECIPE-INGREDIENT",
    )
    finished = _ingredient(
        db,
        seed_test_data["org_a_id"],
        name="Inactive Ingredient Dish",
        sku="ONBOARD-INACTIVE-DISH",
        is_finished_product=True,
    )
    recipe = Recipe(
        organization_id=seed_test_data["org_a_id"],
        name="Inactive Ingredient Recipe",
        yield_quantity=1,
        yield_unit="serving",
        selling_price=100,
        finished_product_id=finished.id,
    )
    db.add(recipe)
    db.flush()
    db.add(
        RecipeIngredient(
            recipe_id=recipe.id,
            product_id=inactive_ingredient.id,
            quantity_required=0.5,
        )
    )
    db.commit()

    response = client.get(
        "/api/v1/onboarding/status",
        headers=_auth_headers(client),
    )
    assert response.json()["steps"]["recipes"]["completed"] is False


def test_ingredient_and_recipe_progress_are_tenant_scoped(client, db, seed_test_data):
    ingredient_a = _ingredient(db, seed_test_data["org_a_id"])
    finished_a = _ingredient(
        db,
        seed_test_data["org_a_id"],
        name="Organization A Dish",
        sku="ORG-A-DISH",
        is_finished_product=True,
    )
    recipe_a = Recipe(
        organization_id=seed_test_data["org_a_id"],
        name="Organization A Recipe",
        yield_quantity=1,
        yield_unit="serving",
        selling_price=100,
        finished_product_id=finished_a.id,
    )
    db.add(recipe_a)
    db.flush()
    db.add(
        RecipeIngredient(
            recipe_id=recipe_a.id,
            product_id=ingredient_a.id,
            quantity_required=0.5,
        )
    )

    finished_b = _ingredient(
        db,
        seed_test_data["org_b_id"],
        name="Organization B Dish",
        sku="ORG-B-DISH",
        is_finished_product=True,
    )
    cross_tenant_recipe = Recipe(
        organization_id=seed_test_data["org_b_id"],
        name="Organization B Recipe With Foreign Ingredient",
        yield_quantity=1,
        yield_unit="serving",
        selling_price=100,
        finished_product_id=finished_b.id,
    )
    db.add(cross_tenant_recipe)
    db.flush()
    db.add(
        RecipeIngredient(
            recipe_id=cross_tenant_recipe.id,
            product_id=ingredient_a.id,
            quantity_required=0.5,
        )
    )
    db.commit()

    response_a = client.get(
        "/api/v1/onboarding/status",
        headers=_auth_headers(client, "owner_a@test.com"),
    )
    response_b = client.get(
        "/api/v1/onboarding/status",
        headers=_auth_headers(client, "owner_b@test.com"),
    )

    assert response_a.json()["steps"]["ingredients"]["completed"] is True
    assert response_a.json()["steps"]["recipes"]["completed"] is True
    assert response_b.json()["steps"]["ingredients"]["completed"] is False
    assert response_b.json()["steps"]["recipes"]["completed"] is False


def test_first_sale_is_optional_and_tenant_scoped(client, db, seed_test_data):
    headers_a = _auth_headers(client, "owner_a@test.com")
    headers_b = _auth_headers(client, "owner_b@test.com")

    db.add(Sale(organization_id=seed_test_data["org_b_id"], total_amount=100))
    db.commit()

    response_a = client.get("/api/v1/onboarding/status", headers=headers_a)
    response_b = client.get("/api/v1/onboarding/status", headers=headers_b)

    assert response_a.json()["steps"]["first_sale"]["completed"] is False
    assert response_b.json()["steps"]["first_sale"]["completed"] is True
    assert response_a.json()["completed"] is False
