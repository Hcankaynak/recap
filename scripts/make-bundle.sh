#!/usr/bin/env bash
# Build the image for the target servers and pack everything needed on the internal
# network into one archive: dist/recap-bundle-<version>-<arch>.tar.gz
#
#   ./scripts/make-bundle.sh                    # linux/amd64 (usual x86 servers)
#   PLATFORM=linux/arm64 ./scripts/make-bundle.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PLATFORM="${PLATFORM:-linux/amd64}"
IMAGE="${RECAP_IMAGE:-recap:latest}"
VERSION="$(python3 -c 'import re;print(re.search(r"__version__ = \"(.+?)\"", open("app/__init__.py").read()).group(1))')"
ARCH="${PLATFORM#linux/}"
NAME="recap-bundle-${VERSION}-${ARCH}"
OUT="dist/${NAME}"

echo ">> Building ${IMAGE} for ${PLATFORM}"
docker build --platform "$PLATFORM" -t "$IMAGE" .

built="$(docker image inspect "$IMAGE" --format '{{.Os}}/{{.Architecture}}')"
if [[ "$built" != "$PLATFORM" ]]; then
  echo "!! Built image is $built, expected $PLATFORM" >&2
  exit 1
fi

echo ">> Assembling ${OUT}"
rm -rf "$OUT" "dist/${NAME}.tar.gz"
mkdir -p "$OUT/certs" "$OUT/exports"
docker save "$IMAGE" -o "$OUT/recap-image.tar"
cp deploy/docker-compose.yml deploy/KURULUM.md .env.example "$OUT/"
cp -R config prompts "$OUT/"
cp certs/README.txt "$OUT/certs/" 2>/dev/null || true
# Ship any certificates you already put in ./certs
find certs -type f ! -name README.txt -exec cp {} "$OUT/certs/" \; 2>/dev/null || true

tar -C dist -czf "dist/${NAME}.tar.gz" "$NAME"
( cd dist && shasum -a 256 "${NAME}.tar.gz" > "${NAME}.tar.gz.sha256" )

echo
echo "Done: dist/${NAME}.tar.gz  ($(du -h "dist/${NAME}.tar.gz" | cut -f1))"
echo "Copy it (and the .sha256) to the internal server, then:"
echo "  tar xzf ${NAME}.tar.gz && cd ${NAME}"
echo "  docker load -i recap-image.tar"
echo "  cp .env.example .env   # edit it"
echo "  docker compose up -d"
