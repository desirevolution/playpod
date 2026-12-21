#!/bin/sh
# Regenerate all direct and transitive runtime pins together with uv.
set -eu
cd "$(dirname "$0")/.."
uv pip compile --python-version 3.12 --upgrade requirements.txt -o requirements-lock.txt
