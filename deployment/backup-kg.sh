#!/bin/bash

# Knowledge Graph Backup Script
# Backs up: Qdrant snapshots, Neo4j dumps, .kg-events/ archive
# Cron-compatible with 30-day retention

set -euo pipefail

# ============================================================================
# CONFIGURATION
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
BACKUP_BASE="/backups/kg"
BACKUP_DATE=$(date +%Y%m%d)
BACKUP_DIR="${BACKUP_BASE}/${BACKUP_DATE}"
RETENTION_DAYS=30

# Service endpoints
QDRANT_HOST="${QDRANT_HOST:-localhost}"
QDRANT_PORT="${QDRANT_PORT:-6333}"
NEO4J_CONTAINER="${NEO4J_CONTAINER:-neo4j}"
KG_EVENTS_DIR="${PROJECT_ROOT}/.kg-events"

# Colors (disabled for cron)
if [ -t 1 ]; then
    RED='\033[0;31m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    NC='\033[0m'
else
    RED='' GREEN='' YELLOW='' NC=''
fi

# ============================================================================
# LOGGING
# ============================================================================

log_info()    { echo -e "[$(date +%H:%M:%S)] ${GREEN}INFO${NC}  $*"; }
log_warn()    { echo -e "[$(date +%H:%M:%S)] ${YELLOW}WARN${NC}  $*"; }
log_error()   { echo -e "[$(date +%H:%M:%S)] ${RED}ERROR${NC} $*" >&2; }

# ============================================================================
# CLEANUP ON ERROR
# ============================================================================

cleanup() {
    local exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log_error "Backup failed with exit code $exit_code"
        # Remove partial backup on failure
        [ -d "$BACKUP_DIR" ] && rm -rf "$BACKUP_DIR"
    fi
    exit $exit_code
}
trap cleanup EXIT

# ============================================================================
# BACKUP FUNCTIONS
# ============================================================================

backup_qdrant() {
    log_info "Creating Qdrant snapshot for knowledge_events collection..."

    local snapshot_response
    snapshot_response=$(curl -sf -X POST \
        "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events/snapshots" \
        -H "Content-Type: application/json" 2>&1) || {
        log_error "Failed to create Qdrant snapshot"
        return 1
    }

    # Extract snapshot name from response
    local snapshot_name
    snapshot_name=$(echo "$snapshot_response" | grep -oP '"name"\s*:\s*"\K[^"]+' | head -1)

    if [ -z "$snapshot_name" ]; then
        log_error "Could not extract snapshot name from response: $snapshot_response"
        return 1
    fi

    log_info "Snapshot created: $snapshot_name"

    # Download snapshot
    log_info "Downloading snapshot..."
    curl -sf -o "${BACKUP_DIR}/qdrant_knowledge_events.snapshot" \
        "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events/snapshots/${snapshot_name}" || {
        log_error "Failed to download Qdrant snapshot"
        return 1
    }

    # Cleanup remote snapshot to save space
    curl -sf -X DELETE \
        "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events/snapshots/${snapshot_name}" \
        >/dev/null 2>&1 || log_warn "Could not cleanup remote snapshot"

    log_info "Qdrant backup completed: $(du -h "${BACKUP_DIR}/qdrant_knowledge_events.snapshot" | cut -f1)"
}

backup_neo4j() {
    log_info "Creating Neo4j database dump..."

    # Stop database for consistent dump (community edition requirement)
    docker exec "$NEO4J_CONTAINER" neo4j stop >/dev/null 2>&1 || true
    sleep 2

    # Create dump
    docker exec "$NEO4J_CONTAINER" neo4j-admin database dump \
        --to-path=/tmp \
        neo4j 2>/dev/null || {
        # Restart Neo4j even on failure
        docker exec "$NEO4J_CONTAINER" neo4j start >/dev/null 2>&1 || true
        log_error "Failed to create Neo4j dump"
        return 1
    }

    # Copy dump from container
    docker cp "${NEO4J_CONTAINER}:/tmp/neo4j.dump" "${BACKUP_DIR}/neo4j.dump" || {
        docker exec "$NEO4J_CONTAINER" neo4j start >/dev/null 2>&1 || true
        log_error "Failed to copy Neo4j dump"
        return 1
    }

    # Cleanup and restart
    docker exec "$NEO4J_CONTAINER" rm -f /tmp/neo4j.dump >/dev/null 2>&1 || true
    docker exec "$NEO4J_CONTAINER" neo4j start >/dev/null 2>&1 || true

    log_info "Neo4j backup completed: $(du -h "${BACKUP_DIR}/neo4j.dump" | cut -f1)"
}

backup_kg_events() {
    log_info "Archiving .kg-events/ directory..."

    if [ ! -d "$KG_EVENTS_DIR" ]; then
        log_warn ".kg-events/ directory not found, skipping"
        return 0
    fi

    local event_count
    event_count=$(find "$KG_EVENTS_DIR" -name "*.json" -type f 2>/dev/null | wc -l)

    if [ "$event_count" -eq 0 ]; then
        log_warn "No event files found in .kg-events/"
        return 0
    fi

    tar -czf "${BACKUP_DIR}/kg-events.tar.gz" \
        -C "$(dirname "$KG_EVENTS_DIR")" \
        "$(basename "$KG_EVENTS_DIR")" || {
        log_error "Failed to archive .kg-events/"
        return 1
    }

    log_info "Events backup completed: ${event_count} files, $(du -h "${BACKUP_DIR}/kg-events.tar.gz" | cut -f1)"
}

cleanup_old_backups() {
    log_info "Cleaning up backups older than ${RETENTION_DAYS} days..."

    local deleted_count=0
    while IFS= read -r old_backup; do
        [ -z "$old_backup" ] && continue
        rm -rf "$old_backup"
        deleted_count=$((deleted_count + 1))
        log_info "Removed old backup: $(basename "$old_backup")"
    done < <(find "$BACKUP_BASE" -maxdepth 1 -type d -mtime +${RETENTION_DAYS} 2>/dev/null)

    if [ "$deleted_count" -eq 0 ]; then
        log_info "No old backups to remove"
    else
        log_info "Removed $deleted_count old backup(s)"
    fi
}

create_manifest() {
    log_info "Creating backup manifest..."

    cat > "${BACKUP_DIR}/manifest.json" <<EOF
{
    "backup_date": "$(date -Iseconds)",
    "backup_type": "knowledge_graph",
    "components": {
        "qdrant": $([ -f "${BACKUP_DIR}/qdrant_knowledge_events.snapshot" ] && echo "true" || echo "false"),
        "neo4j": $([ -f "${BACKUP_DIR}/neo4j.dump" ] && echo "true" || echo "false"),
        "kg_events": $([ -f "${BACKUP_DIR}/kg-events.tar.gz" ] && echo "true" || echo "false")
    },
    "sizes": {
        "qdrant": "$(du -h "${BACKUP_DIR}/qdrant_knowledge_events.snapshot" 2>/dev/null | cut -f1 || echo "N/A")",
        "neo4j": "$(du -h "${BACKUP_DIR}/neo4j.dump" 2>/dev/null | cut -f1 || echo "N/A")",
        "kg_events": "$(du -h "${BACKUP_DIR}/kg-events.tar.gz" 2>/dev/null | cut -f1 || echo "N/A")"
    },
    "retention_days": ${RETENTION_DAYS}
}
EOF
}

# ============================================================================
# MAIN
# ============================================================================

main() {
    log_info "Starting Knowledge Graph backup..."
    log_info "Backup directory: $BACKUP_DIR"

    # Create backup directory
    mkdir -p "$BACKUP_DIR"

    # Run backups
    local failed=0

    backup_qdrant || failed=$((failed + 1))
    backup_neo4j || failed=$((failed + 1))
    backup_kg_events || failed=$((failed + 1))

    # Create manifest
    create_manifest

    # Cleanup old backups
    cleanup_old_backups

    # Summary
    local total_size
    total_size=$(du -sh "$BACKUP_DIR" | cut -f1)

    if [ $failed -eq 0 ]; then
        log_info "Backup completed successfully!"
        log_info "Total size: $total_size"
        log_info "Location: $BACKUP_DIR"
        exit 0
    else
        log_error "Backup completed with $failed failure(s)"
        log_info "Partial backup at: $BACKUP_DIR"
        exit 1
    fi
}

# Run if executed directly
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    main "$@"
fi

# ============================================================================
# CRON SETUP
# ============================================================================
# Add to crontab with: crontab -e
# Daily backup at 2 AM:
#   0 2 * * * /home/pook/engineer-team/deployment/backup-kg.sh >> /var/log/kg-backup.log 2>&1
#
# Ensure /backups/kg exists with proper permissions:
#   sudo mkdir -p /backups/kg && sudo chown pook:pook /backups/kg
