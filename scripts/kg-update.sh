#!/bin/bash

set -euo pipefail

# REQUIRED: jq is mandatory for JSON operations
if ! command -v jq &>/dev/null; then
    echo -e "\033[0;31m[ERROR]\033[0m jq is required but not installed" >&2
    exit 1
fi

###############################################################################
# Knowledge Graph Update Script
# 
# Purpose: Automatically update engineer-team knowledge graph with task
#          completion events, patterns, and insights.
#
# Usage:
#   kg-update.sh --event-type task_completion \
#                --description "Implemented user auth" \
#                --metadata '{"task_type":"feature","complexity":"medium"}'
#
# Supported Event Types:
#   - task_completion
#   - pattern_discovered
#   - best_practice
#   - integration_pattern
#   - optimization
#   - security_fix
#   - architecture_decision
#   - test_coverage
#
###############################################################################

# Configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
API_URL="${ENGINEER_TEAM_API_URL:-http://localhost:8000}"
QDRANT_URL="${QDRANT_URL:-http://localhost:6333}"
NEO4J_URL="${NEO4J_URL:-bolt://localhost:7687}"
LOG_FILE="/tmp/kg-update-$(date +%Y%m%d-%H%M%S).log"

# Color codes
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

###############################################################################
# Helper Functions
###############################################################################

log_info() {
    echo -e "${BLUE}[INFO]${NC} $*" | tee -a "$LOG_FILE"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $*" | tee -a "$LOG_FILE"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $*" | tee -a "$LOG_FILE"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $*" | tee -a "$LOG_FILE"
}

# Load sanitizer helper
if [[ -f "$PROJECT_ROOT/lib/sanitize.sh" ]]; then
    source "$PROJECT_ROOT/lib/sanitize.sh"
    # Check if sanitizer is available
    if is_sanitizer_healthy; then
        SANITIZER_AVAILABLE=true
        log_info "Data sanitizer is available and healthy"
    else
        log_warning "Data sanitizer not available, proceeding without sanitization"
        SANITIZER_AVAILABLE=false
    fi
else
    log_warning "Sanitizer helper not found at $PROJECT_ROOT/lib/sanitize.sh"
    SANITIZER_AVAILABLE=false
fi

print_usage() {
    cat << 'USAGE'
Usage: kg-update.sh [OPTIONS]

Required Options:
  --event-type TYPE          Type of knowledge graph event
                            (task_completion, pattern_discovered, etc.)
  --description TEXT         Description of the event/task

Optional Options:
  --metadata JSON           Additional metadata as JSON string
                           (default: {})
  --agent-id ID             ID of agent that performed task
  --task-id ID              ID of related task
  --tags TAGS              Comma-separated tags for indexing
  --related-ids IDS        Comma-separated IDs of related entities
  --api-url URL            Custom API endpoint URL
  --qdrant-url URL         Custom Qdrant endpoint URL
  --neo4j-url URL          Custom Neo4j endpoint URL
  --dry-run               Show what would be done without executing
  --verbose               Verbose output
  --help                  Show this help message

Environment Variables:
  ENGINEER_TEAM_API_URL     API endpoint (default: http://localhost:8000)
  QDRANT_URL               Qdrant endpoint (default: http://localhost:6333)
  NEO4J_URL                Neo4j endpoint (default: bolt://localhost:7687)

Examples:
  kg-update.sh --event-type task_completion \
               --description "Implemented authentication system" \
               --metadata '{"task_type":"feature","complexity":"high"}'

  kg-update.sh --event-type pattern_discovered \
               --description "Found caching pattern for API responses" \
               --tags "caching,performance,api" \
               --agent-id python_development_1

  kg-update.sh --event-type security_fix \
               --description "Fixed SQL injection vulnerability" \
               --related-ids "task_123,cve_2024_001" \
               --metadata '{"severity":"critical","affected_components":["api","db"]}'

USAGE
}

###############################################################################
# Validation Functions
###############################################################################

validate_event_type() {
    local event_type="$1"
    local valid_types=(
        "task_completion"
        "pattern_discovered"
        "best_practice"
        "integration_pattern"
        "optimization"
        "security_fix"
        "architecture_decision"
        "test_coverage"
        "bug_discovery"
        "performance_improvement"
    )
    
    for valid_type in "${valid_types[@]}"; do
        if [[ "$event_type" == "$valid_type" ]]; then
            return 0
        fi
    done
    
    log_error "Invalid event type: $event_type"
    log_error "Valid types: ${valid_types[*]}"
    return 1
}

validate_json() {
    local json_str="$1"
    if ! command -v jq &> /dev/null; then
        log_error "jq is required but not installed"
        return 1
    fi
    if ! echo "$json_str" | jq . > /dev/null 2>&1; then
        log_error "Invalid JSON: $json_str"
        return 1
    fi
    return 0
}

###############################################################################
# Utility Functions
###############################################################################

generate_event_id() {
    echo "evt_$(date +%s)_$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' ')"
}

convert_tags_to_json() {
    local tags="$1"
    local first=true
    local json_array="["
    
    IFS=',' read -ra TAG_ARRAY <<< "$tags"
    for tag in "${TAG_ARRAY[@]}"; do
        tag=$(echo "$tag" | xargs)  # trim whitespace
        if [[ "$first" == "true" ]]; then
            json_array+="\"$tag\""
            first=false
        else
            json_array+=", \"$tag\""
        fi
    done
    json_array+="]"
    
    echo "$json_array"
}

###############################################################################
# Knowledge Graph Operations
###############################################################################

build_event_payload() {
    local event_type="$1"
    local description="$2"
    local metadata="$3"
    local agent_id="$4"
    local task_id="$5"
    local tags="$6"
    local related_ids="$7"

    local event_id=$(generate_event_id)
    local timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

    # Sanitize description if sanitizer is available
    local sanitized_description="$description"
    if [[ "$SANITIZER_AVAILABLE" == "true" ]]; then
        sanitized_description=$(sanitize_text "$description" "email,phone")
    fi

    # Escape description for JSON
    local escaped_desc=$(echo "$sanitized_description" | sed 's/"/\\"/g')
    
    # Build the payload
    local payload="{
  \"event_id\": \"$event_id\",
  \"event_type\": \"$event_type\",
  \"description\": \"$escaped_desc\",
  \"timestamp\": \"$timestamp\",
  \"metadata\": $metadata"
    
    if [[ -n "$agent_id" ]]; then
        payload+=",
  \"agent_id\": \"$agent_id\""
    fi
    
    if [[ -n "$task_id" ]]; then
        payload+=",
  \"task_id\": \"$task_id\""
    fi
    
    if [[ -n "$tags" ]]; then
        local tags_json=$(convert_tags_to_json "$tags")
        payload+=",
  \"tags\": $tags_json"
    fi
    
    if [[ -n "$related_ids" ]]; then
        local related_json=$(convert_tags_to_json "$related_ids")
        payload+=",
  \"related_ids\": $related_json"
    fi
    
    payload+="
}"
    
    echo "$payload"
}

update_qdrant() {
    local payload="$1"
    local dry_run="$2"

    log_info "Updating Qdrant vector store..."

    if [[ "$dry_run" == "true" ]]; then
        log_info "[DRY-RUN] Would PUT to Qdrant: $QDRANT_URL/collections/knowledge_events/points"
        return 0
    fi

    # Extract description for embedding (using jq for safe JSON parsing)
    local description=$(echo "$payload" | jq -r '.description')
    local event_id=$(echo "$payload" | jq -r '.event_id')

    # Generate UUID from event_id (deterministic)
    local point_id=$(echo -n "$event_id" | python3 -c "import sys,uuid; print(uuid.uuid5(uuid.NAMESPACE_DNS, sys.stdin.read()))")

    # Generate embedding using sentence-transformers
    local embedding
    if command -v python3 &> /dev/null; then
        # Pass description via environment variable to prevent shell injection
        embedding=$(DESCRIPTION="$description" python3 << 'PYEOF'
import sys
import os
try:
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer('all-MiniLM-L6-v2', device='cpu')
    desc = os.environ.get('DESCRIPTION', '')
    vec = model.encode(desc).tolist()
    print(','.join(str(v) for v in vec))
except Exception as e:
    print(f"ERROR:{e}", file=sys.stderr)
    sys.exit(1)
PYEOF
        )

        if [[ $? -ne 0 ]] || [[ -z "$embedding" ]]; then
            log_warning "Could not generate embedding, skipping Qdrant update"
            return 0
        fi
    else
        log_warning "Python3 not available for embedding generation"
        return 0
    fi

    # Build Qdrant-compatible payload
    local qdrant_payload=$(cat << QDRANT
{
  "points": [
    {
      "id": "$point_id",
      "vector": [$embedding],
      "payload": $payload
    }
  ]
}
QDRANT
    )

    # Try to update Qdrant if available
    if command -v curl &> /dev/null; then
        local response
        if response=$(curl -s -X PUT "$QDRANT_URL/collections/knowledge_events/points?wait=true" \
                           -H "Content-Type: application/json" \
                           -d "$qdrant_payload" 2>&1); then

            if echo "$response" | grep -q '"status":"ok"'; then
                log_success "Qdrant updated successfully (point: $point_id)"
                return 0
            elif echo "$response" | grep -q "error"; then
                log_warning "Qdrant returned error: $response"
                return 0
            else
                log_success "Qdrant response: $response"
                return 0
            fi
        else
            log_warning "Could not reach Qdrant at $QDRANT_URL (optional)"
            return 0
        fi
    fi
}

update_neo4j() {
    local payload="$1"
    local dry_run="$2"
    
    log_info "Updating Neo4j knowledge graph..."
    
    if [[ "$dry_run" == "true" ]]; then
        log_info "[DRY-RUN] Would create Neo4j nodes and relationships"
        return 0
    fi
    
    log_warning "Neo4j update deferred to API service (stub implementation)"
    return 0
}

save_event_locally() {
    local payload="$1"
    local kg_storage_dir="$PROJECT_ROOT/.kg-events"

    # Create directory with restrictive permissions (owner-only access)
    mkdir -p -m 700 "$kg_storage_dir"

    local timestamp=$(date +%Y%m%d-%H%M%S)
    local event_file="$kg_storage_dir/event_${timestamp}.json"

    if command -v jq &> /dev/null; then
        echo "$payload" | jq . > "$event_file" 2>/dev/null || echo "$payload" > "$event_file"
    else
        echo "$payload" > "$event_file"
    fi
    # Set restrictive permissions on event file (owner read/write only)
    chmod 600 "$event_file"

    log_success "Event saved locally: $event_file"

    # Also append to cumulative log
    local kg_log="$kg_storage_dir/knowledge_graph.log"
    {
        echo "$(date -u +"%Y-%m-%dT%H:%M:%SZ") | Event ID: $(echo "$payload" | grep -o '"event_id": "[^"]*' | cut -d'"' -f4) | Type: $(echo "$payload" | grep -o '"event_type": "[^"]*' | cut -d'"' -f4)"
    } >> "$kg_log"
    # Set restrictive permissions on log file (owner read/write only)
    chmod 600 "$kg_log"
}

###############################################################################
# Main Execution
###############################################################################

main() {
    # Parse arguments
    local event_type=""
    local description=""
    local metadata="{}"
    local agent_id=""
    local task_id=""
    local tags=""
    local related_ids=""
    local dry_run="false"
    local verbose="false"
    
    while [[ $# -gt 0 ]]; do
        case $1 in
            --event-type)
                event_type="$2"
                shift 2
                ;;
            --description)
                description="$2"
                shift 2
                ;;
            --metadata)
                metadata="$2"
                shift 2
                ;;
            --agent-id)
                agent_id="$2"
                shift 2
                ;;
            --task-id)
                task_id="$2"
                shift 2
                ;;
            --tags)
                tags="$2"
                shift 2
                ;;
            --related-ids)
                related_ids="$2"
                shift 2
                ;;
            --api-url)
                API_URL="$2"
                shift 2
                ;;
            --qdrant-url)
                QDRANT_URL="$2"
                shift 2
                ;;
            --neo4j-url)
                NEO4J_URL="$2"
                shift 2
                ;;
            --dry-run)
                dry_run="true"
                shift
                ;;
            --verbose)
                verbose="true"
                shift
                ;;
            --help)
                print_usage
                exit 0
                ;;
            *)
                log_error "Unknown option: $1"
                print_usage
                exit 1
                ;;
        esac
    done
    
    # Validation
    if [[ -z "$event_type" ]]; then
        log_error "Missing required option: --event-type"
        print_usage
        exit 1
    fi
    
    if [[ -z "$description" ]]; then
        log_error "Missing required option: --description"
        print_usage
        exit 1
    fi
    
    if ! validate_event_type "$event_type"; then
        exit 1
    fi
    
    if ! validate_json "$metadata"; then
        exit 1
    fi
    
    # Log execution start
    log_info "Knowledge Graph Update Script"
    log_info "Event Type: $event_type"
    log_info "Description: $description"
    [[ "$dry_run" == "true" ]] && log_info "DRY-RUN MODE ENABLED"
    
    # Build payload
    local payload=$(build_event_payload "$event_type" "$description" "$metadata" \
                                        "$agent_id" "$task_id" "$tags" "$related_ids")
    
    if [[ "$verbose" == "true" ]]; then
        log_info "Event Payload:"
        echo "$payload"
    fi
    
    # Update knowledge graph
    update_qdrant "$payload" "$dry_run"
    update_neo4j "$payload" "$dry_run"
    
    # Always save locally as backup
    save_event_locally "$payload"
    
    # Success
    log_success "Knowledge graph update completed"
    log_info "Log saved to: $LOG_FILE"
    
    return 0
}

# Execute main function
main "$@"
exit $?
