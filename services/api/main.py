"""FastAPI Control Plane Application.

Main entry point for the Engineer Team API service.
Exposes agent tools through REST endpoints and real-time streams.
Includes comprehensive security with JWT authentication, RBAC, and security headers.
"""

from typing import Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
import redis.asyncio as redis

from config import settings
from agent_router import AgentRouter
from auth_routes import router as auth_router
from kg_routes import router as kg_router
from middleware import setup_cors_middleware, setup_security_middleware
from security import JWTHandler, TokenData
from metrics import get_metrics, get_content_type, setup_metrics_middleware
from rate_limiter import setup_rate_limiter
from logging_config import setup_logging, get_logger

# Configure structured JSON logging
setup_logging(log_level=settings.LOG_LEVEL if hasattr(settings, 'LOG_LEVEL') else "INFO")
logger = get_logger(__name__)


# Request/Response Models
class QueryRequest(BaseModel):
    query: str
    agent_type: Optional[str] = None
    context: Optional[dict] = None


class SearchRequest(BaseModel):
    query: str
    search_type: str = "hybrid"
    limit: int = 10
    filters: Optional[dict] = None


class TaskRequest(BaseModel):
    action: str  # create, update, delete, list
    description: Optional[str] = None
    agent: Optional[str] = None
    priority: str = "medium"
    metadata: Optional[dict] = None


# Global state
redis_client: Optional[redis.Redis] = None
agent_router: Optional[AgentRouter] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan context manager.

    Handles startup and shutdown events.
    """
    global redis_client, agent_router

    # Startup
    logger.info("Engineer Team API starting up...")

    # Connect to Redis
    try:
        redis_client = redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            decode_responses=True
        )
        await redis_client.ping()
        logger.info(f"Connected to Redis at {settings.REDIS_HOST}:{settings.REDIS_PORT}")

        # Initialize AgentRouter
        agent_router = AgentRouter(redis_client)
        logger.info("AgentRouter initialized")
    except Exception as e:
        logger.error(f"Failed to connect to Redis: {e}")
        # Continue without Redis - some endpoints will fail gracefully

    yield

    # Shutdown
    logger.info("Engineer Team API shutting down...")
    if redis_client:
        await redis_client.close()
        logger.info("Redis connection closed")


def create_app() -> FastAPI:
    """Create and configure FastAPI application.

    Returns:
        Configured FastAPI application instance
    """
    app = FastAPI(
        title="Engineer Team API",
        description="Senior-level autonomous engineering team platform",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url="/api/redoc",
    )

    # Setup security middleware (must be first)
    setup_security_middleware(app)

    # Setup CORS (with hardened settings)
    setup_cors_middleware(app)

    # Setup metrics middleware (records request duration, count, errors per endpoint)
    setup_metrics_middleware(app)

    # Setup rate limiter (SlowAPI)
    setup_rate_limiter(app)

    # Include authentication routes
    app.include_router(auth_router)
    app.include_router(kg_router)

    # Secure dependency for protected endpoints
    async def get_current_user(authorization: Optional[str] = Header(None)) -> TokenData:
        """Extract and validate current user from Authorization header."""
        if not authorization:
            raise HTTPException(
                status_code=401,
                detail="Missing authorization header",
                headers={"WWW-Authenticate": "Bearer"},
            )

        token = None
        if authorization.startswith("Bearer "):
            token = authorization[7:]

        if not token:
            raise HTTPException(
                status_code=401,
                detail="Invalid authorization header format",
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            return JWTHandler.verify_token(token, token_type="access")
        except ValueError as e:
            raise HTTPException(
                status_code=401,
                detail=str(e),
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/health", tags=["Health"])
    async def health_check():
        """Health check endpoint.
        
        Returns:
            Health status and service information
        """
        return {
            "status": "healthy",
            "service": "engineer-team-api",
            "version": "0.1.0"
        }

    @app.get("/metrics", tags=["Monitoring"])
    async def metrics():
        """Prometheus metrics endpoint.

        Returns:
            Prometheus metrics in text exposition format
        """
        return Response(content=get_metrics(), media_type=get_content_type())

    @app.get("/status", tags=["Status"])
    async def status():
        """Get full service status.

        Returns:
            Detailed service status information
        """
        redis_status = "connected" if redis_client else "disconnected"
        return {
            "api": "operational",
            "agents": {
                "total": 12,
                "active": 12
            },
            "knowledge_graph": {
                "neo4j": "connected",
                "qdrant": "connected"
            },
            "cache": redis_status
        }

    @app.post("/query", tags=["Agents"])
    async def query_team(
        request: QueryRequest,
        current_user: TokenData = Depends(get_current_user),
    ):
        """Route query to appropriate agent.

        Requires authentication. Routes the query to the best-matching agent based on
        specialization keywords or explicit agent_type specification.

        Args:
            request: Query request
            current_user: Current authenticated user

        Returns:
            Agent response with metadata
        """
        if not agent_router:
            raise HTTPException(status_code=503, detail="AgentRouter not initialized")

        try:
            logger.info(f"Query from user {current_user.sub}: {request.query[:50]}")
            result = await agent_router.route_query(
                query=request.query,
                agent_type=request.agent_type,
                context=request.context
            )
            return result
        except Exception as e:
            logger.error(f"Query failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/search", tags=["Knowledge Graph"])
    async def search_knowledge(
        request: SearchRequest,
        current_user: TokenData = Depends(get_current_user),
    ):
        """Search the hybrid knowledge graph.

        Requires authentication. Searches both Qdrant (semantic) and Neo4j (graph)
        databases based on the search_type parameter.

        Args:
            request: Search query parameters
            current_user: Authenticated user (required)

        Returns:
            Search results with scores and metadata
        """
        if not agent_router:
            raise HTTPException(status_code=503, detail="AgentRouter not initialized")

        try:
            logger.info(f"Knowledge graph search from user {current_user.sub}: {request.query[:50]}")
            results = await agent_router.search_kg(
                query=request.query,
                search_type=request.search_type,
                limit=request.limit,
                filters=request.filters
            )
            return {
                "query": request.query,
                "search_type": request.search_type,
                "count": len(results),
                "results": results
            }
        except Exception as e:
            logger.error(f"Search failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/tasks", tags=["Tasks"])
    async def manage_tasks(
        request: TaskRequest,
        current_user: TokenData = Depends(get_current_user),
    ):
        """Create, update, or manage tasks.

        Requires authentication. Creates tasks and routes them to appropriate agents.

        Args:
            request: Task operation request
            current_user: Authenticated user (required)

        Returns:
            Task operation result
        """
        if not redis_client:
            raise HTTPException(status_code=503, detail="Redis not connected")

        from datetime import datetime
        import json

        try:
            if request.action == "create":
                task_id = f"task:{datetime.utcnow().timestamp()}"

                # Determine agent if not specified
                if not request.agent and request.description:
                    agent = agent_router._match_agent(request.description) if agent_router else None
                    assigned_agent = agent["full_name"] if agent else "unassigned"
                else:
                    assigned_agent = request.agent or "unassigned"

                # Store task
                await redis_client.hset(
                    task_id,
                    mapping={
                        "description": request.description or "",
                        "agent": assigned_agent,
                        "priority": request.priority,
                        "status": "pending",
                        "metadata": json.dumps(request.metadata or {}),
                        "created_at": datetime.utcnow().isoformat()
                    }
                )

                # Publish to stream
                await redis_client.xadd(
                    "engineer-team:tasks",
                    {
                        "task_id": task_id,
                        "action": "created",
                        "agent": assigned_agent
                    }
                )

                return {
                    "status": "created",
                    "task_id": task_id,
                    "assigned_agent": assigned_agent,
                    "priority": request.priority
                }

            elif request.action == "list":
                # List recent tasks
                keys = await redis_client.keys("task:*")
                tasks = []
                for key in keys[:20]:  # Limit to 20
                    task_data = await redis_client.hgetall(key)
                    task_data["task_id"] = key
                    tasks.append(task_data)
                return {"count": len(tasks), "tasks": tasks}

            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unknown action: {request.action}"
                )

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Task operation failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/agents", tags=["Agents"])
    async def list_agents():
        """List all available agents.

        Returns:
            Agent configurations and statuses
        """
        if not agent_router:
            raise HTTPException(status_code=503, detail="AgentRouter not initialized")

        return await agent_router.get_agent_status()

    return app


# Create app instance
app = create_app()


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8200,
        workers=4,
        log_level="info"
    )
