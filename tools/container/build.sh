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

The container's memory is capped at $NOBLEOS_MEMORY (default 10g; "0"
disables the cap), so a build that runs out of memory is killed inside its
own container instead of putting the rest of the machine under pressure.
Swap is not added on top of the cap.

Compiler output is cached with ccache in $NOBLEOS_CCACHE_DIR (default
~/.cache/nobleos-ccache), shared by every checkout and worktree, so building
a second worktree reuses the objects of the first.  Set NOBLEOS_CCACHE_DIR
to an empty string to build without ccache.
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

memory="${NOBLEOS_MEMORY-10g}"
ccache_dir="${NOBLEOS_CCACHE_DIR-${HOME}/.cache/nobleos-ccache}"

run_args=(
    run --rm
    --user "$(id -u):$(id -g)"
    -e HOME=/tmp
    -e NOBLEOS_JOBS="${jobs}"
    -v "${REPO_ROOT}:/src"
    -w /src
)
if [[ -n "${memory}" && "${memory}" != "0" ]]; then
    run_args+=(--memory "${memory}" --memory-swap "${memory}")
fi
configure_args=""
if [[ -n "${ccache_dir}" ]]; then
    mkdir -p "${ccache_dir}"
    # Same settings as CI (.github/workflows/build.yml): ccache needs PCH
    # timestamps off and these sloppiness options to hit with Clang PCHs.
    run_args+=(
        -v "${ccache_dir}:/ccache"
        -e CCACHE_DIR=/ccache
        -e CCACHE_SLOPPINESS=pch_defines,time_macros,file_stat_matches,include_file_ctime,include_file_mtime
        -e CCACHE_COMPRESS=true
        -e CCACHE_MAXSIZE=30G
    )
    configure_args='-DCMAKE_C_COMPILER_LAUNCHER=/src/tools/container/ccache-launch.sh -DCMAKE_CXX_COMPILER_LAUNCHER=/src/tools/container/ccache-launch.sh "-DCMAKE_C_FLAGS=/clang:-Xclang /clang:-fno-pch-timestamp" "-DCMAKE_CXX_FLAGS=/clang:-Xclang /clang:-fno-pch-timestamp"'
fi
run_args+=(-e NOBLEOS_CONFIGURE_ARGS="${configure_args}" "${image}")

if [[ "$#" -eq 0 ]]; then
    exec "${engine}" "${run_args[@]}" bash -c \
        'set -euo pipefail; eval "cmake --preset amd64-clang-cl ${NOBLEOS_CONFIGURE_ARGS}"; cmake --build --preset amd64-clang-cl -j "${NOBLEOS_JOBS}" --target bootcd'
fi

exec "${engine}" "${run_args[@]}" "$@"
