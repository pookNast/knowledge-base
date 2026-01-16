"""
Security audit logging and monitoring.

Tracks and logs security-relevant events:
- Authentication attempts (success/failure)
- Authorization failures
- Password changes
- Permission modifications
- Suspicious activities
- Knowledge Graph mutations
- Admin operations

Provides append-only JSON file logging for compliance and forensics.
"""

import logging
import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from enum import Enum
from pathlib import Path

logger = logging.getLogger(__name__)

# Create dedicated audit logger
audit_logger = logging.getLogger("security.audit")

# Audit log file configuration
AUDIT_LOG_DIR = os.environ.get("AUDIT_LOG_DIR", "/var/log/engineer-team/audit")
AUDIT_LOG_FILE = os.path.join(AUDIT_LOG_DIR, "audit.jsonl")

# Thread-safe file write lock
_file_lock = threading.Lock()


class AuditEventType(str, Enum):
    """Types of security audit events."""

    # Authentication events
    LOGIN_SUCCESS = "LOGIN_SUCCESS"
    LOGIN_FAILURE = "LOGIN_FAILURE"
    LOGIN_BRUTE_FORCE = "LOGIN_BRUTE_FORCE"
    LOGOUT = "LOGOUT"

    # Account events
    REGISTER = "REGISTER"
    PASSWORD_CHANGE = "PASSWORD_CHANGE"
    PASSWORD_RESET = "PASSWORD_RESET"
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    ACCOUNT_UNLOCKED = "ACCOUNT_UNLOCKED"
    ACCOUNT_SUSPENDED = "ACCOUNT_SUSPENDED"

    # Token events
    TOKEN_REFRESH = "TOKEN_REFRESH"
    TOKEN_REVOKED = "TOKEN_REVOKED"
    TOKEN_EXPIRED = "TOKEN_EXPIRED"
    INVALID_TOKEN = "INVALID_TOKEN"

    # Authorization events
    PERMISSION_GRANTED = "PERMISSION_GRANTED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    ROLE_ASSIGNED = "ROLE_ASSIGNED"
    ROLE_REMOVED = "ROLE_REMOVED"

    # Security events
    SUSPICIOUS_ACTIVITY = "SUSPICIOUS_ACTIVITY"
    SECURITY_INCIDENT = "SECURITY_INCIDENT"
    CONFIG_CHANGE = "CONFIG_CHANGE"

    # API events
    API_ERROR = "API_ERROR"
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"

    # Knowledge Graph events
    KG_KNOWLEDGE_CREATED = "KG_KNOWLEDGE_CREATED"
    KG_KNOWLEDGE_UPDATED = "KG_KNOWLEDGE_UPDATED"
    KG_KNOWLEDGE_DELETED = "KG_KNOWLEDGE_DELETED"
    KG_SEARCH_PERFORMED = "KG_SEARCH_PERFORMED"
    KG_DUPLICATE_DETECTED = "KG_DUPLICATE_DETECTED"

    # Admin operations
    ADMIN_USER_CREATED = "ADMIN_USER_CREATED"
    ADMIN_USER_DELETED = "ADMIN_USER_DELETED"
    ADMIN_USER_MODIFIED = "ADMIN_USER_MODIFIED"
    ADMIN_ROLE_CHANGED = "ADMIN_ROLE_CHANGED"
    ADMIN_CONFIG_CHANGED = "ADMIN_CONFIG_CHANGED"
    ADMIN_BULK_OPERATION = "ADMIN_BULK_OPERATION"


class SecuritySeverity(str, Enum):
    """Severity levels for audit events."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class AuditLog:
    """Audit log entry."""

    def __init__(
        self,
        event_type: AuditEventType,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        resource: Optional[str] = None,
        action: Optional[str] = None,
        result: Optional[str] = None,
        severity: SecuritySeverity = SecuritySeverity.INFO,
        details: Optional[Dict[str, Any]] = None,
    ):
        """Initialize audit log entry.

        Args:
            event_type: Type of security event
            user_id: User ID involved in event
            ip_address: Client IP address
            resource: Resource being accessed
            action: Action being performed
            result: Result of action
            severity: Event severity level
            details: Additional event details
        """
        self.timestamp = datetime.now(timezone.utc).isoformat()
        self.event_type = event_type.value
        self.user_id = user_id
        self.ip_address = ip_address
        self.resource = resource
        self.action = action
        self.result = result
        self.severity = severity.value
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary.

        Returns:
            Dictionary representation
        """
        return {
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            "user_id": self.user_id,
            "ip_address": self.ip_address,
            "resource": self.resource,
            "action": self.action,
            "result": self.result,
            "severity": self.severity,
            "details": self.details,
        }

    def to_json(self) -> str:
        """Convert to JSON string.

        Returns:
            JSON representation
        """
        return json.dumps(self.to_dict())


def _ensure_audit_log_dir() -> bool:
    """Ensure audit log directory exists.

    Returns:
        True if directory exists or was created, False on failure
    """
    try:
        Path(AUDIT_LOG_DIR).mkdir(parents=True, exist_ok=True)
        return True
    except (OSError, PermissionError) as e:
        logger.warning(f"Failed to create audit log directory: {e}")
        return False


def _write_audit_to_file(log_data: Dict[str, Any]) -> bool:
    """Write audit log entry to append-only JSON file.

    Thread-safe append operation. Each entry is a single JSON line.

    Args:
        log_data: Dictionary to write as JSON

    Returns:
        True if write succeeded, False otherwise
    """
    if not _ensure_audit_log_dir():
        return False

    try:
        json_line = json.dumps(log_data, default=str) + "\n"
        with _file_lock:
            with open(AUDIT_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json_line)
                f.flush()
                os.fsync(f.fileno())  # Ensure durability
        return True
    except (OSError, IOError) as e:
        logger.error(f"Failed to write audit log to file: {e}")
        return False


class AuditLogger:
    """Security audit logger with append-only JSON file support."""

    @staticmethod
    def log_event(audit_log: AuditLog) -> None:
        """Log security event to both standard logger and append-only file.

        Args:
            audit_log: AuditLog instance to log
        """
        log_data = audit_log.to_dict()

        # Write to append-only JSON file
        _write_audit_to_file(log_data)

        # Format log message
        message = (
            f"[{audit_log.severity}] {audit_log.event_type} | "
            f"User: {audit_log.user_id} | "
            f"IP: {audit_log.ip_address} | "
            f"Resource: {audit_log.resource} | "
            f"Result: {audit_log.result}"
        )

        # Log based on severity
        if audit_log.severity == SecuritySeverity.CRITICAL.value:
            audit_logger.critical(message, extra={"audit": log_data})
        elif audit_log.severity == SecuritySeverity.WARNING.value:
            audit_logger.warning(message, extra={"audit": log_data})
        else:
            audit_logger.info(message, extra={"audit": log_data})

    @staticmethod
    def log_login_success(user_id: str, ip_address: Optional[str] = None) -> None:
        """Log successful login.

        Args:
            user_id: User ID
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.LOGIN_SUCCESS,
            user_id=user_id,
            ip_address=ip_address,
            action="LOGIN",
            result="SUCCESS",
            severity=SecuritySeverity.INFO,
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_login_failure(
        email: str,
        ip_address: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Log failed login attempt.

        Args:
            email: Email address
            ip_address: Client IP address
            reason: Failure reason
        """
        audit_log = AuditLog(
            event_type=AuditEventType.LOGIN_FAILURE,
            ip_address=ip_address,
            action="LOGIN",
            result="FAILURE",
            severity=SecuritySeverity.WARNING,
            details={"email": email, "reason": reason},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_brute_force_attempt(
        email: str,
        ip_address: Optional[str] = None,
        attempt_count: int = 0,
    ) -> None:
        """Log brute force attempt.

        Args:
            email: Email address
            ip_address: Client IP address
            attempt_count: Number of attempts
        """
        audit_log = AuditLog(
            event_type=AuditEventType.LOGIN_BRUTE_FORCE,
            ip_address=ip_address,
            action="BRUTE_FORCE_ATTEMPT",
            result="BLOCKED",
            severity=SecuritySeverity.CRITICAL,
            details={"email": email, "attempt_count": attempt_count},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_logout(user_id: str, ip_address: Optional[str] = None) -> None:
        """Log logout.

        Args:
            user_id: User ID
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.LOGOUT,
            user_id=user_id,
            ip_address=ip_address,
            action="LOGOUT",
            result="SUCCESS",
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_registration(
        email: str,
        username: str,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log user registration.

        Args:
            email: User email
            username: Username
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.REGISTER,
            ip_address=ip_address,
            action="REGISTER",
            result="SUCCESS",
            details={"email": email, "username": username},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_password_change(user_id: str, ip_address: Optional[str] = None) -> None:
        """Log password change.

        Args:
            user_id: User ID
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.PASSWORD_CHANGE,
            user_id=user_id,
            ip_address=ip_address,
            action="PASSWORD_CHANGE",
            result="SUCCESS",
            severity=SecuritySeverity.WARNING,
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_permission_denied(
        user_id: str,
        resource: str,
        action: str,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log permission denial.

        Args:
            user_id: User ID
            resource: Resource being accessed
            action: Action attempted
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.PERMISSION_DENIED,
            user_id=user_id,
            resource=resource,
            action=action,
            result="DENIED",
            severity=SecuritySeverity.WARNING,
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_suspicious_activity(
        description: str,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Log suspicious activity.

        Args:
            description: Description of suspicious activity
            user_id: User ID involved
            ip_address: Client IP address
            details: Additional details
        """
        audit_log = AuditLog(
            event_type=AuditEventType.SUSPICIOUS_ACTIVITY,
            user_id=user_id,
            ip_address=ip_address,
            action=description,
            result="DETECTED",
            severity=SecuritySeverity.CRITICAL,
            details=details,
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_rate_limit_exceeded(
        key: str,
        endpoint: str,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log rate limit exceeded.

        Args:
            key: Rate limit key (user_id, email, IP)
            endpoint: API endpoint
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.RATE_LIMIT_EXCEEDED,
            ip_address=ip_address,
            resource=endpoint,
            action="RATE_LIMIT",
            result="EXCEEDED",
            severity=SecuritySeverity.WARNING,
            details={"key": key},
        )
        AuditLogger.log_event(audit_log)

    # Knowledge Graph audit methods

    @staticmethod
    def log_kg_knowledge_created(
        entry_id: str,
        event_type: str,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        tags: Optional[list] = None,
    ) -> None:
        """Log knowledge graph entry creation.

        Args:
            entry_id: Created entry ID
            event_type: Type of knowledge entry
            user_id: User who created the entry
            ip_address: Client IP address
            tags: Entry tags
        """
        audit_log = AuditLog(
            event_type=AuditEventType.KG_KNOWLEDGE_CREATED,
            user_id=user_id,
            ip_address=ip_address,
            resource=f"kg/knowledge/{entry_id}",
            action="CREATE",
            result="SUCCESS",
            severity=SecuritySeverity.INFO,
            details={"entry_id": entry_id, "kg_event_type": event_type, "tags": tags or []},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_kg_duplicate_detected(
        existing_id: str,
        event_type: str,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log knowledge graph duplicate detection.

        Args:
            existing_id: ID of existing duplicate entry
            event_type: Type of knowledge entry
            user_id: User who attempted creation
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.KG_DUPLICATE_DETECTED,
            user_id=user_id,
            ip_address=ip_address,
            resource=f"kg/knowledge/{existing_id}",
            action="CREATE",
            result="DUPLICATE",
            severity=SecuritySeverity.INFO,
            details={"existing_id": existing_id, "kg_event_type": event_type},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_kg_search(
        query: str,
        results_count: int,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Log knowledge graph search.

        Args:
            query: Search query (truncated for logging)
            results_count: Number of results returned
            user_id: User performing search
            ip_address: Client IP address
            filters: Search filters applied
        """
        # Truncate query for log storage
        truncated_query = query[:100] + "..." if len(query) > 100 else query
        audit_log = AuditLog(
            event_type=AuditEventType.KG_SEARCH_PERFORMED,
            user_id=user_id,
            ip_address=ip_address,
            resource="kg/search",
            action="SEARCH",
            result="SUCCESS",
            severity=SecuritySeverity.INFO,
            details={
                "query_preview": truncated_query,
                "results_count": results_count,
                "filters": filters or {},
            },
        )
        AuditLogger.log_event(audit_log)

    # Admin operation audit methods

    @staticmethod
    def log_admin_user_created(
        admin_user_id: str,
        created_user_id: str,
        username: str,
        ip_address: Optional[str] = None,
        roles: Optional[list] = None,
    ) -> None:
        """Log admin user creation.

        Args:
            admin_user_id: Admin who created the user
            created_user_id: ID of created user
            username: Username of created user
            ip_address: Client IP address
            roles: Assigned roles
        """
        audit_log = AuditLog(
            event_type=AuditEventType.ADMIN_USER_CREATED,
            user_id=admin_user_id,
            ip_address=ip_address,
            resource=f"admin/users/{created_user_id}",
            action="CREATE_USER",
            result="SUCCESS",
            severity=SecuritySeverity.WARNING,
            details={"created_user_id": created_user_id, "username": username, "roles": roles or []},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_admin_user_deleted(
        admin_user_id: str,
        deleted_user_id: str,
        ip_address: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Log admin user deletion.

        Args:
            admin_user_id: Admin who deleted the user
            deleted_user_id: ID of deleted user
            ip_address: Client IP address
            reason: Deletion reason
        """
        audit_log = AuditLog(
            event_type=AuditEventType.ADMIN_USER_DELETED,
            user_id=admin_user_id,
            ip_address=ip_address,
            resource=f"admin/users/{deleted_user_id}",
            action="DELETE_USER",
            result="SUCCESS",
            severity=SecuritySeverity.CRITICAL,
            details={"deleted_user_id": deleted_user_id, "reason": reason},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_admin_role_changed(
        admin_user_id: str,
        target_user_id: str,
        old_roles: list,
        new_roles: list,
        ip_address: Optional[str] = None,
    ) -> None:
        """Log admin role change.

        Args:
            admin_user_id: Admin who changed roles
            target_user_id: User whose roles changed
            old_roles: Previous roles
            new_roles: New roles
            ip_address: Client IP address
        """
        audit_log = AuditLog(
            event_type=AuditEventType.ADMIN_ROLE_CHANGED,
            user_id=admin_user_id,
            ip_address=ip_address,
            resource=f"admin/users/{target_user_id}/roles",
            action="CHANGE_ROLES",
            result="SUCCESS",
            severity=SecuritySeverity.WARNING,
            details={"target_user_id": target_user_id, "old_roles": old_roles, "new_roles": new_roles},
        )
        AuditLogger.log_event(audit_log)

    @staticmethod
    def log_admin_bulk_operation(
        admin_user_id: str,
        operation: str,
        affected_count: int,
        ip_address: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Log admin bulk operation.

        Args:
            admin_user_id: Admin performing operation
            operation: Type of bulk operation
            affected_count: Number of records affected
            ip_address: Client IP address
            details: Additional operation details
        """
        audit_log = AuditLog(
            event_type=AuditEventType.ADMIN_BULK_OPERATION,
            user_id=admin_user_id,
            ip_address=ip_address,
            resource="admin/bulk",
            action=operation,
            result="SUCCESS",
            severity=SecuritySeverity.CRITICAL,
            details={"operation": operation, "affected_count": affected_count, **(details or {})},
        )
        AuditLogger.log_event(audit_log)
