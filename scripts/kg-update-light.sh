#!/bin/bash

###############################################################################
# Lightweight Knowledge Graph Update Wrapper
#
# Purpose: Minimal wrapper for kg-update.sh with standard usage patterns.
#          Reduces context window load by deferring to full script.
#
# Usage:
#   kg-update-light.sh task_completion "Implemented feature X"
#   kg-update-light.sh pattern_discovered "Found caching pattern" --tags "cache,perf"
#   kg-update-light.sh --help  # Shows full documentation
#
###############################################################################

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FULL_SCRIPT="$SCRIPT_DIR/kg-update.sh"

# Quick help
if [[ "${1:-}" == "--help" ]] || [[ "${1:-}" == "-h" ]]; then
    exec "$FULL_SCRIPT" --help
fi

# Validate args
if [[ $# -lt 2 ]]; then
    echo "Usage: kg-update-light.sh EVENT_TYPE DESCRIPTION [--tags TAGS] [--metadata JSON]"
    echo ""
    echo "Quick Examples:"
    echo "  kg-update-light.sh task_completion 'Implemented auth'"
    echo "  kg-update-light.sh pattern_discovered 'API caching pattern' --tags 'cache,api'"
    echo ""
    echo "For full options: kg-update-light.sh --help"
    exit 1
fi

EVENT_TYPE="$1"
DESCRIPTION="$2"
shift 2

# Call full script with standard params
exec "$FULL_SCRIPT" \
    --event-type "$EVENT_TYPE" \
    --description "$DESCRIPTION" \
    "$@"
