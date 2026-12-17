"""First-order valve actuator with optional stiction (SPEC §2 control/valve.py).

The valve position follows the commanded position with first-order dynamics:

    dpos/dt = (command - pos) / tau

Optional stiction: the valve does not move until the command differs from the
current position by more than ``stiction`` (percent of travel, deadband +
stick-slip lumped into a single threshold).
"""
from __future__ import annotations


class Valve:
    """First-order pneumatic control valve actuator.

    Parameters
    ----------
    tau : float
        Actuator time constant [s].
    stiction : float
        Deadband threshold in percent of travel; 0 disables stiction.
    position : float
        Initial position [%].
    travel : tuple[float, float]
        Min/max travel [%].
    """

    def __init__(
        self,
        tau: float = 5.0,
        stiction: float = 0.0,
        position: float = 50.0,
        travel: tuple[float, float] = (0.0, 100.0),
    ) -> None:
        if tau <= 0:
            raise ValueError("tau must be positive")
        self.tau = float(tau)
        self.stiction = max(0.0, float(stiction))
        self.travel = (float(travel[0]), float(travel[1]))
        self.position = self._clip(position)

    def _clip(self, x: float) -> float:
        return max(self.travel[0], min(self.travel[1], float(x)))

    def update(self, command: float, dt: float) -> float:
        """Advance the actuator by dt given a new commanded position [%]."""
        if dt <= 0:
            raise ValueError("dt must be positive")
        command = self._clip(command)
        if self.stiction > 0.0 and abs(command - self.position) <= self.stiction:
            # Stuck: command change too small to overcome friction band.
            return self.position
        alpha = 1.0 - pow(2.718281828459045, -dt / self.tau)
        self.position = self._clip(self.position + alpha * (command - self.position))
        return self.position

    def opening(self) -> float:
        """Current opening as a fraction 0..1."""
        lo, hi = self.travel
        return (self.position - lo) / (hi - lo) if hi > lo else 0.0
