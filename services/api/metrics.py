"""Prometheus metrics for Engineer Team API.

Provides Counter and Histogram metrics for monitoring API performance
and request patterns. Includes MetricsMiddleware for automatic endpoint instrumentation.
"""

import re
import time
from typing import Callable

from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# Request counter - tracks total requests by endpoint and status
http_requests_total = Counter(
    'http_requests_total',
    'Total HTTP requests',
    ['method', 'endpoint', 'status_code']
)

# Request latency histogram - tracks response time distribution per endpoint
http_request_duration_seconds = Histogram(
    'http_request_duration_seconds',
    'HTTP request latency in seconds',
    ['method', 'endpoint'],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
)

# Error counter - tracks errors by endpoint and status code
http_errors_total = Counter(
    'http_errors_total',
    'Total HTTP errors (4xx and 5xx responses)',
    ['method', 'endpoint', 'status_code']
)

# Agent query metrics
agent_queries_total = Counter(
    'agent_queries_total',
    'Total agent queries',
    ['agent_type', 'status']
)

agent_query_duration_seconds = Histogram(
    'agent_query_duration_seconds',
    'Agent query latency in seconds',
    ['agent_type'],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
)

# Knowledge graph search metrics
kg_search_total = Counter(
    'kg_search_total',
    'Total knowledge graph searches',
    ['search_type', 'status']
)

kg_search_duration_seconds = Histogram(
    'kg_search_duration_seconds',
    'Knowledge graph search latency in seconds',
    ['search_type'],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
)

# Task metrics
tasks_created_total = Counter(
    'tasks_created_total',
    'Total tasks created',
    ['priority', 'agent']
)

# ============================================================================
# Knowledge Graph Specific Metrics
# ============================================================================

# KG events counter - tracks all knowledge graph events by type and status
kg_events_total = Counter(
    'kg_events_total',
    'Total knowledge graph events',
    ['event_type', 'status']
)

# KG search latency histogram - tracks search operation latency
kg_search_latency_seconds = Histogram(
    'kg_search_latency_seconds',
    'Knowledge graph search latency in seconds',
    ['search_type'],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5)
)

# KG vector count gauge - tracks number of vectors per collection
kg_vector_count = Gauge(
    'kg_vector_count',
    'Number of vectors in knowledge graph collection',
    ['collection']
)

# KG index status gauge - tracks index health (1=healthy, 0=unhealthy)
kg_index_status = Gauge(
    'kg_index_status',
    'Knowledge graph index status (1=healthy, 0=unhealthy)',
    ['service']
)


class MetricsMiddleware(BaseHTTPMiddleware):
    """Middleware to collect Prometheus metrics for all API endpoints."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """Record metrics for each request.

        Args:
            request: HTTP request
            call_next: Next middleware in chain

        Returns:
            Response with metrics recorded
        """
        # Skip metrics endpoint to avoid recursion
        if request.url.path == "/metrics":
            return await call_next(request)

        method = request.method
        endpoint = self._normalize_path(request)

        start_time = time.perf_counter()
        status_code = 500  # Default for unhandled exceptions

        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception:
            raise
        finally:
            duration = time.perf_counter() - start_time

            # Record request count
            http_requests_total.labels(
                method=method,
                endpoint=endpoint,
                status_code=str(status_code)
            ).inc()

            # Record request duration
            http_request_duration_seconds.labels(
                method=method,
                endpoint=endpoint
            ).observe(duration)

            # Record errors (4xx and 5xx)
            if status_code >= 400:
                http_errors_total.labels(
                    method=method,
                    endpoint=endpoint,
                    status_code=str(status_code)
                ).inc()

    def _normalize_path(self, request: Request) -> str:
        """Normalize request path for consistent metric labels.

        Replaces dynamic path segments (UUIDs, IDs) with placeholders
        to prevent high cardinality in metrics.

        Args:
            request: HTTP request

        Returns:
            Normalized path string
        """
        path = request.url.path

        # Use matched route if available (preferred - handles path params)
        if hasattr(request, "scope") and "route" in request.scope:
            route = request.scope.get("route")
            if route and hasattr(route, "path"):
                return route.path

        # Fallback: normalize common dynamic segments
        # Replace UUIDs
        path = re.sub(
            r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
            '{id}',
            path,
            flags=re.IGNORECASE
        )
        # Replace numeric IDs
        path = re.sub(r'/\d+(?=/|$)', '/{id}', path)

        return path


def setup_metrics_middleware(app) -> None:
    """Add metrics middleware to FastAPI application.

    Args:
        app: FastAPI application instance
    """
    app.add_middleware(MetricsMiddleware)


def get_metrics() -> bytes:
    """Generate Prometheus metrics output.

    Returns:
        Prometheus metrics in text format
    """
    return generate_latest()


def get_content_type() -> str:
    """Get the content type for Prometheus metrics.

    Returns:
        Content type string for Prometheus exposition format
    """
    return CONTENT_TYPE_LATEST
