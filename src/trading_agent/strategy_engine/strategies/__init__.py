"""Independent strategy modules in stable registry order."""
from .liquidity_sweep_reversal import LiquiditySweepReversal
from .market_structure_breakout import MarketStructureBreakout
from .fvg_retracement import FVGRetracement
from .order_block_breaker_retest import OrderBlockBreakerRetest
from .premium_discount_reversal import PremiumDiscountReversal
from .trend_pullback_continuation import TrendPullbackContinuation
from .multi_timeframe_confluence import MultiTimeframeConfluence

STRATEGIES = (
    LiquiditySweepReversal,
    MarketStructureBreakout,
    FVGRetracement,
    OrderBlockBreakerRetest,
    PremiumDiscountReversal,
    TrendPullbackContinuation,
    MultiTimeframeConfluence,
)
