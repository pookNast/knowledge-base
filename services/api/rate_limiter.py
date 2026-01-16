"""
Rate limiting and brute force protection.

Implements:
- Per-IP and per-user rate limiting
- Exponential backoff after failed attempts
- Temporary account lockout on brute force
- Distributed rate limiting support via Redis
- SlowAPI decorator-based rate limiting for endpoints
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Tuple
import hashlib

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

logger = logging.getLogger(__name__)


class RateLimitError(Exception):
    """Raised when rate limit is exceeded."""
    pass


class BruteForceError(Exception):
    """Raised when brute force protection triggers."""
    pass


class InMemoryRateLimiter:
    """Simple in-memory rate limiter (for development/testing)."""

    def __init__(self):
        """Initialize rate limiter."""
        self.requests: Dict[str, list] = {}
        self.failed_attempts: Dict[str, Tuple[int, datetime]] = {}

    def is_rate_limited(self, key: str, max_requests: int, window_seconds: int) -> bool:
        """Check if request exceeds rate limit.

        Args:
            key: Rate limit key (IP, user_id, email, etc.)
            max_requests: Maximum requests allowed in window
            window_seconds: Time window in seconds

        Returns:
            True if rate limited, False otherwise
        """
        now = datetime.now(timezone.utc)

        if key not in self.requests:
            self.requests[key] = []

        # Remove old requests outside the window
        cutoff = now - timedelta(seconds=window_seconds)
        self.requests[key] = [
            req_time for req_time in self.requests[key]
            if req_time > cutoff
        ]

        # Check if limit exceeded
        if len(self.requests[key]) >= max_requests:
            return True

        # Record this request
        self.requests[key].append(now)
        return False

    def record_failed_attempt(self, key: str, max_attempts: int = 5) -> Tuple[bool, int]:
        """Record a failed authentication attempt.

        Args:
            key: Identifier (email, user_id, IP)
            max_attempts: Max failed attempts before lockout

        Returns:
            Tuple of (is_locked, remaining_attempts)

        Raises:
            BruteForceError: If too many failed attempts
        """
        now = datetime.now(timezone.utc)

        if key in self.failed_attempts:
            attempts, last_attempt = self.failed_attempts[key]
            # Reset if last attempt was > 15 minutes ago
            if now - last_attempt > timedelta(minutes=15):
                attempts = 0

            attempts += 1
            self.failed_attempts[key] = (attempts, now)

            if attempts >= max_attempts:
                logger.warning(f"Brute force detected for key: {key}")
                raise BruteForceError(
                    f"Account locked due to {max_attempts} failed attempts. "
                    "Try again later."
                )

            return False, max_attempts - attempts
        else:
            self.failed_attempts[key] = (1, now)
            return False, max_attempts - 1

    def clear_failed_attempts(self, key: str) -> None:
        """Clear failed attempts for a key (successful login).

        Args:
            key: Identifier to clear
        """
        if key in self.failed_attempts:
            del self.failed_attempts[key]

    def get_lockout_duration(self, key: str) -> Optional[int]:
        """Get remaining lockout duration in seconds.

        Args:
            key: Identifier to check

        Returns:
            Seconds remaining in lockout, or None if not locked
        """
        if key not in self.failed_attempts:
            return None

        attempts, last_attempt = self.failed_attempts[key]
        if attempts < 5:
            return None

        # Exponential backoff: 15 * 2^(attempts-5) minutes
        lockout_minutes = 15 * (2 ** (attempts - 5))
        lockout_duration = timedelta(minutes=min(lockout_minutes, 1440))  # Cap at 24 hours

        time_remaining = last_attempt + lockout_duration - datetime.now(timezone.utc)

        if time_remaining.total_seconds() > 0:
            return int(time_remaining.total_seconds())

        # Lockout expired, clear it
        del self.failed_attempts[key]
        return None


class RedisRateLimiter:
    """Rate limiter using Redis for distributed systems."""

    def __init__(self, redis_client):
        """Initialize Redis rate limiter.

        Args:
            redis_client: Redis client instance
        """
        self.redis = redis_client

    async def is_rate_limited(
        self,
        key: str,
        max_requests: int,
        window_seconds: int
    ) -> bool:
        """Check if request exceeds rate limit using Redis.

        Args:
            key: Rate limit key
            max_requests: Maximum requests in window
            window_seconds: Time window in seconds

        Returns:
            True if rate limited
        """
        try:
            rate_key = f"ratelimit:{key}"
            current = await self.redis.incr(rate_key)

            if current == 1:
                # First request, set expiry
                await self.redis.expire(rate_key, window_seconds)

            return current > max_requests
        except Exception as e:
            logger.error(f"Redis rate limit check failed: {e}")
            # Fail open - don't block on Redis errors
            return False

    async def record_failed_attempt(
        self,
        key: str,
        max_attempts: int = 5
    ) -> Tuple[bool, int]:
        """Record failed authentication attempt in Redis.

        Args:
            key: Identifier
            max_attempts: Max failed attempts

        Returns:
            Tuple of (is_locked, remaining_attempts)

        Raises:
            BruteForceError: If account is locked
        """
        try:
            attempt_key = f"failed_attempts:{key}"
            attempts = await self.redis.incr(attempt_key)

            if attempts == 1:
                # First failed attempt, set 15 minute expiry
                await self.redis.expire(attempt_key, 15 * 60)
            elif attempts >= max_attempts:
                logger.warning(f"Brute force detected for key: {key}")
                # Set longer lockout with exponential backoff
                lockout_minutes = 15 * (2 ** (attempts - max_attempts))
                lockout_seconds = min(int(lockout_minutes * 60), 86400)  # Cap at 24h
                await self.redis.expire(attempt_key, lockout_seconds)
                raise BruteForceError(
                    f"Account locked due to {max_attempts} failed attempts. "
                    "Try again later."
                )

            return False, max(0, max_attempts - attempts)
        except BruteForceError:
            raise
        except Exception as e:
            logger.error(f"Redis failed attempt tracking failed: {e}")
            # Fail open
            return False, max_attempts

    async def clear_failed_attempts(self, key: str) -> None:
        """Clear failed attempts (successful login).

        Args:
            key: Identifier to clear
        """
        try:
            attempt_key = f"failed_attempts:{key}"
            await self.redis.delete(attempt_key)
        except Exception as e:
            logger.error(f"Failed to clear attempts in Redis: {e}")

    async def get_lockout_duration(self, key: str) -> Optional[int]:
        """Get remaining lockout duration.

        Args:
            key: Identifier to check

        Returns:
            Seconds remaining, or None if not locked
        """
        try:
            attempt_key = f"failed_attempts:{key}"
            ttl = await self.redis.ttl(attempt_key)

            if ttl > 0:
                return ttl
            return None
        except Exception as e:
            logger.error(f"Failed to get lockout duration from Redis: {e}")
            return None


class RateLimiterFactory:
    """Factory for creating rate limiter instances."""

    _limiter: Optional[object] = None

    @staticmethod
    def create(redis_client=None):
        """Create appropriate rate limiter.

        Args:
            redis_client: Optional Redis client for distributed limiting

        Returns:
            RateLimiter instance
        """
        if redis_client:
            return RedisRateLimiter(redis_client)
        else:
            return InMemoryRateLimiter()

    @staticmethod
    def get_default(redis_client=None):
        """Get or create default rate limiter.

        Args:
            redis_client: Optional Redis client

        Returns:
            Default rate limiter instance
        """
        if RateLimiterFactory._limiter is None:
            RateLimiterFactory._limiter = RateLimiterFactory.create(redis_client)
        return RateLimiterFactory._limiter


# Preset rate limit configurations
RATE_LIMITS = {
    "login": {
        "max_requests": 5,
        "window_seconds": 300,  # 5 attempts per 5 minutes
    },
    "register": {
        "max_requests": 3,
        "window_seconds": 3600,  # 3 registrations per hour
    },
    "password_reset": {
        "max_requests": 3,
        "window_seconds": 3600,  # 3 reset requests per hour
    },
    "api_call": {
        "max_requests": 100,
        "window_seconds": 60,  # 100 API calls per minute
    },
    "kg_search": {
        "max_requests": 50,
        "window_seconds": 60,  # 50 searches per minute
    },
    "kg_knowledge": {
        "max_requests": 20,
        "window_seconds": 60,  # 20 posts per minute
    },
}


# SlowAPI Configuration
def get_client_ip(request: Request) -> str:
    """Extract client IP from request, considering proxies."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return get_remote_address(request)


# Initialize SlowAPI limiter (in-memory by default, Redis can be configured)
limiter = Limiter(key_func=get_client_ip, default_limits=["100/minute"])

# Rate limit strings for decorators
RATE_LIMIT_KG_SEARCH = "50/minute"
RATE_LIMIT_KG_KNOWLEDGE = "20/minute"


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Custom handler returning 429 with Retry-After header."""
    # Extract retry window from the limit object
    retry_after = 60  # Default to 1 minute

    # Get the limit string from the exception (e.g., "50/minute")
    limit_str = ""
    if hasattr(exc, 'limit') and exc.limit:
        limit_obj = exc.limit
        if hasattr(limit_obj, 'limit'):
            limit_str = str(limit_obj.limit)
        # Parse window from limit string
        if "minute" in limit_str.lower() or "/minute" in limit_str.lower():
            retry_after = 60
        elif "hour" in limit_str.lower() or "/hour" in limit_str.lower():
            retry_after = 3600
        elif "second" in limit_str.lower() or "/second" in limit_str.lower():
            retry_after = 1

    message = f"Rate limit exceeded: {limit_str}" if limit_str else "Rate limit exceeded"

    response = JSONResponse(
        status_code=429,
        content={
            "error": "rate_limit_exceeded",
            "message": message,
            "retry_after": retry_after
        }
    )
    response.headers["Retry-After"] = str(retry_after)
    return response


def setup_rate_limiter(app: FastAPI) -> None:
    """Configure SlowAPI rate limiter on FastAPI app."""
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)
    logger.info("SlowAPI rate limiter configured")
