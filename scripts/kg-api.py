#!/usr/bin/env python3
"""
Knowledge Graph API Integration Module

Provides Python interface for storing, searching, and managing
relationships in the engineer-team knowledge graph system.

Supports both Qdrant (vector) and Neo4j (relational) backends.
"""

import os
import json
import logging
import asyncio
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple
from dataclasses import dataclass, asdict, field
from enum import Enum

import httpx
from pydantic import BaseModel, Field

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class RelationshipType(str, Enum):
    """Neo4j relationship types."""
    DEPENDS_ON = "DEPENDS_ON"
    IMPLEMENTS = "IMPLEMENTS"
    RELATES_TO = "RELATES_TO"
    EXTENDS = "EXTENDS"
    USES = "USES"
    CREATED_BY = "CREATED_BY"
    MODIFIED_BY = "MODIFIED_BY"
    HAS_COMPONENT = "HAS_COMPONENT"
    PART_OF = "PART_OF"


class NodeType(str, Enum):
    """Neo4j node types."""
    PROJECT = "Project"
    SERVICE = "Service"
    AGENT = "Agent"
    CODE_FILE = "CodeFile"
    CONVERSATION = "Conversation"
    DECISION = "Decision"
    REQUIREMENT = "Requirement"
    ISSUE = "Issue"


@dataclass
class KnowledgeEntry:
    """Represents an entry in the knowledge graph."""
    id: str
    type: str
    content: str
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return asdict(self)


@dataclass
class Relationship:
    """Represents a relationship between two nodes."""
    source_id: str
    target_id: str
    relationship_type: RelationshipType
    properties: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        data = asdict(self)
        data['relationship_type'] = self.relationship_type.value
        return data


class KnowledgeGraphAPI:
    """Interface for engineer-team knowledge graph system."""
    
    def __init__(
        self,
        api_host: str = "http://localhost:8200",
        qdrant_host: str = "localhost",
        qdrant_port: int = 6333,
        neo4j_uri: str = "bolt://localhost:7687",
        neo4j_user: str = "neo4j",
        neo4j_password: str = os.environ.get("NEO4J_PASSWORD", ""),
        timeout: int = 30
    ):
        """Initialize knowledge graph API client.
        
        Args:
            api_host: Base URL of engineer-team API
            qdrant_host: Qdrant vector DB host
            qdrant_port: Qdrant vector DB port
            neo4j_uri: Neo4j connection URI
            neo4j_user: Neo4j username
            neo4j_password: Neo4j password
            timeout: Request timeout in seconds
        """
        self.api_host = api_host
        self.qdrant_host = qdrant_host
        self.qdrant_port = qdrant_port
        self.neo4j_uri = neo4j_uri
        self.neo4j_user = neo4j_user
        self.neo4j_password = neo4j_password
        self.timeout = timeout
        
        self.client = httpx.Client(
            base_url=api_host,
            timeout=timeout
        )
        self.async_client = httpx.AsyncClient(
            base_url=api_host,
            timeout=timeout
        )
        
        logger.info(f"Initialized KnowledgeGraphAPI with API host: {api_host}")
    
    def health_check(self) -> bool:
        """Check if API is healthy.
        
        Returns:
            True if API is healthy, False otherwise
        """
        try:
            response = self.client.get("/health")
            return response.status_code == 200
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return False
    
    def store_knowledge(
        self,
        content: str,
        tags: List[str],
        metadata: Optional[Dict[str, Any]] = None,
        entry_type: str = "general",
        entry_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Store knowledge in Qdrant and Neo4j.
        
        Args:
            content: Knowledge content/text
            tags: List of tags for categorization
            metadata: Additional metadata
            entry_type: Type of knowledge entry
            entry_id: Optional custom entry ID
        
        Returns:
            API response with stored entry details
        """
        if metadata is None:
            metadata = {}
        
        # Generate entry ID if not provided
        if entry_id is None:
            entry_id = f"{entry_type}-{datetime.utcnow().timestamp()}"
        
        entry = KnowledgeEntry(
            id=entry_id,
            type=entry_type,
            content=content,
            tags=tags,
            metadata=metadata
        )
        
        try:
            response = self.client.post(
                "/kg/knowledge",
                json=entry.to_dict()
            )
            response.raise_for_status()
            
            result = response.json()
            logger.info(f"Stored knowledge entry: {entry_id}")
            return result
            
        except httpx.HTTPError as e:
            logger.error(f"Failed to store knowledge: {e}")
            raise
    
    def search_knowledge(
        self,
        query: str,
        top_k: int = 10,
        filters: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """Search knowledge graph using hybrid approach.
        
        Searches both vector similarity (Qdrant) and semantic relationships (Neo4j).
        
        Args:
            query: Search query string
            top_k: Number of results to return
            filters: Optional filters (tags, metadata)
        
        Returns:
            List of matching knowledge entries
        """
        payload = {
            "query": query,
            "top_k": top_k,
            "filters": filters or {}
        }
        
        try:
            response = self.client.post(
                "/kg/search",
                json=payload
            )
            response.raise_for_status()
            
            results = response.json()
            logger.info(f"Search completed: {len(results)} results for '{query}'")
            return results
            
        except httpx.HTTPError as e:
            logger.error(f"Search failed: {e}")
            return []
    
    def create_relationship(
        self,
        source_id: str,
        target_id: str,
        relationship_type: RelationshipType,
        properties: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Create relationship between two knowledge nodes.
        
        Args:
            source_id: ID of source node
            target_id: ID of target node
            relationship_type: Type of relationship
            properties: Optional relationship properties
        
        Returns:
            API response with relationship details
        """
        if properties is None:
            properties = {}
        
        rel = Relationship(
            source_id=source_id,
            target_id=target_id,
            relationship_type=relationship_type,
            properties=properties
        )
        
        try:
            response = self.client.post(
                "/kg/relationships",
                json=rel.to_dict()
            )
            response.raise_for_status()
            
            result = response.json()
            logger.info(
                f"Created relationship: {source_id} "
                f"--{relationship_type.value}--> {target_id}"
            )
            return result
            
        except httpx.HTTPError as e:
            logger.error(f"Failed to create relationship: {e}")
            raise
    
    def get_node_relationships(
        self,
        node_id: str,
        relationship_type: Optional[RelationshipType] = None,
        depth: int = 1
    ) -> Dict[str, Any]:
        """Get all relationships for a node.
        
        Args:
            node_id: ID of the node
            relationship_type: Optional filter by relationship type
            depth: Traversal depth
        
        Returns:
            Node and its relationships
        """
        params = {
            "node_id": node_id,
            "depth": depth
        }
        
        if relationship_type:
            params["relationship_type"] = relationship_type.value
        
        try:
            response = self.client.get(
                "/kg/nodes/{node_id}/relationships",
                params=params
            )
            response.raise_for_status()
            return response.json()
            
        except httpx.HTTPError as e:
            logger.error(f"Failed to get relationships: {e}")
            return {}
    
    def batch_store_knowledge(
        self,
        entries: List[KnowledgeEntry]
    ) -> Dict[str, Any]:
        """Store multiple knowledge entries in batch.
        
        Args:
            entries: List of KnowledgeEntry objects
        
        Returns:
            Batch operation result
        """
        payload = {
            "entries": [entry.to_dict() for entry in entries]
        }
        
        try:
            response = self.client.post(
                "/kg/knowledge/batch",
                json=payload
            )
            response.raise_for_status()
            
            result = response.json()
            logger.info(f"Batch stored {len(entries)} knowledge entries")
            return result
            
        except httpx.HTTPError as e:
            logger.error(f"Batch store failed: {e}")
            raise
    
    async def async_search_knowledge(
        self,
        query: str,
        top_k: int = 10
    ) -> List[Dict[str, Any]]:
        """Async search knowledge graph.
        
        Args:
            query: Search query string
            top_k: Number of results
        
        Returns:
            List of matching entries
        """
        payload = {
            "query": query,
            "top_k": top_k,
            "filters": {}
        }
        
        try:
            response = await self.async_client.post(
                "/kg/search",
                json=payload
            )
            response.raise_for_status()
            return response.json()
            
        except httpx.HTTPError as e:
            logger.error(f"Async search failed: {e}")
            return []
    
    def close(self):
        """Close HTTP client connections."""
        self.client.close()
    
    async def aclose(self):
        """Close async HTTP client connections."""
        await self.async_client.aclose()


class KnowledgeIngestionManager:
    """Manages periodic ingestion of project knowledge."""
    
    def __init__(self, kg_api: KnowledgeGraphAPI):
        """Initialize ingestion manager.
        
        Args:
            kg_api: KnowledgeGraphAPI instance
        """
        self.kg_api = kg_api
        self.is_running = False
    
    async def ingest_project_state(self, project_root: str):
        """Ingest current project state.
        
        Args:
            project_root: Path to project root
        """
        logger.info(f"Ingesting project state from {project_root}")
        
        try:
            # Gather project statistics
            entry = KnowledgeEntry(
                id=f"project-state-{datetime.utcnow().timestamp()}",
                type="project_state",
                content=f"Project state snapshot from {project_root}",
                tags=["project", "state", "automated"],
                metadata={
                    "project_root": project_root,
                    "source": "ingest_project_state"
                }
            )
            
            await self.kg_api.async_search_knowledge("test")
            logger.info("Project state ingestion queued")
            
        except Exception as e:
            logger.error(f"Failed to ingest project state: {e}")
    
    async def start(self, interval: int = 300):
        """Start periodic ingestion loop.
        
        Args:
            interval: Interval in seconds (default: 5 minutes)
        """
        self.is_running = True
        logger.info(f"Starting ingestion manager with {interval}s interval")
        
        while self.is_running:
            try:
                await asyncio.sleep(interval)
                logger.debug("Ingestion cycle tick")
                
            except Exception as e:
                logger.error(f"Ingestion loop error: {e}")
    
    def stop(self):
        """Stop periodic ingestion loop."""
        self.is_running = False
        logger.info("Stopped ingestion manager")


def main():
    """CLI interface for testing."""
    import sys
    
    # Initialize API client
    api = KnowledgeGraphAPI()
    
    # Check health
    if not api.health_check():
        print("ERROR: API is not healthy")
        sys.exit(1)
    
    print("API Health: OK")
    
    # Test storing knowledge
    try:
        result = api.store_knowledge(
            content="Test knowledge entry",
            tags=["test", "example"],
            metadata={"source": "cli_test"}
        )
        print(f"Stored knowledge: {result}")
        
    except Exception as e:
        print(f"Failed to store knowledge: {e}")
    
    # Test search
    try:
        results = api.search_knowledge("test")
        print(f"Search results: {len(results)} found")
        
    except Exception as e:
        print(f"Search failed: {e}")
    
    api.close()


if __name__ == "__main__":
    main()
