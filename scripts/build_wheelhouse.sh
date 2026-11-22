#!/bin/sh
# Builds Linux wheels for every Python dependency of the Docker image into ./wheelhouse, so the image can
# later be built with no access to PyPI:  OFFLINE_WHEELS=1 docker compose build
#
# Run it once on a machine (or network) that can reach PyPI. The wheels are built inside the same base
# image as the Dockerfile, so they match its Python version and CPU architecture (amd64 or arm64; pass
# PLATFORM=linux/amd64 to build for the other one). Host macOS/Windows wheels would not work in the image.
set -eu
cd "$(dirname "$0")/.."
PLATFORM="${PLATFORM:-}"
EXTRAS="${EXTRAS:-dev,discover,vision,demo}"
INDEX="${PIP_INDEX_URL:-https://pypi.org/simple}"
mkdir -p wheelhouse
docker run --rm ${PLATFORM:+--platform "$PLATFORM"} -v "$PWD:/src:ro" -v "$PWD/wheelhouse:/wheelhouse" \
  -e PIP_INDEX_URL="$INDEX" python:3.13-slim sh -c "
    apt-get update -qq && apt-get install -y -qq --no-install-recommends g++ >/dev/null &&
    mkdir /tmp/src && cp -r /src/pyproject.toml /src/README.md /src/ftf /tmp/src/ && cd /tmp/src &&
    pip wheel --no-cache-dir -w /wheelhouse '.[${EXTRAS}]' &&
    pip wheel --no-cache-dir -w /wheelhouse setuptools wheel &&
    rm -f /wheelhouse/follow_the_fake-*.whl"
ls wheelhouse | wc -l
