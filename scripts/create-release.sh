#!/bin/bash
# Create GitHub Release (requires gh CLI: brew install gh / apt install gh)
# Run: gh auth login  first if needed

set -e
cd "$(dirname "$0")/.."

VERSION="$1"
if [ -z "$VERSION" ]; then
  VERSION=$(grep '^version' pyproject.toml | cut -d'"' -f2)
fi

echo "Creating release v$VERSION..."
gh release create "v$VERSION" \
  --title "TraceAPI v$VERSION" \
  --notes "TraceAPI - Local-first Proof-based Time-Travel API with Shareable Proof Bundles

## Installation
\`\`\`bash
pip install traceapi
\`\`\`

## Quick Start
\`\`\`bash
traceapi init
traceapi serve
traceapi worker
\`\`\`
" \
  --latest

echo "Release v$VERSION created!"
