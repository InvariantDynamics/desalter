"""PID controller with anti-windup (SPEC §3 control contract).

Duck-typed contract used by the engine:

    pid = PID(setpoint, kp, ki, kd, output_limits)
    out = pid.update(measured, dt)
"""
from __future__ import annotations


class PID:
    """Discrete PID with integral clamping (anti-windup) and derivative on measurement."""

    def __init__(
        self,
        setpoint: float,
        kp: float = 1.0,
        ki: float = 0.0,
        kd: float = 0.0,
        output_limits: tuple[float, float] = (0.0, 100.0),
    ) -> None:
        self.setpoint = float(setpoint)
        self.kp = float(kp)
        self.ki = float(ki)
        self.kd = float(kd)
        self.output_limits = (float(output_limits[0]), float(output_limits[1]))
        self._integral = 0.0
        self._prev_measured: float | None = None

    def update(self, measured: float, dt: float) -> float:
        """Compute control output given the current measurement and timestep."""
        if dt <= 0:
            raise ValueError("dt must be positive")
        lo, hi = self.output_limits
        error = self.setpoint - float(measured)

        # Provisional integral (trapezoid-free, explicit Euler).
        new_integral = self._integral + error * dt

        # Derivative on measurement to avoid setpoint kick.
        if self._prev_measured is None:
            deriv = 0.0
        else:
            deriv = -(float(measured) - self._prev_measured) / dt

        output = self.kp * error + self.ki * new_integral + self.kd * deriv

        # Anti-windup: only accept the new integral if output stays in range,
        # or if the integral drives the output back toward the range.
        if lo <= output <= hi:
            self._integral = new_integral
        else:
            # Try with previous integral (clamping) — if still saturated and the
            # error pushes further into saturation, freeze the integral.
            output_no_int = self.kp * error + self.ki * self._integral + self.kd * deriv
            if (output > hi and error < 0) or (output < lo and error > 0):
                self._integral = new_integral
                output = self.kp * error + self.ki * self._integral + self.kd * deriv
            else:
                output = output_no_int

        self._prev_measured = float(measured)
        return max(lo, min(hi, output))

    def reset(self) -> None:
        self._integral = 0.0
        self._prev_measured = None
