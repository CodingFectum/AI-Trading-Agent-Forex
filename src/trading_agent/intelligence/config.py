from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class IntelligenceConfig:
    internal_left: int = 2
    internal_right: int = 2
    external_left: int = 5
    external_right: int = 5
    equal_tolerance: float = 0.0  # absolute price units
    displacement_atr: float = 1.5
    sweep_rejection_bars: int = 3
    ob_lookback: int = 20
    regime_window: int = 20
    zone_max_age: int = 500

    def __post_init__(self):
        for n in (self.internal_left, self.internal_right, self.external_left,
                  self.external_right, self.sweep_rejection_bars, self.ob_lookback,
                  self.regime_window, self.zone_max_age):
            if not isinstance(n, int) or isinstance(n, bool) or n < 1:
                raise ValueError("Window sizes must be positive integers")
        if self.external_left <= self.internal_left or self.external_right <= self.internal_right:
            raise ValueError("External pivot windows must exceed internal windows")
        if not isfinite(self.equal_tolerance) or self.equal_tolerance < 0:
            raise ValueError("Invalid equal tolerance")
        if not isfinite(self.displacement_atr) or self.displacement_atr <= 0:
            raise ValueError("Invalid displacement threshold")
