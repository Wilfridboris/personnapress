import logging
import uuid
from datetime import datetime, timezone

import stripe as stripe_sdk
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, update
from sqlmodel import select

from app.core.config import settings
from app.core.constants import PLAN_LIMITS, UNLIMITED, get_stripe_price_to_tier
from app.db.repositories.models import Campaign, Client, GenerationLog, Subscription, User
from app.schemas.subscription import PlanLimits, SubscriptionResponse

logger = logging.getLogger(__name__)

# Ensure stripe_client initializes the SDK key
import app.integrations.stripe_client  # noqa: F401


async def check_and_expire_trial(user_id: uuid.UUID, db: AsyncSession) -> str | None:
    """
    Called on every authenticated request. If status='trialing' and billing_cycle_end
    has passed, atomically updates status to 'trial_expired'. Returns the effective status.
    """
    result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = result.scalars().first()
    if sub is None:
        return None
    if (
        sub.status == "trialing"
        and datetime.now(timezone.utc) > sub.billing_cycle_end.replace(tzinfo=timezone.utc)
    ):
        sub.status = "trial_expired"
        sub.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()
    return sub.status


#: Statuses that block creating, generating and publishing (batch 12, s37).
#: Each maps to the 403 error code the frontend checks. ``unpaid`` is the Stripe
#: status after failed retries; it reads as "Payment due" like ``past_due``.
PLAN_BLOCKED_CODES: dict[str, str] = {
    "trial_expired": "TRIAL_EXPIRED",
    "past_due": "PAYMENT_DUE",
    "unpaid": "PAYMENT_DUE",
    "canceled": "PLAN_CANCELED",
    "incomplete_expired": "PLAN_CANCELED",
    "paused": "PLAN_CANCELED",
}


def _plan_blocked_message(code: str, action: str) -> str:
    if code == "PAYMENT_DUE":
        return f"Your last payment did not go through. Update your payment details to {action}."
    if code == "PLAN_CANCELED":
        return f"Your plan is canceled. Choose a plan to {action}."
    return f"Subscribe to {action}."


async def check_trial_not_expired(user_id: uuid.UUID, db: AsyncSession, action: str = "perform this action") -> None:
    """
    Raises HTTP 403 when the subscription blocks new work: an ended trial
    (``TRIAL_EXPIRED``), a failed payment (``past_due`` or ``unpaid``:
    ``PAYMENT_DUE``) or a canceled plan (``PLAN_CANCELED``). ``detail.status``
    carries the subscription status. Reading data is never gated by this.
    Calls check_and_expire_trial first so stale 'trialing' rows are transitioned atomically
    before the gate check, which prevents bypass by users who never hit /subscriptions/status.
    Call this BEFORE check_client_limit / check_campaign_limit / check_image_limit.
    """
    status = await check_and_expire_trial(user_id, db)
    code = PLAN_BLOCKED_CODES.get(status or "")
    if code is not None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {
                    "code": code,
                    "message": _plan_blocked_message(code, action),
                    "detail": {"status": status},
                }
            },
        )


async def check_client_limit(user_id: uuid.UUID, db: AsyncSession) -> None:
    # Lock subscription row to serialize concurrent create-client requests (TOCTOU guard).
    # If no subscription row exists, fall back to locking the user row.
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = sub_result.scalars().first()

    if sub is None:
        await db.execute(select(User).where(User.id == user_id).with_for_update())

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = sub.plan_tier if sub else "starter"

    limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["clients"]

    count_result = await db.execute(
        select(func.count()).select_from(Client).where(Client.user_id == user_id)
    )
    current: int = count_result.scalar() or 0

    if current >= limit:
        if plan_tier == "agency":
            raise HTTPException(
                status_code=400,
                detail={
                    "error": {
                        "code": "CLIENT_LIMIT_REACHED",
                        "message": (
                            f"You've reached your {limit}-client limit on the Agency plan. "
                            "Contact us to increase your limit."
                        ),
                        "detail": {"current": current, "limit": limit, "plan": plan_tier},
                    }
                },
            )
        next_tier_map = {"starter": "growth", "growth": "agency"}
        next_tier = next_tier_map.get(plan_tier, "agency")
        next_limit = PLAN_LIMITS.get(next_tier, PLAN_LIMITS["agency"])["clients"]
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "CLIENT_LIMIT_REACHED",
                    "message": (
                        f"You've reached your {limit}-client limit on the {plan_tier.capitalize()} plan. "
                        f"Upgrade to {next_tier.capitalize()} for up to {next_limit} clients."
                    ),
                    "detail": {
                        "current": current,
                        "limit": limit,
                        "plan": plan_tier,
                        "next_tier": next_tier,
                        "next_limit": next_limit,
                    },
                }
            },
        )


async def check_campaign_limit(db: AsyncSession, user_id: uuid.UUID) -> None:
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = sub_result.scalars().first()

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = sub.plan_tier if sub else "starter"

    limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["campaigns"]

    if sub:
        current: int = sub.campaigns_used
    else:
        await db.execute(select(User).where(User.id == user_id).with_for_update())
        count_result = await db.execute(
            select(func.count()).select_from(Campaign)
            .join(Client, Campaign.client_id == Client.id)
            .where(Client.user_id == user_id)
        )
        current = count_result.scalar() or 0

    if limit >= UNLIMITED:
        # Agency: no campaign cap; still increment counter so account screen stays accurate
        if sub:
            sub.campaigns_used = current + 1
            await db.flush()
        return

    if current >= limit:
        next_tier_map = {"starter": "growth", "growth": "agency"}
        next_tier = next_tier_map.get(plan_tier, "agency")
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "CAMPAIGN_LIMIT_EXCEEDED",
                    "message": (
                        f"You've reached your {limit}-campaign limit for this billing cycle. "
                        f"Upgrade to {next_tier.capitalize()} for more campaigns."
                    ),
                    "detail": {
                        "current": current,
                        "limit": limit,
                        "plan": plan_tier,
                        "next_tier": next_tier,
                    },
                }
            },
        )

    if sub:
        sub.campaigns_used = current + 1
        await db.flush()


async def check_roadmap_limit(db: AsyncSession, user_id: uuid.UUID) -> None:
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = sub_result.scalars().first()

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = (sub.plan_tier if sub else None) or "starter"

    limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["roadmaps"]

    if sub:
        current: int = sub.roadmaps_used
    else:
        current = 0

    if limit >= UNLIMITED:
        # Agency: no cap; still increment so account screen stays accurate
        if sub:
            sub.roadmaps_used = current + 1
            await db.flush()
        return

    if current >= limit:
        next_tier_map = {"starter": "growth", "growth": "agency"}
        next_tier = next_tier_map.get(plan_tier, "agency")
        if plan_tier == "starter":
            message = (
                "You've reached your 1-roadmap limit for this billing cycle. "
                "Upgrade to Growth for 4 roadmaps per month."
            )
        else:
            message = (
                f"You've reached your {limit}-roadmap limit for this billing cycle. "
                "Upgrade to Agency for unlimited roadmaps."
            )
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "ROADMAP_LIMIT_EXCEEDED",
                    "message": message,
                    "detail": {
                        "current": current,
                        "limit": limit,
                        "plan": plan_tier,
                        "next_tier": next_tier,
                    },
                }
            },
        )

    if sub:
        sub.roadmaps_used = current + 1
        await db.flush()


async def _give_back(db: AsyncSession, user_id: uuid.UUID, counter: str, counted_at: datetime) -> bool:
    sub = (
        await db.execute(select(Subscription).where(Subscription.user_id == user_id).with_for_update())
    ).scalars().first()
    if sub is None or (sub.billing_cycle_start is not None and counted_at < sub.billing_cycle_start):
        return False  # nothing was counted, or in a period whose count has started again since
    setattr(sub, counter, max(0, getattr(sub, counter) - 1))
    await db.flush()
    return True


async def give_back_campaign(db: AsyncSession, user_id: uuid.UUID, *, counted_at: datetime) -> bool:
    """Undo one ``check_campaign_limit`` for a Campaign the person did not get. The caller commits.

    ``counted_at`` is when it was counted (naive UTC): only the current billing period is given back.
    """
    return await _give_back(db, user_id, "campaigns_used", counted_at)


async def give_back_roadmap(db: AsyncSession, user_id: uuid.UUID, *, counted_at: datetime) -> bool:
    """Undo one ``check_roadmap_limit`` for a week plan the person did not get. The caller commits."""
    return await _give_back(db, user_id, "roadmaps_used", counted_at)


async def check_image_limit_batch(db: AsyncSession, user_id: uuid.UUID, count: int) -> tuple[int, int]:
    """Return (allowed, blocked) images given remaining quota. Never raises."""
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id)
    )
    sub = sub_result.scalars().first()

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = sub.plan_tier if sub else "starter"

    limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["image_gens"]
    current: int = sub.image_gen_used if sub else 0

    if limit >= UNLIMITED:
        return (count, 0)

    allowed = max(0, min(count, limit - current))
    blocked = count - allowed
    return (allowed, blocked)


async def check_image_limit(db: AsyncSession, user_id: uuid.UUID) -> None:
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == user_id).with_for_update()
    )
    sub = sub_result.scalars().first()

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = sub.plan_tier if sub else "starter"

    limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["image_gens"]

    if sub:
        current: int = sub.image_gen_used
    else:
        await db.execute(select(User).where(User.id == user_id).with_for_update())
        count_result = await db.execute(
            select(func.coalesce(func.sum(GenerationLog.replicate_count), 0))
            .where(
                GenerationLog.user_id == user_id,
                GenerationLog.replicate_count.isnot(None),
            )
        )
        current = int(count_result.scalar() or 0)

    if current >= limit:
        next_tier_map = {"starter": "growth", "growth": "agency"}
        next_tier = next_tier_map.get(plan_tier, "agency")
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "IMAGE_LIMIT_EXCEEDED",
                    "message": (
                        f"You've reached your {limit}-image limit for this billing cycle. "
                        f"Upgrade to {next_tier.capitalize()} for more image generations."
                    ),
                    "detail": {
                        "current": current,
                        "limit": limit,
                        "plan": plan_tier,
                        "next_tier": next_tier,
                    },
                }
            },
        )

    if sub:
        sub.image_gen_used = current + 1
        await db.flush()


async def get_user_plan_info(user_id: uuid.UUID, db: AsyncSession) -> tuple[str, int]:
    result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    sub = result.scalar_one_or_none()

    if sub and sub.status in ("canceled", "expired", "past_due"):
        plan_tier = "starter"
    else:
        plan_tier = sub.plan_tier if sub else "starter"

    client_limit = PLAN_LIMITS.get(plan_tier, PLAN_LIMITS["starter"])["clients"]
    return plan_tier, client_limit


# ── Clipping tier (Story 31.11) ──────────────────────────────────────────────

#: Statuses that end paid access to metered clipping work (transcription and
#: suggestion runs cost real money per use, so these do not fall back to the
#: starter allowance the way client and campaign limits do).
#: ``incomplete`` (first payment not made yet) and ``paused`` are included too,
#: and (batch 12, s37) ``past_due`` like every other blocked status.
CLIPPING_LAPSED_STATUSES = frozenset(
    {"canceled", "expired", "trial_expired", "past_due", "unpaid", "incomplete", "incomplete_expired", "paused"}
)


def resolve_clipping_tier(sub: Subscription | None, *, now: datetime | None = None) -> str:
    """The ``CLIPPING_PLAN_LIMITS`` key for a subscription row (pure).

    * no row: ``starter`` (the fallback every other plan limit uses);
    * ``trialing``: ``trial``, or ``lapsed`` once the trial end has passed
      (the row may not have been flipped to ``trial_expired`` yet) or when the
      row has no end date (fail closed: a trial must end);
    * cancelled, expired, past due, unpaid or an ended trial: ``lapsed``
      (batch 12: the blocked statuses refuse new work everywhere);
    * otherwise the row's ``plan_tier``; an unknown tier is ``starter``.
    """
    if sub is None:
        return "starter"
    status = (sub.status or "").lower()
    if status == "trialing":
        end = sub.billing_cycle_end
        now = now or datetime.now(timezone.utc)
        if end is None:
            logger.warning("trialing subscription without an end date; clipping treats it as lapsed")
            return "lapsed"
        end_aware = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        return "lapsed" if now > end_aware else "trial"
    if status in CLIPPING_LAPSED_STATUSES:
        return "lapsed"
    tier = (sub.plan_tier or "").lower()
    if tier in PLAN_LIMITS:
        return tier
    logger.warning("unknown plan tier %r for clipping limits; using starter", sub.plan_tier)
    return "starter"


async def _load_subscription(db: AsyncSession, user_id: uuid.UUID) -> Subscription | None:
    result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    return result.scalars().first()


async def get_clipping_tier(db: AsyncSession, user_id: uuid.UUID) -> str:
    """The clipping tier for ``user_id``; ``unverified`` when the plan cannot be read.

    The lookup runs in a savepoint so a failed query does not poison the
    caller's transaction (which may already hold the per-user allowance lock).
    Failing closed means no new transcription or suggestion run starts until
    the plan can be read again; reads and edits of existing work still work.
    """
    try:
        async with db.begin_nested():
            sub = await _load_subscription(db, user_id)
    except Exception:  # noqa: BLE001 - any lookup failure fails closed
        logger.exception("clipping plan lookup failed user=%s", user_id)
        return "unverified"
    return resolve_clipping_tier(sub)


async def get_subscription(user_id: str, db: AsyncSession) -> SubscriptionResponse:
    uid = uuid.UUID(user_id)
    result = await db.execute(select(Subscription).where(Subscription.user_id == uid))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "SUBSCRIPTION_NOT_FOUND", "message": "Subscription not found.", "detail": {}}},
        )
    count_result = await db.execute(
        select(func.count()).select_from(Client).where(Client.user_id == uid)
    )
    clients_count: int = count_result.scalar() or 0
    limits = PLAN_LIMITS.get(sub.plan_tier, PLAN_LIMITS["starter"])
    return SubscriptionResponse(
        plan_tier=sub.plan_tier,
        status=sub.status,
        campaigns_used=sub.campaigns_used,
        clients_count=clients_count,
        image_gen_used=sub.image_gen_used,
        roadmaps_used=sub.roadmaps_used,
        billing_cycle_start=sub.billing_cycle_start,
        billing_cycle_end=sub.billing_cycle_end,
        plan_limits=PlanLimits(**limits),
    )


async def create_billing_portal_session(user_id: str, db: AsyncSession) -> str:
    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "USER_NOT_FOUND", "message": "User not found.", "detail": {}}},
        )
    if not user.stripe_customer_id:
        customer = stripe_sdk.Customer.create(email=user.email, metadata={"user_id": user_id})
        user.stripe_customer_id = customer.id
        db.add(user)
        await db.commit()

    try:
        session = stripe_sdk.billing_portal.Session.create(
            customer=user.stripe_customer_id,
            return_url=settings.APP_URL + "/account",
        )
    except stripe_sdk.error.InvalidRequestError as e:
        if e.code == "resource_missing":
            # Stale customer ID (e.g. from test mode) — recreate in current mode
            customer = stripe_sdk.Customer.create(email=user.email, metadata={"user_id": user_id})
            user.stripe_customer_id = customer.id
            db.add(user)
            await db.commit()
            session = stripe_sdk.billing_portal.Session.create(
                customer=user.stripe_customer_id,
                return_url=settings.APP_URL + "/account",
            )
        else:
            raise

    return session.url


async def create_checkout_session(user_id: str, plan: str, db: AsyncSession) -> str:
    """Creates a Stripe Checkout Session for the given plan tier."""
    price_map = {v: k for k, v in get_stripe_price_to_tier().items()}
    price_id = price_map.get(plan)
    if not price_id:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_PLAN", "message": "Invalid plan.", "detail": {}}}
        )

    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "NOT_FOUND", "message": "User not found.", "detail": {}}}
        )

    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == uuid.UUID(user_id)))
    sub = sub_result.scalars().first()
    if sub and sub.status == "active":
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "ALREADY_SUBSCRIBED", "message": "Already have an active subscription.", "detail": {}}}
        )

    kwargs: dict = {
        "mode": "subscription",
        "line_items": [{"price": price_id, "quantity": 1}],
        "success_url": settings.APP_URL + "/account?checkout_success=1",
        "cancel_url": settings.APP_URL + "/pricing",
        "allow_promotion_codes": True,
        "client_reference_id": user_id,
    }
    if user.stripe_customer_id:
        kwargs["customer"] = user.stripe_customer_id
    else:
        kwargs["customer_email"] = user.email

    session = stripe_sdk.checkout.Session.create(**kwargs)
    return session.url


async def handle_stripe_webhook(event: dict, db: AsyncSession) -> None:
    event_type = event.get("type")
    if event_type in ("customer.subscription.updated", "customer.subscription.created"):
        await _handle_subscription_updated(event["data"]["object"], db)
    elif event_type == "customer.subscription.deleted":
        await _handle_subscription_deleted(event["data"]["object"], db)
    elif event_type == "checkout.session.completed":
        cs = event["data"]["object"]
        customer_id = cs.get("customer")
        if not customer_id:
            return
        client_ref = cs.get("client_reference_id")
        customer_email = (cs.get("customer_details") or {}).get("email")
        matched = False
        if client_ref:
            try:
                user_uuid = uuid.UUID(client_ref)
                result = await db.execute(
                    update(User)
                    .where(User.id == user_uuid)
                    .values(stripe_customer_id=customer_id)
                )
                if result.rowcount > 0:
                    await db.commit()
                    matched = True
            except ValueError:
                pass
        if not matched and customer_email:
            result = await db.execute(
                update(User)
                .where(User.email == customer_email)
                .values(stripe_customer_id=customer_id)
            )
            if result.rowcount == 0:
                logger.warning(
                    "checkout.session.completed: no user matched (client_ref=%s, email=%s)",
                    client_ref,
                    customer_email,
                )
            else:
                await db.commit()
        elif not matched:
            logger.warning(
                "checkout.session.completed: no client_reference_id or customer_email (customer=%s)",
                customer_id,
            )
    else:
        logger.info("Unhandled Stripe event type: %s", event_type)


def _from_stripe_time(seconds: int | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=timezone.utc).replace(tzinfo=None)


def _store_billing_period(sub: Subscription, start: datetime | None, end: datetime | None) -> None:
    """Store the period Stripe reports; a later start is a new month, so usage starts at 0 again.

    A trial that becomes a paid plan also gets a later start. The same event
    twice changes nothing, and an older one arriving late is ignored.
    """
    current = sub.billing_cycle_start
    if start is not None and current is not None and start < current:
        logger.info("ignored an older billing period for subscription %s", sub.id)
        return
    if start is not None:
        if current is None or start > current:
            sub.campaigns_used = 0
            sub.roadmaps_used = 0
            sub.image_gen_used = 0
        sub.billing_cycle_start = start
    if end is not None:
        sub.billing_cycle_end = end


async def _handle_subscription_updated(sub_obj: dict, db: AsyncSession) -> None:
    stripe_sub_id = sub_obj.get("id")
    result = await db.execute(
        select(Subscription).where(Subscription.stripe_sub_id == stripe_sub_id).with_for_update()
    )
    sub = result.scalar_one_or_none()
    if not sub:
        # Trial users have stripe_sub_id=NULL — fall back to matching by Stripe customer ID
        customer_id = sub_obj.get("customer")
        if customer_id:
            user_result = await db.execute(select(User).where(User.stripe_customer_id == customer_id))
            user = user_result.scalar_one_or_none()
            if user:
                sub_result = await db.execute(
                    select(Subscription).where(Subscription.user_id == user.id).with_for_update()
                )
                sub = sub_result.scalar_one_or_none()
        if not sub:
            logger.warning(
                "No subscription found for stripe_sub_id=%s customer=%s",
                stripe_sub_id,
                sub_obj.get("customer"),
            )
            return
        # Stamp the stripe_sub_id so future events match directly
        sub.stripe_sub_id = stripe_sub_id

    price_to_tier = get_stripe_price_to_tier()
    items = sub_obj.get("items", {}).get("data", [])
    first_item = items[0] if items else {}
    if first_item:
        price_id = first_item.get("price", {}).get("id")
        if price_id and price_id in price_to_tier:
            sub.plan_tier = price_to_tier[price_id]

    sub.status = sub_obj.get("status", sub.status)
    if sub.status == "active":
        sub.deletion_scheduled_at = None  # cancel any pending deletion when user subscribes

    # Stripe API 2026-06-24.dahlia moved billing periods from subscription root to item level
    period_start = first_item.get("current_period_start") or sub_obj.get("current_period_start")
    period_end = first_item.get("current_period_end") or sub_obj.get("current_period_end")
    _store_billing_period(sub, _from_stripe_time(period_start), _from_stripe_time(period_end))
    sub.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()


async def _handle_subscription_deleted(sub_obj: dict, db: AsyncSession) -> None:
    stripe_sub_id = sub_obj.get("id")
    result = await db.execute(select(Subscription).where(Subscription.stripe_sub_id == stripe_sub_id))
    sub = result.scalar_one_or_none()
    if not sub:
        logger.info("No subscription found for stripe_sub_id: %s", stripe_sub_id)
        return

    sub.status = "canceled"
    sub.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
