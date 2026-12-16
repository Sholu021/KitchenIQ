from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import get_db, require_staff
from app.models.models import Product, Recipe, RecipeIngredient, Sale, User

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])


@router.get("/status")
def get_onboarding_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    """Return onboarding progress derived from the authenticated tenant's data."""
    organization_id = current_user.organization_id

    ingredient_query = db.query(Product.id).filter(
        Product.organization_id == organization_id,
        Product.is_active.is_(True),
        Product.is_finished_product.is_(False),
    )
    ingredients_completed = ingredient_query.first() is not None

    stocked_ingredient_query = db.query(Product.id).filter(
        Product.organization_id == organization_id,
        Product.is_active.is_(True),
        Product.is_finished_product.is_(False),
        Product.current_stock > 0,
    )
    opening_stock_completed = stocked_ingredient_query.first() is not None

    complete_recipe_query = (
        db.query(Recipe.id)
        .join(RecipeIngredient, RecipeIngredient.recipe_id == Recipe.id)
        .join(Product, Product.id == RecipeIngredient.product_id)
        .filter(
            Recipe.organization_id == organization_id,
            Product.organization_id == organization_id,
            Product.is_active.is_(True),
            Product.is_finished_product.is_(False),
            RecipeIngredient.quantity_required > 0,
        )
        .distinct()
    )
    recipes_completed = complete_recipe_query.first() is not None

    first_sale_completed = (
        db.query(Sale.id)
        .filter(Sale.organization_id == organization_id)
        .first()
        is not None
    )

    required_completed = int(ingredients_completed) + int(opening_stock_completed)
    next_step = (
        "ingredients" if not ingredients_completed
        else "opening_stock" if not opening_stock_completed
        else None
    )

    return {
        "completed": required_completed == 2,
        "steps": {
            "ingredients": {
                "completed": ingredients_completed,
                "required": True,
            },
            "opening_stock": {
                "completed": opening_stock_completed,
                "required": True,
            },
            "recipes": {
                "completed": recipes_completed,
                "required": False,
            },
            "first_sale": {
                "completed": first_sale_completed,
                "required": False,
            },
            "ai_insights": {
                "completed": False,
                "required": False,
                "tracking_supported": False,
            },
        },
        "progress_percentage": round(required_completed / 2 * 100),
        "required_steps_completed": required_completed,
        "required_steps_total": 2,
        "next_step": next_step,
    }
