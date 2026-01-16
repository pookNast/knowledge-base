"""
Knowledge Graph Routes.

Provides:
- Health check endpoints for Qdrant and Neo4j services
- POST /kg/knowledge - Store knowledge with embeddings
- POST /kg/search - Semantic search using vector embeddings
"""

import hashlib
import logging
import time
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, status, Request
from pydantic import BaseModel, Field
import httpx

from rate_limiter import limiter, RATE_LIMIT_KG_SEARCH, RATE_LIMIT_KG_KNOWLEDGE
from qdrant_client import QdrantClient
from qdrant_client.http import models as qdrant_models
from neo4j import AsyncGraphDatabase
from neo4j.exceptions import ServiceUnavailable
from sentence_transformers import SentenceTransformer

from config import settings
from metrics import kg_events_total, kg_search_latency_seconds, kg_vector_count, kg_index_status
from audit_logger import AuditLogger

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/kg", tags=["Knowledge Graph"])

# Constants
COLLECTION_NAME = "knowledge_graph"
EMBEDDING_DIM = 384  # all-MiniLM-L6-v2 dimension
DEDUP_HASH_FIELD = "content_hash"  # Field name for deduplication hash

# Lazy-loaded clients
_embedding_model: Optional[SentenceTransformer] = None
_qdrant_client: Optional[QdrantClient] = None


def get_embedding_model() -> SentenceTransformer:
    """Get or initialize the embedding model."""
    global _embedding_model
    if _embedding_model is None:
        logger.info("Loading embedding model: all-MiniLM-L6-v2")
        _embedding_model = SentenceTransformer("all-MiniLM-L6-v2")
    return _embedding_model


def get_qdrant_client() -> QdrantClient:
    """Get or initialize the Qdrant client."""
    global _qdrant_client
    if _qdrant_client is None:
        tls_enabled = settings.QDRANT_TLS_ENABLED
        logger.info(f"Connecting to Qdrant at {settings.QDRANT_HOST}:{settings.QDRANT_PORT} (TLS: {tls_enabled})")

        if tls_enabled:
            # Use HTTPS URL for TLS connections
            _qdrant_client = QdrantClient(
                url=settings.QDRANT_URL,
                https=True,
                # For self-signed certs in internal network, skip verification
                # In production with proper certs, set verify=True
            )
        else:
            _qdrant_client = QdrantClient(
                host=settings.QDRANT_HOST,
                port=settings.QDRANT_PORT,
            )
        _ensure_collection_exists(_qdrant_client)
    return _qdrant_client


def _ensure_collection_exists(client: QdrantClient) -> None:
    """Ensure the knowledge graph collection exists in Qdrant."""
    collections = client.get_collections().collections
    collection_names = [c.name for c in collections]

    if COLLECTION_NAME not in collection_names:
        logger.info(f"Creating collection: {COLLECTION_NAME}")
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=qdrant_models.VectorParams(
                size=EMBEDDING_DIM,
                distance=qdrant_models.Distance.COSINE,
            ),
        )


def _generate_content_hash(description: str, event_type: str, timestamp: datetime) -> str:
    """Generate a content hash for deduplication.

    The hash is based on description, event_type, and timestamp truncated to the hour
    (within the dedup window). This allows detecting duplicates submitted within
    the same time window.

    Args:
        description: Event description/content
        event_type: Type of the event
        timestamp: Event timestamp

    Returns:
        SHA256 hash hex string
    """
    # Truncate timestamp to the start of the dedup window (hour boundary)
    window_hours = settings.DEDUP_WINDOW_HOURS
    truncated_ts = timestamp.replace(minute=0, second=0, microsecond=0)
    # Further truncate to window boundary
    hour_of_day = truncated_ts.hour
    window_start_hour = (hour_of_day // window_hours) * window_hours
    truncated_ts = truncated_ts.replace(hour=window_start_hour)

    # Create hash from normalized content
    hash_input = f"{description.strip().lower()}|{event_type.strip().lower()}|{truncated_ts.isoformat()}"
    return hashlib.sha256(hash_input.encode("utf-8")).hexdigest()


def _check_duplicate(client: QdrantClient, content_hash: str) -> Optional[str]:
    """Check if a duplicate event exists based on content hash.

    Args:
        client: Qdrant client
        content_hash: Hash to search for

    Returns:
        Existing event ID if duplicate found, None otherwise
    """
    try:
        # Search for existing entries with this hash
        results, _ = client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=qdrant_models.Filter(
                must=[
                    qdrant_models.FieldCondition(
                        key=DEDUP_HASH_FIELD,
                        match=qdrant_models.MatchValue(value=content_hash),
                    )
                ]
            ),
            limit=1,
        )
        if results:
            return str(results[0].id)
        return None
    except Exception as e:
        logger.warning(f"Duplicate check failed (proceeding with insert): {e}")
        return None


class KnowledgeRequest(BaseModel):
    """Request model for storing knowledge."""
    content: str = Field(..., min_length=1, description="Knowledge content text")
    tags: List[str] = Field(default_factory=list, description="Tags for categorization")
    event_type: str = Field(default="general", description="Type of knowledge entry")
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Additional metadata")
    id: Optional[str] = Field(default=None, description="Optional custom entry ID")


class KnowledgeResponse(BaseModel):
    """Response model for knowledge operations."""
    id: str
    content: str
    tags: List[str]
    event_type: str
    metadata: Dict[str, Any]
    timestamp: str
    status: str = "success"


@router.post("/knowledge", response_model=KnowledgeResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(RATE_LIMIT_KG_KNOWLEDGE)
async def create_knowledge(request: Request, knowledge: KnowledgeRequest) -> KnowledgeResponse:
    """Store knowledge entry with embedding in Qdrant.

    Generates an embedding for the content and upserts to Qdrant vector database.
    Performs deduplication check based on content hash within configured time window.

    Args:
        request: Knowledge entry to store

    Returns:
        Created knowledge entry with ID and timestamp.
        If duplicate detected, returns existing entry with status="duplicate".
    """
    try:
        client = get_qdrant_client()
        now = datetime.now(timezone.utc)

        # Generate content hash for deduplication
        content_hash = _generate_content_hash(knowledge.content, knowledge.event_type, now)

        # Check for existing duplicate
        existing_id = _check_duplicate(client, content_hash)
        if existing_id:
            logger.info(f"Duplicate detected, returning existing entry: {existing_id}")
            kg_events_total.labels(event_type=knowledge.event_type, status="duplicate").inc()

            # Audit log duplicate detection
            AuditLogger.log_kg_duplicate_detected(
                existing_id=existing_id,
                event_type=knowledge.event_type,
            )

            # Fetch existing entry details
            existing_points = client.retrieve(
                collection_name=COLLECTION_NAME,
                ids=[existing_id],
                with_payload=True,
            )
            if existing_points:
                payload = existing_points[0].payload or {}
                return KnowledgeResponse(
                    id=existing_id,
                    content=payload.get("content", knowledge.content),
                    tags=payload.get("tags", knowledge.tags),
                    event_type=payload.get("event_type", knowledge.event_type),
                    metadata=payload.get("metadata", {}),
                    timestamp=payload.get("timestamp", now.isoformat()),
                    status="duplicate",
                )

        # Generate entry ID if not provided
        entry_id = knowledge.id or f"{knowledge.event_type}-{uuid.uuid4().hex[:12]}"

        # Generate embedding for content
        model = get_embedding_model()
        embedding = model.encode(knowledge.content).tolist()

        # Prepare metadata payload with content hash
        timestamp = now.isoformat()
        payload = {
            "content": knowledge.content,
            "tags": knowledge.tags,
            "event_type": knowledge.event_type,
            "metadata": knowledge.metadata or {},
            "timestamp": timestamp,
            DEDUP_HASH_FIELD: content_hash,
        }

        # Upsert to Qdrant
        client.upsert(
            collection_name=COLLECTION_NAME,
            points=[
                qdrant_models.PointStruct(
                    id=entry_id,
                    vector=embedding,
                    payload=payload,
                )
            ],
        )

        logger.info(f"Stored knowledge entry: {entry_id}")

        # Record metrics
        kg_events_total.labels(event_type=knowledge.event_type, status="success").inc()

        # Audit log knowledge creation
        AuditLogger.log_kg_knowledge_created(
            entry_id=entry_id,
            event_type=knowledge.event_type,
            tags=knowledge.tags,
        )

        return KnowledgeResponse(
            id=entry_id,
            content=knowledge.content,
            tags=knowledge.tags,
            event_type=knowledge.event_type,
            metadata=knowledge.metadata or {},
            timestamp=timestamp,
            status="success",
        )

    except Exception as e:
        logger.error(f"Failed to store knowledge: {e}")
        kg_events_total.labels(event_type=knowledge.event_type, status="error").inc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to store knowledge entry: {str(e)}",
        )


class SearchRequest(BaseModel):
    """Request model for semantic search."""
    query: str = Field(..., min_length=1, max_length=2000, description="Search query text")
    limit: int = Field(default=10, ge=1, le=100, description="Maximum results to return")
    score_threshold: Optional[float] = Field(default=0.5, ge=0.0, le=1.0, description="Minimum similarity score")
    filters: Optional[Dict[str, Any]] = Field(default=None, description="Optional metadata filters")


class SearchResult(BaseModel):
    """Individual search result."""
    id: str
    score: float
    payload: Dict[str, Any]


class SearchResponse(BaseModel):
    """Response model for semantic search."""
    query: str
    results: List[SearchResult]
    total: int


@router.post("/search", response_model=SearchResponse)
@limiter.limit(RATE_LIMIT_KG_SEARCH)
async def search_knowledge_graph(request: Request, search: SearchRequest) -> SearchResponse:
    """Search knowledge graph using semantic similarity.

    Generates embedding for query, searches Qdrant vector store,
    and returns ranked results.

    Args:
        request: Search request with query and options

    Returns:
        SearchResponse with ranked results
    """
    start_time = time.time()
    search_type = "semantic"

    try:
        # Generate embedding for query
        model = get_embedding_model()
        query_vector = model.encode(search.query).tolist()

        # Build search filters if provided
        search_filter = None
        if search.filters:
            search_type = "filtered"
            conditions = []
            for key, value in search.filters.items():
                if isinstance(value, list):
                    conditions.append(
                        qdrant_models.FieldCondition(
                            key=key,
                            match=qdrant_models.MatchAny(any=value)
                        )
                    )
                else:
                    conditions.append(
                        qdrant_models.FieldCondition(
                            key=key,
                            match=qdrant_models.MatchValue(value=value)
                        )
                    )
            if conditions:
                search_filter = qdrant_models.Filter(must=conditions)

        # Search Qdrant
        client = get_qdrant_client()
        search_results = client.search(
            collection_name=COLLECTION_NAME,
            query_vector=query_vector,
            limit=search.limit,
            score_threshold=search.score_threshold,
            query_filter=search_filter,
        )

        # Transform results
        results = [
            SearchResult(
                id=str(hit.id),
                score=hit.score,
                payload=hit.payload or {}
            )
            for hit in search_results
        ]

        # Record latency metric
        duration = time.time() - start_time
        kg_search_latency_seconds.labels(search_type=search_type).observe(duration)

        logger.info(f"Search completed: query='{search.query[:50]}...', results={len(results)}")

        # Audit log search
        AuditLogger.log_kg_search(
            query=search.query,
            results_count=len(results),
            filters=search.filters,
        )

        return SearchResponse(
            query=search.query,
            results=results,
            total=len(results)
        )

    except Exception as e:
        # Record failed search latency
        duration = time.time() - start_time
        kg_search_latency_seconds.labels(search_type=search_type).observe(duration)
        logger.error(f"Search failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Search failed: {str(e)}"
        )


async def check_qdrant_health() -> Dict[str, Any]:
    """Check Qdrant vector database health."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{settings.QDRANT_URL}/healthz")
            if response.status_code == 200:
                return {"status": "healthy", "message": "Qdrant is responding"}
            return {"status": "unhealthy", "message": f"Qdrant returned status {response.status_code}"}
    except httpx.TimeoutException:
        return {"status": "unhealthy", "message": "Qdrant connection timed out"}
    except httpx.ConnectError:
        return {"status": "unhealthy", "message": "Cannot connect to Qdrant"}
    except Exception as e:
        logger.error(f"Qdrant health check error: {e}")
        return {"status": "unhealthy", "message": str(e)}


async def check_neo4j_health() -> Dict[str, Any]:
    """Check Neo4j graph database health."""
    driver = None
    try:
        driver = AsyncGraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
            encrypted=settings.NEO4J_TLS_ENABLED
        )
        async with driver.session() as session:
            result = await session.run("RETURN 1 AS health")
            await result.single()
        return {"status": "healthy", "message": "Neo4j is responding"}
    except ServiceUnavailable:
        return {"status": "unhealthy", "message": "Neo4j service unavailable"}
    except Exception as e:
        logger.error(f"Neo4j health check error: {e}")
        return {"status": "unhealthy", "message": str(e)}
    finally:
        if driver:
            await driver.close()


@router.get("/health")
async def kg_health_check() -> Dict[str, Any]:
    """
    Check health of Knowledge Graph services.

    Returns health status for both Qdrant and Neo4j.
    Updates kg_index_status gauge metrics.
    """
    qdrant_health = await check_qdrant_health()
    neo4j_health = await check_neo4j_health()

    # Update index status gauges (1=healthy, 0=unhealthy)
    kg_index_status.labels(service="qdrant").set(1 if qdrant_health["status"] == "healthy" else 0)
    kg_index_status.labels(service="neo4j").set(1 if neo4j_health["status"] == "healthy" else 0)

    # Update vector count if Qdrant is healthy
    if qdrant_health["status"] == "healthy":
        try:
            client = get_qdrant_client()
            collection_info = client.get_collection(COLLECTION_NAME)
            kg_vector_count.labels(collection=COLLECTION_NAME).set(collection_info.points_count)
        except Exception as e:
            logger.warning(f"Failed to update vector count metric: {e}")

    overall_status = "healthy"
    if qdrant_health["status"] == "unhealthy" or neo4j_health["status"] == "unhealthy":
        overall_status = "degraded"
    if qdrant_health["status"] == "unhealthy" and neo4j_health["status"] == "unhealthy":
        overall_status = "unhealthy"

    return {
        "status": overall_status,
        "services": {
            "qdrant": qdrant_health,
            "neo4j": neo4j_health
        }
    }
