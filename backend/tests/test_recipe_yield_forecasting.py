from datetime import datetime, timedelta, UTC

import pytest

from app.models.models import (
    Organization,
    Product,
    Recipe,
    RecipeIngredient,
    Sale,
    SaleItem,
)
from app.services.forecast_service import calculate_product_forecast
from app.services.reorder_service import smart_reorder


def _add_sale_line(db, organization_id, ingredient, *, recipe_name, yield_quantity,
                   ingredient_quantity, sale_quantity, days_ago=1):
    finished_product = Product(
        organization_id=organization_id,
        name=f"{recipe_name} menu item",
        unit="portion",
        current_stock=0,
        cost_price=0,
        selling_price=20,
        is_finished_product=True,
    )
    db.add(finished_product)
    db.flush()

    recipe = Recipe(
        organization_id=organization_id,
        name=recipe_name,
        yield_quantity=yield_quantity,
        yield_unit="portion",
        selling_price=20,
        finished_product_id=finished_product.id,
    )
    db.add(recipe)
    db.flush()
    db.add(RecipeIngredient(
        recipe_id=recipe.id,
        product_id=ingredient.id,
        quantity_required=ingredient_quantity,
    ))

    sale = Sale(
        organization_id=organization_id,
        sale_date=datetime.now(UTC) - timedelta(days=days_ago),
        total_amount=20 * sale_quantity,
    )
    db.add(sale)
    db.flush()
    db.add(SaleItem(
        sale_id=sale.id,
        recipe_id=recipe.id,
        quantity=sale_quantity,
        unit_price=20,
        revenue=20 * sale_quantity,
    ))
    return recipe


def test_forecast_and_smart_reorder_normalize_ingredient_usage_by_recipe_yield(db):
    organization = Organization(name="Recipe Yield Forecast Test")
    db.add(organization)
    db.flush()

    flour = Product(
        organization_id=organization.id,
        name="Flour",
        unit="kg",
        current_stock=50,
        cost_price=80,
        selling_price=100,
        is_finished_product=False,
    )
    db.add(flour)
    db.flush()

    # Recipe A: 2 kg per 20 portions; 100 portions consume 10 kg.
    _add_sale_line(
        db, organization.id, flour,
        recipe_name="Batch Pancakes",
        yield_quantity=20,
        ingredient_quantity=2,
        sale_quantity=100,
    )
    # Recipe B also consumes flour: 1 kg per 10 portions; 20 portions consume 2 kg.
    _add_sale_line(
        db, organization.id, flour,
        recipe_name="Batch Waffles",
        yield_quantity=10,
        ingredient_quantity=1,
        sale_quantity=20,
    )
    db.commit()

    forecast = calculate_product_forecast(
        db=db,
        organization_id=organization.id,
        product_id=flour.id,
        days=30,
    )
    smart = smart_reorder(db=db, organization_id=organization.id)
    flour_recommendation = next(
        item for item in smart["recommendations"]
        if item["product_id"] == flour.id
    )

    # Total actual usage is 12 kg over the 30-day period, not 220 kg.
    assert forecast["avg_daily_usage"] == pytest.approx(12 / 30, abs=0.01)
    assert forecast["forecast_30_days"] == pytest.approx(12, abs=0.01)
    assert flour_recommendation["average_daily_usage"] == pytest.approx(12 / 30, abs=0.01)
    assert flour_recommendation["recommended_order"] == pytest.approx(0, abs=0.01)


def test_forecast_does_not_count_sales_from_another_organization(db):
    organization_a = Organization(name="Forecast Tenant A")
    organization_b = Organization(name="Forecast Tenant B")
    db.add_all([organization_a, organization_b])
    db.flush()

    flour = Product(
        organization_id=organization_a.id,
        name="Tenant A Flour",
        unit="kg",
        current_stock=5,
        cost_price=80,
        selling_price=100,
        is_finished_product=False,
    )
    db.add(flour)
    db.flush()

    foreign_finished = Product(
        organization_id=organization_b.id,
        name="Tenant B Menu Item",
        unit="portion",
        current_stock=0,
        cost_price=0,
        selling_price=20,
        is_finished_product=True,
    )
    db.add(foreign_finished)
    db.flush()
    foreign_recipe = Recipe(
        organization_id=organization_b.id,
        name="Tenant B Recipe",
        yield_quantity=1,
        yield_unit="portion",
        selling_price=20,
        finished_product_id=foreign_finished.id,
    )
    db.add(foreign_recipe)
    db.flush()
    db.add(RecipeIngredient(
        recipe_id=foreign_recipe.id,
        product_id=flour.id,
        quantity_required=10,
    ))
    foreign_sale = Sale(
        organization_id=organization_b.id,
        sale_date=datetime.now(UTC) - timedelta(days=1),
        total_amount=200,
    )
    db.add(foreign_sale)
    db.flush()
    db.add(SaleItem(
        sale_id=foreign_sale.id,
        recipe_id=foreign_recipe.id,
        quantity=20,
        unit_price=10,
        revenue=200,
    ))
    db.commit()

    forecast = calculate_product_forecast(
        db=db,
        organization_id=organization_a.id,
        product_id=flour.id,
        days=30,
    )
    assert forecast["avg_daily_usage"] == 0
    assert forecast["forecast_30_days"] == 0
