"""
Configuration for FastAPI Control Plane
"""

from datetime import timedelta
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings"""

    # API Settings
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8200
    API_WORKERS: int = 4

    # Redis Settings
    REDIS_HOST: str = "redis"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_URL: str = "redis://redis:6379/0"

    # Qdrant Settings
    QDRANT_HOST: str = "qdrant"
    QDRANT_PORT: int = 6333
    QDRANT_TLS_ENABLED: bool = False

    @property
    def QDRANT_URL(self) -> str:
        """Build Qdrant URL based on TLS setting."""
        scheme = "https" if self.QDRANT_TLS_ENABLED else "http"
        return f"{scheme}://{self.QDRANT_HOST}:{self.QDRANT_PORT}"

    # Neo4j Settings
    NEO4J_HOST: str = "neo4j"
    NEO4J_PORT: int = 7687
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "engineer-team-password"
    NEO4J_TLS_ENABLED: bool = True

    @property
    def NEO4J_URI(self) -> str:
        """Build Neo4j URI based on TLS setting."""
        scheme = "bolt+s" if self.NEO4J_TLS_ENABLED else "bolt"
        return f"{scheme}://{self.NEO4J_HOST}:{self.NEO4J_PORT}"

    # Prometheus Settings
    PROMETHEUS_URL: str = "http://prometheus:9090"

    # Logging
    LOG_LEVEL: str = "INFO"

    # Database Settings
    DATABASE_TYPE: str = "postgresql"  # postgresql, sqlite, mysql
    DATABASE_HOST: str = "localhost"
    DATABASE_PORT: int = 5432
    DATABASE_NAME: str = "engineer_team"
    DATABASE_USER: str = "postgres"
    DATABASE_PASSWORD: str = "postgres"
    DATABASE_PATH: str = "./engineer_team.db"  # For SQLite
    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # Security Settings
    SECRET_KEY: str = "change-me-in-production-use-strong-secret"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # JWT Settings
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRATION_HOURS: int = 24
    JWT_REFRESH_EXPIRATION_DAYS: int = 30

    # CORS Settings
    CORS_ALLOWED_ORIGINS: list = ["http://localhost:3000", "http://localhost:8000"]
    CORS_ALLOW_CREDENTIALS: bool = True

    # Rate Limiting
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_REQUESTS: int = 100
    RATE_LIMIT_WINDOW_SECONDS: int = 60

    # Knowledge Graph Deduplication
    DEDUP_WINDOW_HOURS: int = 1  # Time window for deduplication (events within this window are checked)

    # Security Headers
    ENABLE_HSTS: bool = True
    HSTS_MAX_AGE: int = 31536000  # 1 year

    # Password Requirements
    MIN_PASSWORD_LENGTH: int = 12
    REQUIRE_UPPERCASE: bool = True
    REQUIRE_NUMBERS: bool = True
    REQUIRE_SPECIAL_CHARS: bool = True

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
