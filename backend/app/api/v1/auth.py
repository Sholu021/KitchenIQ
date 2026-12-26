import hashlib
import logging
import os
import secrets
import uuid

logger = logging.getLogger(__name__)
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Response, Request, status
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_current_user, require_owner, CSRF_COOKIE_NAME, ACCESS_COOKIE_NAME, REFRESH_COOKIE_NAME
from app.core.rate_limit import (
    limiter, get_auth_email_key, get_refresh_token_key, get_network_key,
    registration_network_limit, login_network_limit, demo_network_limit,
    refresh_network_limit,
)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    verify_password,
    get_password_hash,
    decode_token,
    REFRESH_TOKEN_EXPIRE_DAYS,
)
from app.models.models import Organization, User, AuditLog, Product, Recipe, Batch, AuthSessionRecord
from app.api.v1.ai import is_demo_account
from app.schemas.schemas import (
    RegisterOrgOwnerRequest,
    LoginRequest,
    RefreshTokenRequest,
    AuthSession,
    UserOut,
    SubscriptionUpgradeRequest,
    OrganizationDetailsOut
)

from app.core.auth_settings import validate_auth_settings

validate_auth_settings()

router = APIRouter(prefix="/auth", tags=["Authentication"])

COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").strip().lower() == "true"
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
COOKIE_DOMAIN = os.getenv("COOKIE_DOMAIN") or None
ACCESS_COOKIE_MAX_AGE = 15 * 60
REFRESH_COOKIE_MAX_AGE = 30 * 24 * 60 * 60

def _set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    csrf_token: str | None = None,
) -> None:
    # Keep the CSRF token stable while rotating refresh credentials. This
    # allows concurrent cookie-refresh requests to pass CSRF validation and
    # reach the bounded refresh-token replay/grace handling below.
    csrf_token = csrf_token or secrets.token_urlsafe(32)
    common = {"secure": COOKIE_SECURE, "httponly": True, "samesite": COOKIE_SAMESITE, "domain": COOKIE_DOMAIN, "path": "/"}
    response.set_cookie(ACCESS_COOKIE_NAME, access_token, max_age=ACCESS_COOKIE_MAX_AGE, **common)
    response.set_cookie(REFRESH_COOKIE_NAME, refresh_token, max_age=REFRESH_COOKIE_MAX_AGE, **common)
    response.set_cookie(CSRF_COOKIE_NAME, csrf_token, max_age=REFRESH_COOKIE_MAX_AGE, secure=COOKIE_SECURE, httponly=False, samesite=COOKIE_SAMESITE, domain=COOKIE_DOMAIN, path="/")

def _clear_auth_cookies(response: Response) -> None:
    for name in (ACCESS_COOKIE_NAME, REFRESH_COOKIE_NAME, CSRF_COOKIE_NAME):
        response.delete_cookie(name, domain=COOKIE_DOMAIN, path="/")


REFRESH_REPLAY_GRACE_SECONDS = 10


def _issue_auth_session(db: Session, user: User, response: Response) -> None:
    """Stage a session in the caller's transaction; caller commits all auth state together."""
    session_id = str(uuid.uuid4())
    token_id = str(uuid.uuid4())
    expires_at = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    db.add(AuthSessionRecord(id=session_id, user_id=user.id, refresh_token_jti=token_id, expires_at=expires_at))
    access = create_access_token(subject=user.id, session_id=session_id)
    refresh = create_refresh_token(subject=user.id, session_id=session_id, token_id=token_id)
    _set_auth_cookies(response, access, refresh)

@router.post("/register", response_model=AuthSession, status_code=status.HTTP_201_CREATED)
@limiter.limit(registration_network_limit, key_func=get_network_key)
@limiter.limit("5/hour", key_func=get_auth_email_key)
def register_organization_and_owner(
    req: RegisterOrgOwnerRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db)
):
    try:
        # Check if user email already exists
        existing_user = db.query(User).filter(
            User.email == req.owner_email
        ).first()

        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to complete registration with these details. If you already have an account, please sign in."
            )

        # Create Organization
        org = Organization(name=req.organization_name, subscription_tier="Pro", subscription_status="trialing", trial_ends_at=datetime.now(timezone.utc) + timedelta(days=14))
        db.add(org)
        db.flush()

        # Create Owner User
        hashed_password = get_password_hash(req.owner_password)

        owner = User(
            organization_id=org.id,
            full_name=req.owner_name,
            email=req.owner_email,
            hashed_password=hashed_password,
            role="Owner",
            is_active=True
        )
        db.add(owner)
        db.flush()

        # Create Audit Log
        audit = AuditLog(
            organization_id=org.id,
            user_id=owner.id,
            action="REGISTER_ORG_AND_OWNER",
            entity_type="organization",
            entity_id=org.id
        )
        db.add(audit)

        _issue_auth_session(db, owner, response)
        db.commit()
        db.refresh(owner)
        return AuthSession(role=owner.role, organization_id=owner.organization_id, user_name=owner.full_name)

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        logger.exception("Organization registration failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed. Please try again.",
        )

@router.post("/login", response_model=AuthSession)
@limiter.limit(login_network_limit, key_func=get_network_key)
@limiter.limit("10 per 15 minutes", key_func=get_auth_email_key)
def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.email == req.email).first()
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Audit Log
    audit = AuditLog(
        organization_id=user.organization_id,
        user_id=user.id,
        action="LOGIN",
        entity_type="user",
        entity_id=user.id
    )
    db.add(audit)
    _issue_auth_session(db, user, response)
    db.commit()
    return AuthSession(role=user.role, organization_id=user.organization_id, user_name=user.full_name)


@router.post("/demo", response_model=AuthSession)
@limiter.limit(demo_network_limit, key_func=get_network_key)
def demo_login(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Create/reuse the isolated public demo account and start a session."""
    demo_email = os.getenv("DEMO_EMAIL", "owner@kitcheniq.com")
    demo_org_name = os.getenv("DEMO_ORGANIZATION_NAME", "KitchenIQ Demo")

    user = db.query(User).filter(User.email == demo_email).first()

    if user:
        org = db.query(Organization).filter(Organization.id == user.organization_id).first()
        # The dedicated DEMO_EMAIL is the primary ownership key. Accept the
        # two historical demo tenant names used by previous seed/demo flows;
        # otherwise an existing seeded demo user is incorrectly rejected.
        allowed_demo_org_names = {
            demo_org_name,
            "KitchenIQ Demo",
            "KitchenIQ Demo Café",
        }
        if not user.is_active or not org or org.name not in allowed_demo_org_names:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Demo account is currently unavailable",
            )
    else:
        org = Organization(
            name=demo_org_name,
            subscription_tier="Pro",
            subscription_status="trialing",
            trial_ends_at=datetime.now(timezone.utc) + timedelta(days=14),
        )
        db.add(org)
        db.flush()

        user = User(
            organization_id=org.id,
            full_name="KitchenIQ Demo",
            email=demo_email,
            hashed_password=get_password_hash(secrets.token_urlsafe(32)),
            role="Owner",
            is_active=True,
        )
        db.add(user)
        db.flush()

        db.add(
            AuditLog(
                organization_id=org.id,
                user_id=user.id,
                action="CREATE_DEMO_ACCOUNT",
                entity_type="organization",
                entity_id=org.id,
            )
        )

    db.add(
        AuditLog(
            organization_id=user.organization_id,
            user_id=user.id,
            action="DEMO_LOGIN",
            entity_type="user",
            entity_id=user.id,
        )
    )
    _issue_auth_session(db, user, response)
    db.commit()

    return AuthSession(
        role=user.role,
        organization_id=user.organization_id,
        user_name=user.full_name,
    )


@router.post("/refresh", response_model=AuthSession)
@limiter.limit(refresh_network_limit, key_func=get_network_key)
@limiter.limit("30/minute", key_func=get_refresh_token_key)
def refresh_token(req: RefreshTokenRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    cookie_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if not req.refresh_token and cookie_refresh:
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        csrf_header = request.headers.get("X-CSRF-Token")
        if not csrf_cookie or not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
            raise HTTPException(status_code=403, detail="CSRF validation failed")
    raw = req.refresh_token or cookie_refresh
    payload = decode_token(raw) if raw else None
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    sid, jti, sub = payload.get("sid"), payload.get("jti"), payload.get("sub")
    try:
        user_id = int(sub)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token subject")
    if not sid or not jti:
        raise HTTPException(status_code=401, detail="Invalid refresh session")
    session = db.query(AuthSessionRecord).filter(AuthSessionRecord.id == sid).with_for_update().first()
    now = datetime.now(timezone.utc)
    if not session or session.revoked_at is not None:
        raise HTTPException(status_code=401, detail="Session is invalid or revoked")
    expiry = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=timezone.utc)
    if expiry <= now:
        session.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="Session has expired")
    if session.user_id != user_id:
        session.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="Refresh session does not belong to this user")
    # Emit one-way fingerprints only: never log JWTs, raw JTIs, or session IDs.
    fingerprint = lambda value: hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    if session.refresh_token_jti != jti:
        previous_rotated_at = session.refresh_rotated_at
        if previous_rotated_at and previous_rotated_at.tzinfo is None:
            previous_rotated_at = previous_rotated_at.replace(tzinfo=timezone.utc)
        is_recent_duplicate = (
            session.previous_refresh_token_jti == jti
            and previous_rotated_at is not None
            and (now - previous_rotated_at).total_seconds() <= REFRESH_REPLAY_GRACE_SECONDS
        )
        logger.warning(
            "Refresh token mismatch: session=%s presented_jti=%s current_jti=%s previous_jti=%s recent_duplicate=%s",
            fingerprint(sid),
            fingerprint(jti),
            fingerprint(session.refresh_token_jti),
            fingerprint(session.previous_refresh_token_jti) if session.previous_refresh_token_jti else "none",
            is_recent_duplicate,
        )
        if is_recent_duplicate:
            raise HTTPException(
                status_code=409,
                detail="Refresh token was just rotated; retry with the latest session",
            )
        session.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="Refresh token replay detected; session revoked")
    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        session.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="User not found or inactive")
    logger.info(
        "Refresh token accepted: session=%s presented_jti=%s",
        fingerprint(sid),
        fingerprint(jti),
    )
    next_jti = str(uuid.uuid4())
    # Generate replacement tokens before committing the rotation. If signing
    # fails, the transaction can roll back and the presented refresh token remains valid.
    access = create_access_token(subject=user.id, session_id=sid)
    refresh = create_refresh_token(subject=user.id, session_id=sid, token_id=next_jti)
    session.previous_refresh_token_jti = session.refresh_token_jti
    session.refresh_token_jti = next_jti
    session.refresh_rotated_at = now
    db.commit()
    _set_auth_cookies(response, access, refresh, csrf_token=request.cookies.get(CSRF_COOKIE_NAME))
    return AuthSession(role=user.role, organization_id=user.organization_id, user_name=user.full_name)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    authorization = request.headers.get("authorization", "").strip().split()
    bearer = authorization[1] if len(authorization) == 2 and authorization[0].lower() == "bearer" else ""
    raw = bearer or request.cookies.get(ACCESS_COOKIE_NAME, "")
    payload = decode_token(raw) if raw else None
    sid = payload.get("sid") if payload else None
    if sid:
        session = db.query(AuthSessionRecord).filter(AuthSessionRecord.id == sid, AuthSessionRecord.user_id == current_user.id, AuthSessionRecord.revoked_at.is_(None)).first()
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()
    _clear_auth_cookies(response)
    return None


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/organization", response_model=OrganizationDetailsOut)
def get_organization_details(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    org = db.query(Organization).filter(Organization.id == current_user.organization_id).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )
    
    # Compute usage counts
    products_count = db.query(Product).filter(Product.organization_id == org.id).count()
    recipes_count = db.query(Recipe).filter(Recipe.organization_id == org.id).count()
    batches_count = db.query(Batch).filter(
        Batch.organization_id == org.id,
        Batch.remaining_quantity > 0
    ).count()

    # Define limits
    products_limit = 3 if org.subscription_tier == "Free" and not is_demo_account(current_user, org) else None
    recipes_limit = 2 if org.subscription_tier == "Free" else None
    batches_limit = 5 if org.subscription_tier == "Free" else None

    return OrganizationDetailsOut(
        id=org.id,
        name=org.name,
        subscription_tier=org.subscription_tier,
        subscription_status=org.subscription_status,
        subscription_expires_at=org.subscription_expires_at,
        created_at=org.created_at,
        products_count=products_count,
        products_limit=products_limit,
        recipes_count=recipes_count,
        recipes_limit=recipes_limit,
        batches_count=batches_count,
        batches_limit=batches_limit
    )


@router.post("/organization/subscription", response_model=OrganizationDetailsOut)
def update_subscription(
    req: SubscriptionUpgradeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner)
):
    # Paid plans must be activated through the verified Razorpay billing flow.
    if req.tier != "Free":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Paid subscription changes must use the Razorpay billing flow.",
        )

    org = db.query(Organization).filter(Organization.id == current_user.organization_id).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    org.subscription_tier = "Free"
    org.subscription_status = "active"
    org.subscription_expires_at = None
    org.trial_ends_at = None

    db.add(
        AuditLog(
            organization_id=org.id,
            user_id=current_user.id,
            action="CHANGE_SUBSCRIPTION_FREE",
            entity_type="organization",
            entity_id=org.id,
        )
    )
    db.commit()
    db.refresh(org)

    products_count = db.query(Product).filter(Product.organization_id == org.id).count()
    recipes_count = db.query(Recipe).filter(Recipe.organization_id == org.id).count()
    batches_count = db.query(Batch).filter(
        Batch.organization_id == org.id,
        Batch.remaining_quantity > 0
    ).count()

    return OrganizationDetailsOut(
        id=org.id,
        name=org.name,
        subscription_tier=org.subscription_tier,
        subscription_status=org.subscription_status,
        subscription_expires_at=org.subscription_expires_at,
        created_at=org.created_at,
        products_count=products_count,
        products_limit=3,
        recipes_count=recipes_count,
        recipes_limit=2,
        batches_count=batches_count,
        batches_limit=5,
    )
