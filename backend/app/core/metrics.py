"""
Thread-safe application metrics with latency histograms (p50/p95/p99),
cache hit/miss counters, timeout tracking, and Prometheus text exposition.
Uses normalized route templates to prevent label cardinality explosion.
"""

from collections import deque
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

LATENCY_BUCKETS_MS: Tuple[float, ...] = (
    10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 10000.0
)


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


def _escape_label(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


class MetricsRegistry:
    def __init__(self, window_size: int = 2048):
        self._lock = threading.Lock()
        self.start_time = time.time()
        self.total_requests = 0
        self.successful_requests = 0
        self.error_requests_4xx = 0
        self.error_requests_5xx = 0
        self.timeout_requests = 0
        self.cache_hits = 0
        self.cache_misses = 0

        # Global bounded sliding window for exact recent p50/p95/p99
        self._recent_latencies: Deque[float] = deque(maxlen=window_size)

        # Cumulative Prometheus-style histogram buckets: bucket_le -> count
        self._bucket_counts: Dict[float, int] = {b: 0 for b in LATENCY_BUCKETS_MS}
        self._bucket_inf = 0
        self._latency_sum_ms = 0.0

        # Per (method, route_template) counters & bounded window (capped at 200 distinct routes)
        self._max_routes = 200
        self._route_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def record_request(self, method: str, route: str, status_code: int, duration_ms: float) -> None:
        safe_route = route or "unmatched"
        with self._lock:
            self.total_requests += 1
            if 200 <= status_code < 400:
                self.successful_requests += 1
            elif 400 <= status_code < 500:
                self.error_requests_4xx += 1
            else:
                self.error_requests_5xx += 1

            if status_code == 504:
                self.timeout_requests += 1

            self._recent_latencies.append(duration_ms)
            self._latency_sum_ms += duration_ms
            for b in LATENCY_BUCKETS_MS:
                if duration_ms <= b:
                    self._bucket_counts[b] += 1
            self._bucket_inf += 1

            key = (method.upper(), safe_route)
            entry = self._route_stats.get(key)
            if entry is None:
                if len(self._route_stats) >= self._max_routes:
                    key = (method.upper(), "other")
                    entry = self._route_stats.get(key)
                if entry is None:
                    entry = {
                        "count": 0,
                        "errors_5xx": 0,
                        "sum_ms": 0.0,
                        "samples": deque(maxlen=256),
                    }
                    self._route_stats[key] = entry
            entry["count"] += 1
            if status_code >= 500:
                entry["errors_5xx"] += 1
            entry["sum_ms"] += duration_ms
            entry["samples"].append(duration_ms)

    def record_cache_hit(self) -> None:
        with self._lock:
            self.cache_hits += 1

    def record_cache_miss(self) -> None:
        with self._lock:
            self.cache_misses += 1

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            sorted_lat = sorted(self._recent_latencies)
            p50 = _percentile(sorted_lat, 50)
            p95 = _percentile(sorted_lat, 95)
            p99 = _percentile(sorted_lat, 99)
            avg = round(self._latency_sum_ms / self.total_requests, 2) if self.total_requests else 0.0

            slowest_routes = []
            for (method, route), entry in self._route_stats.items():
                rs = sorted(entry["samples"])
                slowest_routes.append({
                    "method": method,
                    "route": route,
                    "count": entry["count"],
                    "errors_5xx": entry["errors_5xx"],
                    "avg_ms": round(entry["sum_ms"] / entry["count"], 2) if entry["count"] else 0.0,
                    "p95_ms": _percentile(rs, 95),
                })
            slowest_routes.sort(key=lambda r: r["p95_ms"], reverse=True)

            total_cache = self.cache_hits + self.cache_misses
            hit_ratio = round(self.cache_hits / total_cache, 4) if total_cache else 0.0

            return {
                "telemetry": {
                    "total_requests": self.total_requests,
                    "successful_requests": self.successful_requests,
                    "error_requests_4xx": self.error_requests_4xx,
                    "error_requests_5xx": self.error_requests_5xx,
                    "timeout_requests": self.timeout_requests,
                },
                "latency_ms": {
                    "avg": avg,
                    "p50": p50,
                    "p95": p95,
                    "p99": p99,
                    "sample_count": len(sorted_lat),
                    "buckets": {str(int(b)): self._bucket_counts[b] for b in LATENCY_BUCKETS_MS},
                },
                "cache": {
                    "hits": self.cache_hits,
                    "misses": self.cache_misses,
                    "hit_ratio": hit_ratio,
                },
                "top_routes_by_p95": slowest_routes[:15],
            }

    def render_prometheus(self, circuit_breakers: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
        """Exports metrics in Prometheus text exposition format 0.0.4."""
        lines: List[str] = []
        with self._lock:
            lines.extend([
                "# HELP edufeedia_http_requests_total Total HTTP requests handled.",
                "# TYPE edufeedia_http_requests_total counter",
                f'edufeedia_http_requests_total{{status_class="2xx_3xx"}} {self.successful_requests}',
                f'edufeedia_http_requests_total{{status_class="4xx"}} {self.error_requests_4xx}',
                f'edufeedia_http_requests_total{{status_class="5xx"}} {self.error_requests_5xx}',
                "# HELP edufeedia_http_timeouts_total Total requests that hit deadline timeout (504).",
                "# TYPE edufeedia_http_timeouts_total counter",
                f"edufeedia_http_timeouts_total {self.timeout_requests}",
                "# HELP edufeedia_http_request_duration_ms HTTP request duration histogram in ms.",
                "# TYPE edufeedia_http_request_duration_ms histogram",
            ])
            for b in LATENCY_BUCKETS_MS:
                lines.append(f'edufeedia_http_request_duration_ms_bucket{{le="{int(b)}"}} {self._bucket_counts[b]}')
            lines.append(f'edufeedia_http_request_duration_ms_bucket{{le="+Inf"}} {self._bucket_inf}')
            lines.append(f"edufeedia_http_request_duration_ms_sum {round(self._latency_sum_ms, 2)}")
            lines.append(f"edufeedia_http_request_duration_ms_count {self._bucket_inf}")

            lines.extend([
                "# HELP edufeedia_cache_operations_total Redis cache-aside lookup counts.",
                "# TYPE edufeedia_cache_operations_total counter",
                f'edufeedia_cache_operations_total{{result="hit"}} {self.cache_hits}',
                f'edufeedia_cache_operations_total{{result="miss"}} {self.cache_misses}',
                "# HELP edufeedia_route_requests_total HTTP requests per normalized route template.",
                "# TYPE edufeedia_route_requests_total counter",
            ])
            for (method, route), entry in self._route_stats.items():
                m_lbl = _escape_label(method)
                r_lbl = _escape_label(route)
                lines.append(
                    f'edufeedia_route_requests_total{{method="{m_lbl}",route="{r_lbl}"}} {entry["count"]}'
                )

        if circuit_breakers:
            lines.extend([
                "# HELP edufeedia_circuit_breaker_state Circuit breaker state (0=closed, 1=half_open, 2=open).",
                "# TYPE edufeedia_circuit_breaker_state gauge",
            ])
            state_map = {"closed": 0, "half_open": 1, "open": 2}
            for name, info in circuit_breakers.items():
                val = state_map.get(info.get("state", "closed"), 0)
                lines.append(f'edufeedia_circuit_breaker_state{{provider="{_escape_label(name)}"}} {val}')

        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        with self._lock:
            self.total_requests = 0
            self.successful_requests = 0
            self.error_requests_4xx = 0
            self.error_requests_5xx = 0
            self.timeout_requests = 0
            self.cache_hits = 0
            self.cache_misses = 0
            self._recent_latencies.clear()
            self._bucket_counts = {b: 0 for b in LATENCY_BUCKETS_MS}
            self._bucket_inf = 0
            self._latency_sum_ms = 0.0
            self._route_stats.clear()


metrics_registry = MetricsRegistry()
