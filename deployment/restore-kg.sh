#!/bin/bash

# Knowledge Graph Restore Script
# Restores from backup: Qdrant snapshots, Neo4j dumps, .kg-events/ archive
# Usage: restore-kg.sh YYYYMMDD [--component qdrant|neo4j|events] [--dry-run]

set -euo pipefail

# ============================================================================
# CONFIGURATION
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
BACKUP_BASE="/backups/kg"

# Service endpoints
QDRANT_HOST="${QDRANT_HOST:-localhost}"
QDRANT_PORT="${QDRANT_PORT:-6333}"
NEO4J_CONTAINER="${NEO4J_CONTAINER:-engineer-team-neo4j}"
KG_EVENTS_DIR="${PROJECT_ROOT}/.kg-events"

# Colors (disabled for non-terminal)
if [ -t 1 ]; then
    RED='\033[0;31m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    BLUE='\033[0;34m'
    NC='\033[0m'
else
    RED='' GREEN='' YELLOW='' BLUE='' NC=''
fi

# ============================================================================
# LOGGING
# ============================================================================

log_info()    { echo -e "[$(date +%H:%M:%S)] ${GREEN}INFO${NC}  $*"; }
log_warn()    { echo -e "[$(date +%H:%M:%S)] ${YELLOW}WARN${NC}  $*"; }
log_error()   { echo -e "[$(date +%H:%M:%S)] ${RED}ERROR${NC} $*" >&2; }
log_step()    { echo -e "[$(date +%H:%M:%S)] ${BLUE}STEP${NC}  $*"; }

# ============================================================================
# USAGE
# ============================================================================

usage() {
    cat <<EOF
Usage: $(basename "$0") YYYYMMDD [OPTIONS]

Restore Knowledge Graph from backup.

Arguments:
    YYYYMMDD              Backup date to restore (e.g., 20260115)

Options:
    --component TYPE      Restore only specific component:
                          qdrant  - Qdrant vector database
                          neo4j   - Neo4j graph database
                          events  - .kg-events/ event files
    --dry-run             Show what would be restored without executing
    --force               Skip confirmation prompts
    --list                List available backups and exit
    -h, --help            Show this help message

Examples:
    $(basename "$0") 20260115                    # Full restore
    $(basename "$0") 20260115 --component neo4j # Restore only Neo4j
    $(basename "$0") 20260115 --dry-run         # Preview restore
    $(basename "$0") --list                      # List backups

EOF
    exit "${1:-0}"
}

# ============================================================================
# ARGUMENT PARSING
# ============================================================================

BACKUP_DATE=""
COMPONENT=""
DRY_RUN=false
FORCE=false
LIST_ONLY=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --component)
            COMPONENT="$2"
            if [[ ! "$COMPONENT" =~ ^(qdrant|neo4j|events)$ ]]; then
                log_error "Invalid component: $COMPONENT (must be qdrant, neo4j, or events)"
                exit 1
            fi
            shift 2
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --force)
            FORCE=true
            shift
            ;;
        --list)
            LIST_ONLY=true
            shift
            ;;
        -h|--help)
            usage 0
            ;;
        -*)
            log_error "Unknown option: $1"
            usage 1
            ;;
        *)
            if [[ -z "$BACKUP_DATE" ]]; then
                BACKUP_DATE="$1"
            else
                log_error "Unexpected argument: $1"
                usage 1
            fi
            shift
            ;;
    esac
done

# ============================================================================
# LIST BACKUPS
# ============================================================================

list_backups() {
    log_info "Available backups in $BACKUP_BASE:"
    echo ""

    if [ ! -d "$BACKUP_BASE" ]; then
        log_warn "Backup directory does not exist: $BACKUP_BASE"
        exit 0
    fi

    local found=0
    for backup_dir in "$BACKUP_BASE"/*/; do
        [ ! -d "$backup_dir" ] && continue

        local date_name
        date_name=$(basename "$backup_dir")

        # Check manifest
        if [ -f "${backup_dir}manifest.json" ]; then
            local qdrant_status neo4j_status events_status
            qdrant_status=$(grep -oP '"qdrant"\s*:\s*\K(true|false)' "${backup_dir}manifest.json" 2>/dev/null || echo "unknown")
            neo4j_status=$(grep -oP '"neo4j"\s*:\s*\K(true|false)' "${backup_dir}manifest.json" 2>/dev/null || echo "unknown")
            events_status=$(grep -oP '"kg_events"\s*:\s*\K(true|false)' "${backup_dir}manifest.json" 2>/dev/null || echo "unknown")

            local total_size
            total_size=$(du -sh "$backup_dir" 2>/dev/null | cut -f1)

            printf "  %s  [Qdrant: %s, Neo4j: %s, Events: %s]  Size: %s\n" \
                "$date_name" "$qdrant_status" "$neo4j_status" "$events_status" "$total_size"
        else
            printf "  %s  [no manifest]\n" "$date_name"
        fi
        found=$((found + 1))
    done

    if [ $found -eq 0 ]; then
        log_warn "No backups found"
    else
        echo ""
        log_info "Found $found backup(s)"
    fi
}

if [ "$LIST_ONLY" = true ]; then
    list_backups
    exit 0
fi

# Validate backup date argument
if [ -z "$BACKUP_DATE" ]; then
    log_error "Backup date required (YYYYMMDD format)"
    usage 1
fi

if [[ ! "$BACKUP_DATE" =~ ^[0-9]{8}$ ]]; then
    log_error "Invalid date format: $BACKUP_DATE (expected YYYYMMDD)"
    exit 1
fi

BACKUP_DIR="${BACKUP_BASE}/${BACKUP_DATE}"

if [ ! -d "$BACKUP_DIR" ]; then
    log_error "Backup not found: $BACKUP_DIR"
    log_info "Use --list to see available backups"
    exit 1
fi

# ============================================================================
# CONFIRMATION
# ============================================================================

confirm_restore() {
    if [ "$FORCE" = true ]; then
        return 0
    fi

    echo ""
    log_warn "This will restore data from backup: $BACKUP_DATE"

    if [ -n "$COMPONENT" ]; then
        log_warn "Component: $COMPONENT only"
    else
        log_warn "Components: ALL (qdrant, neo4j, events)"
    fi

    log_warn "EXISTING DATA WILL BE OVERWRITTEN!"
    echo ""

    read -r -p "Are you sure you want to continue? [y/N] " response
    case "$response" in
        [yY][eE][sS]|[yY])
            return 0
            ;;
        *)
            log_info "Restore cancelled"
            exit 0
            ;;
    esac
}

# ============================================================================
# RESTORE FUNCTIONS
# ============================================================================

restore_qdrant() {
    local snapshot_file="${BACKUP_DIR}/qdrant_knowledge_events.snapshot"

    if [ ! -f "$snapshot_file" ]; then
        log_warn "Qdrant snapshot not found: $snapshot_file"
        return 1
    fi

    log_step "Restoring Qdrant collection: knowledge_events"

    if [ "$DRY_RUN" = true ]; then
        log_info "[DRY-RUN] Would restore from: $snapshot_file"
        log_info "[DRY-RUN] Size: $(du -h "$snapshot_file" | cut -f1)"
        return 0
    fi

    # Check if Qdrant is reachable
    if ! curl -sf "http://${QDRANT_HOST}:${QDRANT_PORT}/collections" >/dev/null 2>&1; then
        log_error "Cannot connect to Qdrant at ${QDRANT_HOST}:${QDRANT_PORT}"
        return 1
    fi

    # Delete existing collection (if exists)
    log_info "Removing existing collection (if any)..."
    curl -sf -X DELETE "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events" >/dev/null 2>&1 || true
    sleep 2

    # Upload and recover from snapshot
    log_info "Uploading snapshot..."
    local restore_response
    restore_response=$(curl -sf -X POST \
        "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events/snapshots/upload?priority=snapshot" \
        -H "Content-Type: multipart/form-data" \
        -F "snapshot=@${snapshot_file}" 2>&1) || {
        log_error "Failed to upload Qdrant snapshot"
        log_error "Response: $restore_response"
        return 1
    }

    # Verify restore
    sleep 3
    local points_count
    points_count=$(curl -sf "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events" | \
        grep -oP '"points_count"\s*:\s*\K[0-9]+' | head -1 || echo "0")

    log_info "Qdrant restore completed: $points_count points restored"
    return 0
}

restore_neo4j() {
    local dump_file="${BACKUP_DIR}/neo4j.dump"

    if [ ! -f "$dump_file" ]; then
        log_warn "Neo4j dump not found: $dump_file"
        return 1
    fi

    log_step "Restoring Neo4j database"

    if [ "$DRY_RUN" = true ]; then
        log_info "[DRY-RUN] Would restore from: $dump_file"
        log_info "[DRY-RUN] Size: $(du -h "$dump_file" | cut -f1)"
        return 0
    fi

    # Check if container exists
    if ! docker inspect "$NEO4J_CONTAINER" >/dev/null 2>&1; then
        log_error "Neo4j container not found: $NEO4J_CONTAINER"
        return 1
    fi

    # Copy dump to container
    log_info "Copying dump file to container..."
    docker cp "$dump_file" "${NEO4J_CONTAINER}:/tmp/neo4j.dump" || {
        log_error "Failed to copy dump file to container"
        return 1
    }

    # Stop Neo4j
    log_info "Stopping Neo4j service..."
    docker exec "$NEO4J_CONTAINER" neo4j stop >/dev/null 2>&1 || true
    sleep 3

    # Restore database
    log_info "Restoring database from dump..."
    docker exec "$NEO4J_CONTAINER" neo4j-admin database load \
        --from-path=/tmp \
        --overwrite-destination=true \
        neo4j 2>/dev/null || {
        log_error "Failed to restore Neo4j database"
        # Attempt restart anyway
        docker exec "$NEO4J_CONTAINER" neo4j start >/dev/null 2>&1 || true
        return 1
    }

    # Cleanup and restart
    docker exec "$NEO4J_CONTAINER" rm -f /tmp/neo4j.dump >/dev/null 2>&1 || true

    log_info "Starting Neo4j service..."
    docker exec "$NEO4J_CONTAINER" neo4j start >/dev/null 2>&1 || true

    # Wait for startup
    local retries=30
    while [ $retries -gt 0 ]; do
        if docker exec "$NEO4J_CONTAINER" cypher-shell -u neo4j -p "${NEO4J_PASSWORD:-default_password}" \
            "MATCH (n) RETURN count(n) LIMIT 1" >/dev/null 2>&1; then
            break
        fi
        sleep 2
        retries=$((retries - 1))
    done

    if [ $retries -eq 0 ]; then
        log_warn "Neo4j may still be starting up"
    fi

    # Verify restore
    local node_count
    node_count=$(docker exec "$NEO4J_CONTAINER" cypher-shell -u neo4j -p "${NEO4J_PASSWORD:-default_password}" \
        "MATCH (n) RETURN count(n) AS count" 2>/dev/null | tail -1 | tr -d ' ' || echo "unknown")

    log_info "Neo4j restore completed: $node_count nodes"
    return 0
}

restore_kg_events() {
    local archive_file="${BACKUP_DIR}/kg-events.tar.gz"

    if [ ! -f "$archive_file" ]; then
        log_warn "Events archive not found: $archive_file"
        return 1
    fi

    log_step "Restoring .kg-events/ directory"

    if [ "$DRY_RUN" = true ]; then
        log_info "[DRY-RUN] Would restore from: $archive_file"
        log_info "[DRY-RUN] Size: $(du -h "$archive_file" | cut -f1)"
        log_info "[DRY-RUN] Target: $KG_EVENTS_DIR"
        return 0
    fi

    # Backup existing events (if any)
    if [ -d "$KG_EVENTS_DIR" ]; then
        local existing_count
        existing_count=$(find "$KG_EVENTS_DIR" -name "*.json" -type f 2>/dev/null | wc -l)

        if [ "$existing_count" -gt 0 ]; then
            log_info "Backing up existing $existing_count event files..."
            local backup_name="${KG_EVENTS_DIR}.pre-restore-$(date +%Y%m%d%H%M%S)"
            mv "$KG_EVENTS_DIR" "$backup_name"
            log_info "Existing events moved to: $backup_name"
        else
            rm -rf "$KG_EVENTS_DIR"
        fi
    fi

    # Extract archive
    log_info "Extracting events archive..."
    tar -xzf "$archive_file" -C "$(dirname "$KG_EVENTS_DIR")" || {
        log_error "Failed to extract events archive"
        return 1
    }

    # Verify restore
    local restored_count
    restored_count=$(find "$KG_EVENTS_DIR" -name "*.json" -type f 2>/dev/null | wc -l)

    log_info "Events restore completed: $restored_count files"
    return 0
}

# ============================================================================
# DATA INTEGRITY VERIFICATION
# ============================================================================

verify_integrity() {
    log_step "Verifying data integrity..."

    local failed=0

    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "qdrant" ]; then
        # Verify Qdrant
        log_info "Checking Qdrant collection..."
        local qdrant_status
        qdrant_status=$(curl -sf "http://${QDRANT_HOST}:${QDRANT_PORT}/collections/knowledge_events" 2>/dev/null) || {
            log_warn "Cannot verify Qdrant: service unreachable"
            failed=$((failed + 1))
        }

        if [ -n "$qdrant_status" ]; then
            local status
            status=$(echo "$qdrant_status" | grep -oP '"status"\s*:\s*"\K[^"]+' | head -1)
            if [ "$status" = "green" ]; then
                log_info "Qdrant: collection healthy (status: $status)"
            else
                log_warn "Qdrant: collection status is $status"
                failed=$((failed + 1))
            fi
        fi
    fi

    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "neo4j" ]; then
        # Verify Neo4j
        log_info "Checking Neo4j database..."
        local neo4j_check
        neo4j_check=$(docker exec "$NEO4J_CONTAINER" cypher-shell -u neo4j -p "${NEO4J_PASSWORD:-default_password}" \
            "CALL db.info() YIELD name RETURN name" 2>/dev/null) || {
            log_warn "Cannot verify Neo4j: database unreachable"
            failed=$((failed + 1))
        }

        if [ -n "$neo4j_check" ]; then
            log_info "Neo4j: database responding"
        fi
    fi

    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "events" ]; then
        # Verify events
        log_info "Checking .kg-events/ directory..."
        if [ -d "$KG_EVENTS_DIR" ]; then
            local event_count invalid_count
            event_count=$(find "$KG_EVENTS_DIR" -name "*.json" -type f 2>/dev/null | wc -l)

            # Check JSON validity (sample first 10)
            invalid_count=0
            while IFS= read -r jsonfile; do
                [ -z "$jsonfile" ] && continue
                if ! python3 -c "import json; json.load(open('$jsonfile'))" 2>/dev/null; then
                    invalid_count=$((invalid_count + 1))
                fi
            done < <(find "$KG_EVENTS_DIR" -name "*.json" -type f 2>/dev/null | head -10)

            if [ "$invalid_count" -gt 0 ]; then
                log_warn "Events: found $invalid_count invalid JSON files (sampled)"
                failed=$((failed + 1))
            else
                log_info "Events: $event_count files, JSON validation passed"
            fi
        else
            log_warn "Events: directory not found"
            failed=$((failed + 1))
        fi
    fi

    return $failed
}

# ============================================================================
# MAIN
# ============================================================================

main() {
    log_info "Knowledge Graph Restore"
    log_info "Backup source: $BACKUP_DIR"

    if [ "$DRY_RUN" = true ]; then
        log_info "Mode: DRY-RUN (no changes will be made)"
    fi

    # Show manifest info
    if [ -f "${BACKUP_DIR}/manifest.json" ]; then
        log_info "Backup manifest:"
        cat "${BACKUP_DIR}/manifest.json" | head -20
        echo ""
    fi

    # Confirm before restore
    if [ "$DRY_RUN" = false ]; then
        confirm_restore
    fi

    local failed=0

    # Restore components
    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "qdrant" ]; then
        restore_qdrant || failed=$((failed + 1))
    fi

    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "neo4j" ]; then
        restore_neo4j || failed=$((failed + 1))
    fi

    if [ -z "$COMPONENT" ] || [ "$COMPONENT" = "events" ]; then
        restore_kg_events || failed=$((failed + 1))
    fi

    # Verify integrity (skip for dry-run)
    if [ "$DRY_RUN" = false ]; then
        echo ""
        verify_integrity || failed=$((failed + 1))
    fi

    # Summary
    echo ""
    if [ "$DRY_RUN" = true ]; then
        log_info "Dry-run completed. Use without --dry-run to perform actual restore."
    elif [ $failed -eq 0 ]; then
        log_info "Restore completed successfully!"
    else
        log_error "Restore completed with $failed issue(s)"
        exit 1
    fi
}

# Run if executed directly
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    main "$@"
fi
