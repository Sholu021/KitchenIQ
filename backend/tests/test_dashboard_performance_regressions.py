from datetime import UTC, datetime, timedelta

import pytest

from app.models.models import (
    Organization,
    Product,
    Recipe,
    RecipeIngredient,
    Sale,
    SaleItem,
)
from app.services.analytics_service import demand_forecast, inventory_health


def _product(db, organization_id, name, **overrides):
    values = {
        "organization_id": organization_id,
        "name": name,
        "unit": "kg",
        "current_stock": 20,
        "reorder_level": 2,
        "cost_price": 10,
        "selling_price": 15,
        "is_finished_product": False,
    }
    values.update(overrides)
    product = Product(**values)
    db.add(product)
    db.flush()
    return product


def _recipe_with_ingredient(db, organization_id, ingredient, name):
    finished_product = _product(
        db,
        organization_id,
        f"{name} finished item",
        unit="pcs",
        is_finished_product=True,
    )
    recipe = Recipe(
        organization_id=organization_id,
        name=name,
        finished_product_id=finished_product.id,
        yield_quantity=1,
        yield_unit="serving",
        selling_price=100,
    )
    db.add(recipe)
    db.flush()
    db.add(RecipeIngredient(
        recipe_id=recipe.id,
        product_id=ingredient.id,
        quantity_required=2.0,
    ))
    db.flush()
    return recipe


def test_demand_forecast_aggregates_consumption_for_multiple_products(db):
    organization = Organization(name="Forecast Aggregation Test")
    db.add(organization)
    db.flush()

    flour = _product(db, organization.id, "Flour", current_stock=10)
    sugar = _product(db, organization.id, "Sugar", current_stock=5)
    flour_recipe = _recipe_with_ingredient(db, organization.id, flour, "Bread")
    sugar_recipe = _recipe_with_ingredient(db, organization.id, sugar, "Cake")

    sale_date = datetime.now(UTC) - timedelta(days=2)
    sale = Sale(organization_id=organization.id, sale_date=sale_date)
    db.add(sale)
    db.flush()
    db.add_all([
        SaleItem(sale_id=sale.id, recipe_id=flour_recipe.id, quantity=3),
        SaleItem(sale_id=sale.id, recipe_id=sugar_recipe.id, quantity=2),
    ])
    db.commit()

    result = demand_forecast(db, organization.id)
    by_name = {item["product_name"]: item for item in result}

    assert set(by_name) == {"Flour", "Sugar"}
    assert by_name["Flour"]["avg_daily_usage"] == pytest.approx(0.2)
    assert by_name["Flour"]["forecast_7_days"] == pytest.approx(1.4)
    assert by_name["Flour"]["forecast_15_days"] == pytest.approx(3.0)
    assert by_name["Flour"]["forecast_30_days"] == pytest.approx(6.0)
    assert by_name["Flour"]["recommended_order"] == pytest.approx(0)
    assert by_name["Sugar"]["avg_daily_usage"] == pytest.approx(0.13)


def test_demand_forecast_is_scoped_to_organization(db):
    organization_a = Organization(name="Forecast Org A")
    organization_b = Organization(name="Forecast Org B")
    db.add_all([organization_a, organization_b])
    db.flush()

    flour_a = _product(db, organization_a.id, "Flour A")
    flour_b = _product(db, organization_b.id, "Flour B")
    recipe_a = _recipe_with_ingredient(db, organization_a.id, flour_a, "Bread A")
    recipe_b = _recipe_with_ingredient(db, organization_b.id, flour_b, "Bread B")

    sale = Sale(
        organization_id=organization_b.id,
        sale_date=datetime.now(UTC) - timedelta(days=1),
    )
    db.add(sale)
    db.flush()
    db.add(SaleItem(sale_id=sale.id, recipe_id=recipe_b.id, quantity=50))
    db.commit()

    result = demand_forecast(db, organization_a.id)

    assert len(result) == 1
    assert result[0]["product_name"] == "Flour A"
    assert result[0]["avg_daily_usage"] == 0


def test_inventory_health_preserves_physical_stock_precedence(db):
    organization = Organization(name="Inventory Health Regression Test")
    db.add(organization)
    db.flush()

    out_of_stock = _product(
        db,
        organization.id,
        "Out of Stock",
        current_stock=0,
        reorder_level=5,
    )
    no_consumption = _product(
        db,
        organization.id,
        "No Consumption",
        current_stock=20,
        reorder_level=5,
    )
    db.commit()

    result = inventory_health(db, organization.id)
    by_id = {item["product_id"]: item for item in result["products"]}

    assert by_id[out_of_stock.id]["status"] == "REORDER NOW"
    assert by_id[no_consumption.id]["status"] == "NO CONSUMPTION"
    assert result["health_score"] == 0
