from sqlalchemy.orm import Session
from datetime import date, timedelta, datetime, UTC
import logging
from time import perf_counter
from sqlalchemy import func
from sqlalchemy.orm import contains_eager, joinedload

from app.core.performance_diagnostics import diagnostics_enabled

logger = logging.getLogger(__name__)


def _measure_inventory_valuation_phase(phase: str, operation):
    """Log one inventory valuation sub-phase without business data."""
    if not diagnostics_enabled():
        return operation()
    started = perf_counter()
    try:
        return operation()
    finally:
        logger.info(
            "INVENTORY_VALUATION_PHASE phase=%s elapsed_ms=%.2f",
            phase,
            (perf_counter() - started) * 1000,
        )


from app.models.models import (
    Product,
    Batch,
    Sale,
    SaleItem,
    RecipeIngredient,
    InventoryTransaction,
)

def _measure_inventory_health_phase(phase: str, operation):
    """Log one inventory-health sub-phase without business data."""
    if not diagnostics_enabled():
        return operation()
    started = perf_counter()
    try:
        return operation()
    finally:
        logger.info(
            "INVENTORY_HEALTH_PHASE phase=%s elapsed_ms=%.2f",
            phase,
            (perf_counter() - started) * 1000,
        )


def calculate_inventory_value(
    db: Session,
    organization_id: int,
):
    # Inventory valuation only consumes these four Product fields.
    # Project them directly instead of hydrating full ORM Product entities.
    # Keep the organization predicate unchanged for tenant isolation.
    product_query = (
        db.query(
            Product.id,
            Product.current_stock,
            Product.cost_price,
            Product.is_finished_product,
        )
        .filter(Product.organization_id == organization_id)
    )

    product_query_started = perf_counter()
    product_result = db.execute(product_query.statement)
    product_execute_ms = (perf_counter() - product_query_started) * 1000
    if diagnostics_enabled():
        logger.info(
            "INVENTORY_VALUATION_PHASE phase=product_query_execute elapsed_ms=%.2f",
            product_execute_ms,
        )

    # The projection returns lightweight rows, avoiding Product ORM
    # materialization while keeping fetch timing independently measurable.
    products = _measure_inventory_valuation_phase(
        "product_result_fetch",
        product_result.all,
    )

    # Value batch-tracked stock at receipt cost, but never count more batch
    # quantity than the product ledger reports. Consume batches in FEFO order
    # so an inconsistent batch ledger cannot inflate inventory valuation.
    # Fetch only the six columns used by valuation. This avoids hydrating
    # complete Batch ORM entities while retaining the same tenant filter and
    # FEFO ordering. Row fetching remains separately measurable.
    batch_query = (
        db.query(
            Batch.id,
            Batch.product_id,
            Batch.remaining_quantity,
            Batch.purchase_price,
            Batch.expiry_date,
            Batch.received_at,
        )
        .filter(
            Batch.organization_id == organization_id,
            Batch.remaining_quantity > 0,
        )
        .order_by(
            Batch.product_id.asc(),
            Batch.expiry_date.is_(None),
            Batch.expiry_date.asc(),
            Batch.received_at.asc(),
            Batch.id.asc(),
        )
    )

    batch_execute_started = perf_counter()
    batch_result = db.execute(batch_query.statement)
    batch_execute_ms = (perf_counter() - batch_execute_started) * 1000
    if diagnostics_enabled():
        logger.info(
            "INVENTORY_VALUATION_PHASE phase=batch_query_execute elapsed_ms=%.2f",
            batch_execute_ms,
        )

    batches = _measure_inventory_valuation_phase(
        "batch_result_fetch",
        batch_result.all,
    )

    def group_batches():
        grouped = {}
        for batch in batches:
            grouped.setdefault(batch.product_id, []).append(batch)
        return grouped

    batches_by_product = _measure_inventory_valuation_phase(
        "batch_grouping",
        group_batches,
    )

    def calculate_values():
        inventory_value = 0.0
        raw_material_value = 0.0
        finished_goods_value = 0.0
        total_units = 0.0
        active_batches = 0

        for product in products:
            stock = max(float(product.current_stock or 0), 0.0)
            cost = float(product.cost_price or 0)
            remaining_stock = stock
            batch_value = 0.0

            for batch in batches_by_product.get(product.id, []):
                if remaining_stock <= 0:
                    break
                valued_quantity = min(
                    max(float(batch.remaining_quantity or 0), 0.0),
                    remaining_stock,
                )
                if valued_quantity <= 0:
                    continue
                batch_value += valued_quantity * float(batch.purchase_price or 0)
                remaining_stock -= valued_quantity
                active_batches += 1

            # Any stock without a corresponding batch is legacy/manual stock.
            value = batch_value + remaining_stock * cost

            inventory_value += value
            total_units += stock

            if product.is_finished_product:
                finished_goods_value += value
            else:
                raw_material_value += value

        return {
            "inventory_value": round(inventory_value, 2),
            "raw_material_value": round(raw_material_value, 2),
            "finished_goods_value": round(finished_goods_value, 2),
            "active_batches": active_batches,
            "total_units": round(total_units, 2),
        }

    return _measure_inventory_valuation_phase(
        "fefo_valuation",
        calculate_values,
    )

def calculate_inventory_health_score(
    db: Session,
    organization_id: int,
    low_stock_products: list | None = None,
):
    low_stock = (
        low_stock_products
        if low_stock_products is not None
        else get_low_stock_products(
            db=db,
            organization_id=organization_id,
        )
    )

    expiring = _measure_inventory_health_phase(
        "expiring_batches",
        lambda: get_expiring_batches(
            db=db,
            organization_id=organization_id,
            days=7,
        ),
    )

    dead_stock = _measure_inventory_health_phase(
        "dead_stock",
        lambda: get_dead_stock(
            db=db,
            organization_id=organization_id,
        ),
    )

    health = _measure_inventory_health_phase(
        "inventory_health",
        lambda: inventory_health(
            db=db,
            organization_id=organization_id,
        ),
    )

    health_products = health.get("products", [])

    healthy_products = sum(
        1
        for item in health_products
        if item["status"] == "OK"
    )

    reorder_now = sum(
        1
        for item in health_products
        if item["status"] == "REORDER NOW"
    )

    low_stock_count = len(low_stock)
    expiring_count = len(expiring)
    dead_stock_count = len(dead_stock)

    score = 100
    score -= reorder_now * 15
    score -= low_stock_count * 8
    score -= expiring_count * 5
    score -= dead_stock_count * 10

    score = max(score, 0)
    if score >= 90:
        grade = "A"
    elif score >= 75:
        grade = "B"
    elif score >= 60:
        grade = "C"
    else:
        grade = "D"

    return {
        "score": score,
        "grade": grade,
        "healthy_products": healthy_products,
        "low_stock": low_stock_count,
        "expiring": expiring_count,
        "dead_stock": dead_stock_count,
        "reorder_now": reorder_now,
    }

def get_dead_stock(
    db: Session,
    organization_id: int,
    days: int = 30,
):
    cutoff = date.today()

    # Match the existing Python predicate exactly: the calendar date of
    # received_at must be on or before cutoff - days. PostgreSQL's date()
    # uses the connection timezone, matching the timezone on datetimes
    # returned by that same connection and then evaluated by .date().
    batch_query = (
        db.query(Batch)
        .filter(
            Batch.organization_id == organization_id,
            Batch.remaining_quantity > 0,
            func.date(Batch.received_at) <= cutoff - timedelta(days=days),
        )
        .options(joinedload(Batch.product))
    )
    # Split SQL execution from row fetching / ORM hydration. Keep the
    # original ORM query, tenant predicate, eager-load option, and result
    # shape; this is instrumentation only.
    dead_stock_execute_started = perf_counter()
    dead_stock_result = db.execute(batch_query.statement)
    if diagnostics_enabled():
        logger.info(
            "INVENTORY_HEALTH_PHASE phase=dead_stock_query_execute elapsed_ms=%.2f",
            (perf_counter() - dead_stock_execute_started) * 1000,
        )

    batches = _measure_inventory_health_phase(
        "dead_stock_result_fetch",
        lambda: dead_stock_result.unique().scalars().all(),
    )

    def build_dead_stock_results():
        results = []
        for batch in batches:
            if not batch.received_at:
                continue
            age = (cutoff - batch.received_at.date()).days
            if age >= days:
                results.append(
                    {
                        "product": batch.product.name,
                        "batch_number": batch.batch_number,
                        "remaining_quantity": batch.remaining_quantity,
                        "purchase_price": batch.purchase_price,
                        "inventory_value": round(
                            batch.remaining_quantity * batch.purchase_price,
                            2,
                        ),
                        "days_in_stock": age,
                        "expiry_date": batch.expiry_date,
                    }
                )
        results.sort(
            key=lambda x: x["inventory_value"],
            reverse=True,
        )
        return results

    return _measure_inventory_health_phase(
        "dead_stock_processing",
        build_dead_stock_results,
    )

def get_inventory_aging(
    db: Session,
    organization_id: int,
):
    today = date.today()

    buckets = {
        "0_30_days": {"units": 0.0, "value": 0.0},
        "31_60_days": {"units": 0.0, "value": 0.0},
        "61_90_days": {"units": 0.0, "value": 0.0},
        "90_plus_days": {"units": 0.0, "value": 0.0},
    }

    batches = (
        db.query(Batch)
        .filter(
            Batch.organization_id == organization_id,
            Batch.remaining_quantity > 0,
        )
        .all()
    )

    for batch in batches:

        if not batch.received_at:
            continue

        age = (today - batch.received_at.date()).days

        value = (
            batch.remaining_quantity
            * batch.purchase_price
        )

        if age <= 30:
            bucket = buckets["0_30_days"]

        elif age <= 60:
            bucket = buckets["31_60_days"]

        elif age <= 90:
            bucket = buckets["61_90_days"]

        else:
            bucket = buckets["90_plus_days"]

        bucket["units"] += batch.remaining_quantity
        bucket["value"] += value

    for bucket in buckets.values():
        bucket["units"] = round(bucket["units"], 2)
        bucket["value"] = round(bucket["value"], 2)

    return buckets


def get_low_stock_products(
    db: Session,
    organization_id: int,
):
    products = (
        db.query(Product)
        .filter(
            Product.organization_id == organization_id,
            Product.is_finished_product == False,
            Product.reorder_level > 0,
            Product.current_stock <= Product.reorder_level,
        )
        .order_by(Product.current_stock.asc())
        .all()
    )
    result = []

    for product in products:
        recommended = max(
            product.preferred_order_quantity,
            product.reorder_level * 2 - product.current_stock,
        )

        result.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "current_stock": product.current_stock,
                "reorder_level": product.reorder_level,
                "recommended_order": recommended,
                "unit": product.unit,
            }
        )
    return result

def get_expiring_batches(
    db: Session,
    organization_id: int,
    days: int = 7,
):
    today = date.today()
    limit = today + timedelta(days=days)

    batch_query = (
        db.query(Batch)
        .join(Product, Product.id == Batch.product_id)
        .filter(
            Batch.organization_id == organization_id,
            Batch.remaining_quantity > 0,
            Batch.expiry_date != None,
            Batch.expiry_date >= today,
            Batch.expiry_date <= limit,
            Product.is_finished_product == False,
        )
        .options(contains_eager(Batch.product))
        .order_by(Batch.expiry_date.asc())
    )
    batches = _measure_inventory_health_phase(
        "expiring_query_fetch",
        batch_query.all,
    )

    def build_expiring_results():
        results = []
        for batch in batches:
            results.append(
                {
                    "batch_id": batch.id,
                    "batch_number": batch.batch_number,
                    "product_id": batch.product.id,
                    "product_name": batch.product.name,
                    "expiry_date": batch.expiry_date,
                    "days_remaining": (
                        batch.expiry_date - today
                    ).days,
                    "remaining_quantity": batch.remaining_quantity,
                    "unit": batch.product.unit,
                }
            )
        return results

    return _measure_inventory_health_phase(
        "expiring_result_build",
        build_expiring_results,
    )

def _get_forecast_products(db: Session, organization_id: int):
    return (
        db.query(Product)
        .filter(
            Product.organization_id == organization_id,
            Product.is_finished_product.is_(False),
        )
        .order_by(Product.name)
        .all()
    )


def _get_product_consumption_totals(
    db: Session,
    organization_id: int,
    start_date: datetime,
):
    rows = (
        db.query(
            RecipeIngredient.product_id,
            func.coalesce(
                func.sum(
                    SaleItem.quantity * RecipeIngredient.quantity_required
                ),
                0,
            ),
        )
        .join(
            SaleItem,
            SaleItem.recipe_id == RecipeIngredient.recipe_id,
        )
        .join(
            Sale,
            Sale.id == SaleItem.sale_id,
        )
        .filter(
            Sale.organization_id == organization_id,
            Sale.sale_date >= start_date,
        )
        .group_by(RecipeIngredient.product_id)
        .all()
    )
    return {product_id: total_used for product_id, total_used in rows}


def _build_demand_forecast(
    db: Session,
    organization_id: int,
    products: list[Product],
):
    start_date = datetime.now(UTC) - timedelta(days=30)
    consumption_by_product = _measure_inventory_health_phase(
        "consumption_aggregation",
        lambda: _get_product_consumption_totals(
            db=db,
            organization_id=organization_id,
            start_date=start_date,
        ),
    )

    def build_forecast():
        forecast = []
        for product in products:
            total_used = consumption_by_product.get(product.id, 0) or 0
            avg_daily_usage = round(float(total_used) / 30, 2)

            if avg_daily_usage > 0:
                days_remaining = round(
                    product.current_stock / avg_daily_usage,
                    1,
                )

                lead_time = 3          # supplier delivery days
                safety_stock = 7       # safety buffer

                target_stock = (
                    avg_daily_usage *
                    (lead_time + safety_stock)
                )
                target_stock = max(target_stock, product.reorder_level)
                recommended_order = max(
                    0,
                    round(target_stock - product.current_stock, 2),
                )
            else:
                days_remaining = None
                recommended_order = 0

            forecast.append(
                {
                    "product_id": product.id,
                    "product_name": product.name,
                    "current_stock": float(product.current_stock),
                    "avg_daily_usage": avg_daily_usage,
                    "forecast_7_days": round(avg_daily_usage * 7, 2),
                    "forecast_15_days": round(avg_daily_usage * 15, 2),
                    "forecast_30_days": round(avg_daily_usage * 30, 2),
                    "days_remaining": days_remaining,
                    "recommended_order": recommended_order,
                    "lead_time_days": product.lead_time_days,
                    "unit": product.unit,
                }
            )

        return forecast

    return _measure_inventory_health_phase(
        "forecast_calculation",
        build_forecast,
    )

def demand_forecast(
    db: Session,
    organization_id: int,
):
    products = _get_forecast_products(db, organization_id)
    return _build_demand_forecast(db, organization_id, products)


def inventory_health(
    db: Session,
    organization_id: int,
):
    products = _measure_inventory_health_phase(
        "forecast_products_fetch",
        lambda: _get_forecast_products(db, organization_id),
    )
    forecast = _build_demand_forecast(db, organization_id, products)

    def classify_products():
        products_by_id = {product.id: product for product in products}
        results = []
        for item in forecast:
            product = products_by_id.get(item["product_id"])
            lead_time = product.lead_time_days if product else 3
            safety_days = 3
            reorder_trigger = lead_time + safety_days
            warning_trigger = reorder_trigger * 2

            # Physical stock thresholds must take precedence over demand history.
            # Otherwise a product with zero recent sales can be labelled
            # "NO CONSUMPTION" and excluded from the health score even when it is
            # critically low or completely out of stock.
            current_stock = float(item["current_stock"] or 0)
            reorder_level = float(product.reorder_level or 0) if product else 0

            if current_stock <= 0:
                status = "REORDER NOW"
            elif reorder_level > 0 and current_stock <= reorder_level:
                status = "REORDER NOW"
            elif item["days_remaining"] is None:
                status = "NO CONSUMPTION"
            elif item["days_remaining"] <= reorder_trigger:
                status = "REORDER NOW"
            elif item["days_remaining"] <= warning_trigger:
                status = "LOW STOCK"
            else:
                status = "OK"

            results.append(
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"],
                    "current_stock": item["current_stock"],
                    "avg_daily_usage": item["avg_daily_usage"],
                    "days_remaining": item["days_remaining"],
                    "status": status,
                }
            )
        return results

    results = _measure_inventory_health_phase(
        "status_classification",
        classify_products,
    )

    def calculate_score():
        health_candidates = [
            item
            for item in results
            if item["status"] != "NO CONSUMPTION"
        ]
        if health_candidates:
            healthy_count = sum(
                1 for item in health_candidates if item["status"] == "OK"
            )
            return round((healthy_count / len(health_candidates)) * 100)
        return 100

    health_score = _measure_inventory_health_phase(
        "health_score_calculation",
        calculate_score,
    )

    return {
        "health_score": health_score,
        "products": results,
    }
