from sqlalchemy.orm import Session, joinedload
from app.core.performance_diagnostics import timed_phase
from sqlalchemy import case, func
from datetime import date, datetime, time, timedelta, UTC
from zoneinfo import ZoneInfo
from app.models.models import (
    Sale,
    SaleItem,
    Recipe,
    Product,
    PurchaseOrder,
    Batch,
)

from app.services.analytics_service import (
    calculate_inventory_value,
    calculate_inventory_health_score,
    get_low_stock_products,
    get_expiring_batches,
    get_dead_stock,
)

from app.services.notification_service import (
    unread_count,
)


BUSINESS_TIMEZONE = ZoneInfo("Asia/Kolkata")


def get_ist_today():
    """Return the current business date in India Standard Time."""
    return datetime.now(BUSINESS_TIMEZONE).date()


def get_ist_date_bounds(day=None):
    """Return [IST midnight, next IST midnight) as UTC-aware datetimes."""
    day = day or get_ist_today()
    start_local = datetime.combine(day, time.min, tzinfo=BUSINESS_TIMEZONE)
    end_local = datetime.combine(
        day + timedelta(days=1),
        time.min,
        tzinfo=BUSINESS_TIMEZONE,
    )
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def get_ist_month_bounds(day=None):
    """Return [first day of IST month, first day of next month) in UTC."""
    day = day or get_ist_today()
    month_start = day.replace(day=1)
    if month_start.month == 12:
        next_month_start = month_start.replace(
            year=month_start.year + 1,
            month=1,
        )
    else:
        next_month_start = month_start.replace(month=month_start.month + 1)
    return (
        get_ist_date_bounds(month_start)[0],
        get_ist_date_bounds(next_month_start)[0],
    )



def get_last_seven_days_sales_trend(
    db: Session,
    organization_id: int,
    today=None,
):
    """Return seven IST calendar days of sales totals using one SQL query."""
    from datetime import datetime, time, timedelta, UTC
    from zoneinfo import ZoneInfo
    from sqlalchemy import case

    business_timezone = ZoneInfo("Asia/Kolkata")
    today = today or datetime.now(business_timezone).date()
    first_day = today - timedelta(days=6)

    # Sale.sale_date is stored as a UTC timestamp. Build each IST calendar
    # day's half-open interval, then compare using UTC-aware boundaries.
    day_ranges = []
    for offset in range(7):
        local_day = first_day + timedelta(days=offset)
        local_start = datetime.combine(
            local_day, time.min, tzinfo=business_timezone
        )
        local_end = local_start + timedelta(days=1)
        day_ranges.append((
            local_day,
            local_start.astimezone(UTC),
            local_end.astimezone(UTC),
        ))

    first_start = day_ranges[0][1]
    final_end = day_ranges[-1][2]
    daily_totals = [
        func.coalesce(
            func.sum(
                case(
                    (
                        (Sale.sale_date >= start_at)
                        & (Sale.sale_date < end_at),
                        Sale.total_amount,
                    ),
                    else_=0.0,
                )
            ),
            0.0,
        ).label(f"day_{offset}")
        for offset, (_, start_at, end_at) in enumerate(day_ranges)
    ]

    row = (
        db.query(*daily_totals)
        .filter(
            Sale.organization_id == organization_id,
            Sale.sale_date >= first_start,
            Sale.sale_date < final_end,
        )
        .one()
    )

    return [
        {
            "date": local_day.strftime("%b %d"),
            "amount": float(row[offset] or 0.0),
        }
        for offset, (local_day, _, _) in enumerate(day_ranges)
    ]


def dashboard_overview(
    db: Session,
    organization_id: int,
):
    inventory = calculate_inventory_value(
        db=db,
        organization_id=organization_id,
    )

    low_stock = get_low_stock_products(
        db=db,
        organization_id=organization_id,
    )

    health = calculate_inventory_health_score(
        db=db,
        organization_id=organization_id,
        low_stock_products=low_stock,
    )

    notifications = unread_count(
        db=db,
        organization_id=organization_id,
    )

    po_counts = (
        db.query(
            func.coalesce(
                func.sum(case((PurchaseOrder.status == "DRAFT", 1), else_=0)),
                0,
            ).label("draft"),
            func.coalesce(
                func.sum(case((PurchaseOrder.status == "PENDING_APPROVAL", 1), else_=0)),
                0,
            ).label("pending_approval"),
            func.coalesce(
                func.sum(case((PurchaseOrder.status == "SENT", 1), else_=0)),
                0,
            ).label("sent"),
        )
        .filter(PurchaseOrder.organization_id == organization_id)
        .one()
    )
    draft_pos = int(po_counts.draft or 0)
    pending_pos = int(po_counts.pending_approval or 0)
    sent_pos = int(po_counts.sent or 0)

    today = get_ist_today()
    today_start, tomorrow_start = get_ist_date_bounds(today)
    week_start = get_ist_date_bounds(today - timedelta(days=6))[0]
    month_start = get_ist_month_bounds(today)[0]
    now_utc = datetime.now(UTC)

    today_sales_filter = (
        (Sale.sale_date >= today_start)
        & (Sale.sale_date < tomorrow_start)
        & (Sale.sale_date < now_utc)
    )
    week_sales_filter = (
        (Sale.sale_date >= week_start)
        & (Sale.sale_date < tomorrow_start)
        & (Sale.sale_date < now_utc)
    )
    month_sales_filter = (
        (Sale.sale_date >= month_start)
        & (Sale.sale_date < now_utc)
    )

    sales_metrics = (
        db.query(
            func.coalesce(
                func.sum(case((today_sales_filter, Sale.total_amount), else_=0)),
                0,
            ).label("sales_today"),
            func.coalesce(
                func.sum(case((week_sales_filter, Sale.total_amount), else_=0)),
                0,
            ).label("sales_week"),
            func.coalesce(
                func.sum(case((month_sales_filter, Sale.total_amount), else_=0)),
                0,
            ).label("sales_month"),
            func.coalesce(
                func.sum(case((today_sales_filter, 1), else_=0)),
                0,
            ).label("orders_today"),
            func.coalesce(func.sum(Sale.gross_profit), 0).label("gross_profit"),
        )
        .filter(Sale.organization_id == organization_id)
        .one()
    )
    sales_today = sales_metrics.sales_today or 0
    sales_week = sales_metrics.sales_week or 0
    sales_month = sales_metrics.sales_month or 0
    orders_today = int(sales_metrics.orders_today or 0)
    gross_profit = sales_metrics.gross_profit or 0

    return {
        "inventory": {
            "value": inventory["inventory_value"],
            "health_score": health["score"],
            "grade": health["grade"],
            "active_batches": inventory["active_batches"],
            "total_units": inventory["total_units"],
        },
        "sales": {
            "today": round(sales_today, 2),
            "this_week": round(sales_week, 2),
            "this_month": round(sales_month, 2),
            "orders_today": orders_today,
            "gross_profit": round(gross_profit, 2),
            "gross_profit_scope": "all_time",
        },
        "stock": {
            "low_stock": len(low_stock),
        },
        "purchase_orders": {
            "draft": draft_pos,
            "pending_approval": pending_pos,
            "sent": sent_pos,
        },
        "notifications": {
            "unread": notifications,
        },
    }

def get_top_selling_recipes(
    db: Session,
    organization_id: int,
):
    results = (
        db.query(
            Recipe.name.label("recipe_name"),
            func.sum(SaleItem.quantity).label("quantity_sold"),
            func.sum(
                func.coalesce(
                    func.nullif(SaleItem.revenue, 0),
                    SaleItem.quantity * func.nullif(SaleItem.unit_price, 0),
                    SaleItem.quantity * Recipe.selling_price,
                )
            ).label("revenue"),
        )
        .join(SaleItem, SaleItem.recipe_id == Recipe.id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.organization_id == organization_id)
        .group_by(Recipe.id, Recipe.name)
        .order_by(func.sum(SaleItem.quantity).desc())
        .limit(5)
        .all()
    )

    return [
        {
            "recipe_name": r.recipe_name,
            "quantity_sold": float(r.quantity_sold or 0),
            "revenue": float(r.revenue or 0),
        }
        for r in results
    ]
def get_top_profitable_items(
    db: Session,
    organization_id: int,
):
    rows = (
        db.query(
            SaleItem.recipe_id,
            Recipe.name.label("recipe_name"),
            func.sum(SaleItem.quantity).label("quantity_sold"),
            func.sum(SaleItem.revenue).label("revenue"),
            func.sum(SaleItem.cost_of_goods_sold).label("cogs"),
            func.sum(SaleItem.gross_profit).label("profit"),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(Recipe, Recipe.id == SaleItem.recipe_id)
        .filter(
            Sale.organization_id == organization_id,
        )
        .group_by(
            SaleItem.recipe_id,
            Recipe.name,
        )
        .order_by(
            func.sum(SaleItem.gross_profit).desc(),
        )
        .limit(10)
        .all()
    )

    return {
        "count": len(rows),
        "items": [
            {
                "recipe_id": row.recipe_id,
                "recipe_name": row.recipe_name,
                "quantity_sold": int(row.quantity_sold),
                "revenue": round(float(row.revenue), 2),
                "cogs": round(float(row.cogs), 2),
                "profit": round(float(row.profit), 2),
                "margin": round(
                    (float(row.profit) / float(row.revenue) * 100)
                    if row.revenue else 0,
                    2,
                ),
            }
            for row in rows
        ],
    }
 
def get_top_selling_products(
    db: Session,
    organization_id: int,
    limit: int = 5,
):
    rows = (
        db.query(
            Recipe.id.label("product_id"),
            Recipe.name.label("product_name"),
            func.sum(SaleItem.quantity).label("quantity_sold"),
        )
        .join(SaleItem, SaleItem.recipe_id == Recipe.id)
        .filter(Recipe.organization_id == organization_id)
        .group_by(Recipe.id, Recipe.name)
        .order_by(func.sum(SaleItem.quantity).desc())
        .limit(limit)
        .all()
    )

    return [
        {
            "product_id": row.product_id,
            "product_name": row.product_name,
            "quantity_sold": int(row.quantity_sold or 0),
        }
        for row in rows
    ]

def get_low_stock_items(
    db: Session,
    organization_id: int,
):
    products = (
        db.query(Product)
        .filter(
            Product.organization_id == organization_id,
            Product.is_finished_product.is_(False),
            Product.reorder_level > 0,
            Product.current_stock <= Product.reorder_level,
        )
        .order_by(Product.current_stock.asc())
        .all()
    )

    return [
        {
            "id": p.id,
            "name": p.name,
            "stock": float(p.current_stock),
            "unit": p.unit,
            "reorder_level": float(p.reorder_level),
        }
        for p in products
    ]

def _serialize_expiry_batches(batches, today):
    return [
        {
            "id": batch.id,
            "name": batch.product.name,
            "quantity": float(batch.remaining_quantity),
            "unit": batch.product.unit,
            "expiry_date": batch.expiry_date,
            "days_left": (batch.expiry_date - today).days,
        }
        for batch in batches
    ]


@timed_phase("expiry_service")
def get_expiring_items(
    db: Session,
    organization_id: int,
):
    """Return positive-stock batches expiring from today through day 30."""
    today = get_ist_today()
    in_30_days = today + timedelta(days=30)

    batches = (
        db.query(Batch)
        .join(Product, Product.id == Batch.product_id)
        .options(joinedload(Batch.product))
        .filter(
            Batch.organization_id == organization_id,
            Product.organization_id == organization_id,
            Batch.remaining_quantity > 0,
            Batch.expiry_date.isnot(None),
            Batch.expiry_date >= today,
            Batch.expiry_date <= in_30_days,
        )
        .order_by(Batch.expiry_date.asc(), Batch.id.asc())
        .limit(10)
        .all()
    )

    return _serialize_expiry_batches(batches, today)


@timed_phase("expiry_service")
def get_expired_items(
    db: Session,
    organization_id: int,
):
    """Return the total expired-batch count and a capped 10-item preview."""
    today = get_ist_today()

    expired_filters = (
        Batch.organization_id == organization_id,
        Product.organization_id == organization_id,
        Batch.remaining_quantity > 0,
        Batch.expiry_date.isnot(None),
        Batch.expiry_date < today,
    )

    total_count = (
        db.query(func.count(Batch.id))
        .join(Product, Product.id == Batch.product_id)
        .filter(*expired_filters)
        .scalar()
    )

    batches = (
        db.query(Batch)
        .join(Product, Product.id == Batch.product_id)
        .options(joinedload(Batch.product))
        .filter(*expired_filters)
        .order_by(Batch.expiry_date.asc(), Batch.id.asc())
        .limit(10)
        .all()
    )

    return {
        "count": int(total_count or 0),
        "items": _serialize_expiry_batches(batches, today),
    }


def get_inventory_value_trend(
    db: Session,
    organization_id: int,
    days: int = 30,
):
    start_date = datetime.utcnow() - timedelta(days=days)

    rows = (
        db.query(
            func.date(Batch.created_at).label("date"),
            func.sum(
                Batch.remaining_quantity * Batch.purchase_price
            ).label("inventory_value"),
        )
        .filter(
            Batch.organization_id == organization_id,
            Batch.created_at >= start_date,
            Batch.remaining_quantity > 0,
        )
        .group_by(func.date(Batch.created_at))
        .order_by(func.date(Batch.created_at))
        .all()
    )

    return [
        {
            "date": str(row.date),
            "inventory_value": round(
                float(row.inventory_value or 0),
                2,
            ),
        }
        for row in rows
    ]

def get_inventory_turnover(
    db: Session,
    organization_id: int,
):
    # Total COGS
    total_cogs = (
        db.query(
            func.coalesce(
                func.sum(Sale.cost_of_goods_sold),
                0.0,
            )
        )
        .filter(
            Sale.organization_id == organization_id,
        )
        .scalar()
    )

    # Current inventory value
    inventory_value = (
        db.query(
            func.coalesce(
                func.sum(
                    Batch.remaining_quantity
                    * Batch.purchase_price
                ),
                0.0,
            )
        )
        .filter(
            Batch.organization_id == organization_id,
            Batch.remaining_quantity > 0,
        )
        .scalar()
    )

    turnover = (
        round(float(total_cogs) / float(inventory_value), 2)
        if inventory_value > 0
        else 0
    )

    return {
        "inventory_turnover": turnover,
        "total_cogs": round(float(total_cogs), 2),
        "inventory_value": round(float(inventory_value), 2),
    }