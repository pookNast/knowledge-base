#!/bin/bash
# Generate self-signed TLS certificates for Qdrant
# Usage: ./generate-certs.sh [output-dir]

set -euo pipefail

OUTPUT_DIR="${1:-$(dirname "$0")/../qdrant/certs}"
DAYS_VALID=365
KEY_SIZE=2048

# Ensure output directory exists
mkdir -p "$OUTPUT_DIR"

# Certificate subject (adjust for your organization)
SUBJECT="/CN=qdrant/O=engineer-team/OU=dev"

echo "Generating Qdrant TLS certificates..."
echo "Output directory: $OUTPUT_DIR"

# Generate private key
echo "→ Generating private key..."
openssl genrsa -out "$OUTPUT_DIR/server.key" "$KEY_SIZE"

# Generate self-signed certificate
echo "→ Generating self-signed certificate..."
openssl req -new -x509 \
    -key "$OUTPUT_DIR/server.key" \
    -out "$OUTPUT_DIR/server.crt" \
    -days "$DAYS_VALID" \
    -subj "$SUBJECT" \
    -addext "subjectAltName=DNS:qdrant,DNS:localhost,IP:127.0.0.1"

# Set secure permissions
chmod 600 "$OUTPUT_DIR/server.key"
chmod 644 "$OUTPUT_DIR/server.crt"

echo ""
echo "✓ Certificates generated successfully:"
echo "  - $OUTPUT_DIR/server.key (private key)"
echo "  - $OUTPUT_DIR/server.crt (certificate)"
echo ""
echo "To enable TLS for Qdrant, set QDRANT_TLS_ENABLED=true in your environment."
echo ""
echo "Certificate details:"
openssl x509 -in "$OUTPUT_DIR/server.crt" -noout -subject -dates
