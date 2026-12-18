"""Per-adapter circuit breaker for concurrent calls on one asyncio event loop."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic

logger = logging.getLogger(__name__)


class CircuitOpen(RuntimeError):
    """A dependency is cooling down or already has one recovery probe."""


class CircuitBreaker:
    def __init__(
        self,
        component: str,
        *,
        failures: tuple[type[Exception], ...] = (TimeoutError, ConnectionError),
        threshold: int = 2,
        cooldown: float = 30.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if threshold < 1 or cooldown <= 0:
            raise ValueError("threshold and cooldown must be positive")
        self.component = component
        self._failures = failures
        self._threshold = threshold
        self._cooldown = cooldown
        self._clock = clock
        self._consecutive = 0
        self._retry_at: float | None = None
        self._probing = False
        self._generation = 0

    @contextmanager
    def attempt(self) -> Iterator[None]:
        # All state changes are synchronous. Only the guarded operation yields
        # to other callers. Late results cannot reset a newer open circuit.
        probe = self._retry_at is not None
        if self._retry_at is not None:
            if self._clock() < self._retry_at or self._probing:
                raise CircuitOpen(self.component)
            self._probing = True
        generation = self._generation
        try:
            yield
        except self._failures as exc:
            if generation == self._generation:
                self._consecutive += 1
                if self._consecutive >= self._threshold:
                    self._generation += 1
                    self._retry_at = self._clock() + self._cooldown
                    logger.warning(
                        "dependency cooldown started",
                        extra={
                            "component": self.component,
                            "error_type": type(exc).__name__,
                            "cooldown_seconds": self._cooldown,
                        },
                    )
            raise
        else:
            if generation == self._generation:
                if probe:
                    logger.info("dependency recovered", extra={"component": self.component})
                self._consecutive = 0
                self._retry_at = None
        finally:
            if probe:
                self._probing = False
