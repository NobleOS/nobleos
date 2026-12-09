#!/usr/bin/env bash
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Run a command in the pinned NobleOS toolchain container image
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#

set -euo pipefail

DEFAULT_IMAGE="ghcr.io/nobleos/toolchain:latest"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly DEFAULT_IMAGE
readonly SCRIPT_DIR
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
readonly REPO_ROOT

usage() {
    cat <<'EOF'
Usage: build.sh [-j JOBS] [-i IMAGE] [--] [COMMAND...]

Run COMMAND inside the NobleOS toolchain container with this checkout mounted
at /src.  With no COMMAND, configure the amd64-clang-cl preset and build the
bootcd target.

  -j JOBS   parallel build jobs (default: nproc); exported as NOBLEOS_JOBS
  -i IMAGE  container image (default: $NOBLEOS_TOOLCHAIN_IMAGE, or
            ghcr.io/nobleos/toolchain:latest)
  -h        show this help

The container engine is $NOBLEOS_CONTAINER_ENGINE when set, otherwise the
first of docker and podman found in PATH.
EOF
}

jobs="$(nproc 2>/dev/null || printf '1')"
image="${NOBLEOS_TOOLCHAIN_IMAGE:-${DEFAULT_IMAGE}}"

while getopts ":j:i:h" opt; do
    case "${opt}" in
        j) jobs="${OPTARG}" ;;
        i) image="${OPTARG}" ;;
        h)
            usage
            exit 0
            ;;
        :)
            echo "error: -${OPTARG} needs an argument" >&2
            exit 2
            ;;
        *)
            usage >&2
            exit 2
            ;;
    esac
done
shift "$((OPTIND - 1))"

if [[ "${1:-}" == "--" ]]; then
    shift
fi

if [[ ! "${jobs}" =~ ^[0-9]+$ ]] || [[ "${jobs}" -lt 1 ]]; then
    echo "error: -j needs a positive integer, got '${jobs}'" >&2
    exit 2
fi

engine="${NOBLEOS_CONTAINER_ENGINE:-}"
if [[ -z "${engine}" ]]; then
    if command -v docker >/dev/null 2>&1; then
        engine="docker"
    elif command -v podman >/dev/null 2>&1; then
        engine="podman"
    else
        echo "error: neither docker nor podman is installed" >&2
        exit 1
    fi
fi

run_args=(
    run --rm
    --user "$(id -u):$(id -g)"
    -e HOME=/tmp
    -e NOBLEOS_JOBS="${jobs}"
    -v "${REPO_ROOT}:/src"
    -w /src
    "${image}"
)

if [[ "$#" -eq 0 ]]; then
    exec "${engine}" "${run_args[@]}" bash -c \
        'set -euo pipefail; cmake --preset amd64-clang-cl; cmake --build --preset amd64-clang-cl -j "${NOBLEOS_JOBS}" --target bootcd'
fi

exec "${engine}" "${run_args[@]}" "$@"
