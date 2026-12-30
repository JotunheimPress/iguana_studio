#!/usr/bin/env bash
# ============================================================
# Iguana Studio — builds the image if needed and runs it as the container `iguana` on ai-net.
#   ./run-podman.sh [--rebuild] [--port PORT]   build if missing (or forced), then start
#   ./run-podman.sh --build-only [--rebuild]    build if missing (or forced), start nothing
#                                               (`stack frontend add|update` run this)
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="localhost/iguana-comfyui:latest"
CONTAINER="iguana"
NETWORK="ai-net"
PORT="7862"

REBUILD=0
BUILD_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild|-r) REBUILD=1; shift ;;
    --build-only) BUILD_ONLY=1; shift ;;
    --port|-p)    PORT="$2"; shift 2 ;;
    --help|-h)    echo "Usage: $0 [--rebuild] [--port PORT] | --build-only [--rebuild]"; exit 0 ;;
    *) echo "Unknown flag: $1"; exit 1 ;;
  esac
done

if [[ "$REBUILD" -eq 1 ]] || ! podman image exists "$IMAGE"; then
  echo "==> Building image $IMAGE …"
  # amd64 explicitly: a cached arm64 python base once had this image running under emulation.
  podman build --format docker --platform linux/amd64 -t "$IMAGE" -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
fi
if [[ "$BUILD_ONLY" -eq 1 ]]; then
  echo "✓  image $IMAGE is ready (not started: --build-only)"
  exit 0
fi

if podman container exists "$CONTAINER"; then
  echo "==> Removing existing container $CONTAINER …"
  podman rm -f "$CONTAINER"
fi

mkdir -p "$SCRIPT_DIR/data"

# Your images and videos live in the JotunheimPress user data root, not in this repo:
# <root>/iguana_studio/gallery/ (userdata.py). The stack passes JOTUNHEIM_USER_ROOT; run by
# hand it is ~/jotunheimPress. Only the root is made here (podman can't mount a missing
# folder); the app makes the gallery on its first save.
USER_ROOT="${JOTUNHEIM_USER_ROOT:-$HOME/jotunheimPress}"
mkdir -p "$USER_ROOT"
GALLERY="$USER_ROOT/iguana_studio/gallery"

# Once: what an older version left in outputs/ moves to the gallery. A name already there
# stays in outputs/ and is named, never overwritten. Thumbnails are remade in data/thumbs/.
OLD="$SCRIPT_DIR/outputs"
if [[ -d "$OLD" ]]; then
  moved=0; kept=()
  shopt -s nullglob nocaseglob
  for f in "$OLD"/*.{png,jpg,jpeg,gif,webp,mp4}; do
    [[ -f "$f" ]] || continue
    mkdir -p "$GALLERY"
    if [[ -e "$GALLERY/$(basename "$f")" ]]; then kept+=("$(basename "$f")"); continue; fi
    mv -n "$f" "$GALLERY/" && moved=$((moved + 1))
  done
  shopt -u nullglob nocaseglob
  rm -rf "$OLD/.thumbs"
  [[ "$moved" -gt 0 ]] && echo "==> Moved $moved file(s) from outputs/ to $GALLERY"
  for k in "${kept[@]}"; do
    echo "!!  outputs/$k not moved: $GALLERY already has a file by that name" >&2
  done
  rmdir "$OLD" 2>/dev/null || true
fi

# ComfyUI keeps a copy of every video it makes; Iguana deletes each one once it is downloaded.
# Only ComfyUI's output/iguana is mounted for that, nothing else of its output. COMFYUI_STATE as in
# ai-stack/comfyui/start.sh. No such folder (ComfyUI is elsewhere): no mount, and the copies stay.
VIDEO_ARGS=()
COMFY_OUTPUT="${COMFYUI_STATE:-$SCRIPT_DIR/../../ComfyUI}/output"
if [[ -d "$COMFY_OUTPUT" ]] && mkdir -p "$COMFY_OUTPUT/iguana" 2>/dev/null; then
  VIDEO_ARGS=(-v "$(realpath "$COMFY_OUTPUT")/iguana:/comfy-videos:z" -e IGUANA_COMFY_VIDEOS=/comfy-videos)
else
  echo "==> ComfyUI's output folder is not here: its copies of videos will stay in its output/iguana"
fi

# Join ai-net: ComfyUI is a container on it now, reached by name at comfyui:8188.
# Required now, not optional: comfyui:8188 only resolves on this network.
podman network exists "$NETWORK" || podman network create "$NETWORK" >/dev/null
NET_ARG="--network=$NETWORK"

# Host check (service.py): the GUI answers only to names this machine is really reached by,
# so a web page can't DNS-rebind its own name here. Add more (a DNS name, a proxy) with
# IGUANA_ALLOWED_HOSTS=a,b. A new LAN address needs a re-run of this script.
SHORT="$(hostname -s)"
HOSTS="${SHORT},${SHORT}.local,iguana"
for ip in $(hostname -I 2>/dev/null); do
  [[ "$ip" == *:* ]] || HOSTS+=",${ip}"            # IPv4 only: Starlette can't parse [v6]:port
done
[[ -n "${IGUANA_ALLOWED_HOSTS:-}" ]] && HOSTS+=",${IGUANA_ALLOWED_HOSTS}"
echo "==> Allowed host names: localhost,${HOSTS}"

echo "==> Starting $CONTAINER on port $PORT …"
podman run -d \
  --name "$CONTAINER" \
  --restart unless-stopped \
  $NET_ARG \
  -p "${PORT}:7862" \
  -e COMFY_HOST=comfyui \
  -e COMFY_PORT=8188 \
  -e PORT=7862 \
  -e IGUANA_HOST=0.0.0.0 \
  -e "IGUANA_ALLOWED_HOSTS=${HOSTS}" \
  -v "$USER_ROOT:/root/jotunheimPress:z" \
  -e JOTUNHEIM_USER_ROOT=/root/jotunheimPress \
  -v "$SCRIPT_DIR/data:/app/data:z" \
  ${VIDEO_ARGS[@]+"${VIDEO_ARGS[@]}"} \
  ${IGUANA_QUEUE_LIMIT:+-e "IGUANA_QUEUE_LIMIT=$IGUANA_QUEUE_LIMIT"} \
  ${IGUANA_TEXT_URL+-e "IGUANA_TEXT_URL=$IGUANA_TEXT_URL"} \
  "$IMAGE"

echo ""
echo "✓  Iguana Studio is running."
echo "   Open: http://localhost:${PORT}   (other devices: http://$(hostname -s).local:${PORT})"
echo "   Logs: podman logs -f $CONTAINER"
