"""Premium gating — the switch for the paid tier.

How the paid version turns on (deliberately boring):
  1. The code ships dormant. PREMIUM_ENABLED defaults to off, and
     every paid user starts on plan 'free'.
  2. At growth (Gate 2: 20-user beta, 10+ opening daily after 2
     weeks), set PREMIUM_ENABLED=1 and wire Stripe Checkout; its
     webhook flips a user's plan to 'paid' (see db.set_plan).
  3. Until then, free users see locked preview cards (premium.py)
     and the /upgrade waitlist — demand is measured before billing
     is built.

Nothing in the free briefing imports premium code paths. The only
coupling is this helper: has_feature(user, name).
"""
import os

# Global kill switch. Off until the paid tier launches.
PREMIUM_ENABLED = os.environ.get("PREMIUM_ENABLED", "") == "1"

# The paid feature set. Anything that reads slide content beyond the
# newest deck's key points lives behind one of these names.
PAID_FEATURES = {"slide_ai", "ask_slides", "practice", "whats_new"}

PRICE = "$15/semester"


def plan_of(user):
    return (user or {}).get("plan") or "free"


def is_paid(user):
    return plan_of(user) == "paid"


def has_feature(user, name):
    """True only when the tier is switched on AND this user pays."""
    if name not in PAID_FEATURES:
        return False
    return PREMIUM_ENABLED and is_paid(user)
