"""
Thread-safe Circuit Breaker for external AI / HTTP provider calls.
Transitions: CLOSED -> OPEN (after failure_threshold consecutive failures)
-> HALF_OPEN (after recovery_timeout_seconds) -> CLOSED (on probe success)
or OPEN (on probe failure).
"""

import threading
import time
from typing import Any, Callable, Dict, Optional, TypeVar

T = TypeVar("T")


class CircuitBreakerOpenError(RuntimeError):
    """Raised when a call is rejected because the circuit breaker is open."""


class CircuitBreaker:
    STATE_CLOSED = "closed"
    STATE_OPEN = "open"
    STATE_HALF_OPEN = "half_open"

    def __init__(
        self,
        name: str,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
        half_open_max_calls: int = 1,
    ):
        self.name = name
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_seconds = max(1.0, recovery_timeout_seconds)
        self.half_open_max_calls = max(1, half_open_max_calls)

        self._lock = threading.Lock()
        self._state = self.STATE_CLOSED
        self._failure_count = 0
        self._last_failure_time: Optional[float] = None
        self._half_open_in_flight = 0
        self._total_opened = 0
        self._total_short_circuited = 0
        self._last_error: Optional[str] = None

    def _current_state_unlocked(self) -> str:
        if self._state == self.STATE_OPEN and self._last_failure_time is not None:
            if (time.monotonic() - self._last_failure_time) >= self.recovery_timeout_seconds:
                self._state = self.STATE_HALF_OPEN
                self._half_open_in_flight = 0
        return self._state

    @property
    def state(self) -> str:
        with self._lock:
            return self._current_state_unlocked()

    def allow_request(self) -> bool:
        with self._lock:
            state = self._current_state_unlocked()
            if state == self.STATE_CLOSED:
                return True
            if state == self.STATE_HALF_OPEN:
                if self._half_open_in_flight < self.half_open_max_calls:
                    self._half_open_in_flight += 1
                    return True
                self._total_short_circuited += 1
                return False
            self._total_short_circuited += 1
            return False

    def record_success(self) -> None:
        with self._lock:
            self._state = self.STATE_CLOSED
            self._failure_count = 0
            self._last_failure_time = None
            self._half_open_in_flight = 0
            self._last_error = None

    def record_failure(self, error: Optional[Exception] = None) -> None:
        with self._lock:
            self._last_error = str(error)[:200] if error else None
            if self._state == self.STATE_HALF_OPEN:
                self._state = self.STATE_OPEN
                self._last_failure_time = time.monotonic()
                self._half_open_in_flight = 0
                self._total_opened += 1
                return

            self._failure_count += 1
            if self._failure_count >= self.failure_threshold:
                self._state = self.STATE_OPEN
                self._last_failure_time = time.monotonic()
                self._total_opened += 1

    def call(self, fn: Callable[[], T]) -> T:
        if not self.allow_request():
            raise CircuitBreakerOpenError(f"Circuit breaker '{self.name}' is OPEN.")
        try:
            result = fn()
        except Exception as exc:
            self.record_failure(exc)
            raise
        self.record_success()
        return result

    def reset(self) -> None:
        with self._lock:
            self._state = self.STATE_CLOSED
            self._failure_count = 0
            self._last_failure_time = None
            self._half_open_in_flight = 0
            self._last_error = None

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            state = self._current_state_unlocked()
            retry_after = 0.0
            if state == self.STATE_OPEN and self._last_failure_time is not None:
                elapsed = time.monotonic() - self._last_failure_time
                retry_after = max(0.0, round(self.recovery_timeout_seconds - elapsed, 2))
            return {
                "name": self.name,
                "state": state,
                "failure_count": self._failure_count,
                "failure_threshold": self.failure_threshold,
                "recovery_timeout_seconds": self.recovery_timeout_seconds,
                "retry_after_seconds": retry_after,
                "total_opened": self._total_opened,
                "total_short_circuited": self._total_short_circuited,
                "last_error": self._last_error,
            }


_REGISTRY_LOCK = threading.Lock()
_REGISTRY: Dict[str, CircuitBreaker] = {}


def get_circuit_breaker(
    name: str,
    failure_threshold: int = 3,
    recovery_timeout_seconds: float = 30.0,
) -> CircuitBreaker:
    with _REGISTRY_LOCK:
        cb = _REGISTRY.get(name)
        if cb is None:
            cb = CircuitBreaker(
                name=name,
                failure_threshold=failure_threshold,
                recovery_timeout_seconds=recovery_timeout_seconds,
            )
            _REGISTRY[name] = cb
        return cb


def get_all_circuit_breaker_states() -> Dict[str, Dict[str, Any]]:
    with _REGISTRY_LOCK:
        return {name: cb.snapshot() for name, cb in _REGISTRY.items()}
