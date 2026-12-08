#!/usr/bin/env bash
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Fetch and verify the pinned LLVM toolchain for Linux builds
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#

set -euo pipefail

readonly LLVM_VERSION="23.1.7"
readonly ARCHIVE_NAME="LLVM-${LLVM_VERSION}-Linux-X64.tar.xz"
readonly UNPACK_DIR_NAME="LLVM-${LLVM_VERSION}-Linux-X64"
readonly ARCHIVE_URL="https://github.com/llvm/llvm-project/releases/download/llvmorg-${LLVM_VERSION}/${ARCHIVE_NAME}"
readonly ARCHIVE_SHA256="18d3b71c62d87d2593e10fb8043b2c7484f3467fd2628c0055ff4629bfe48d78"

CACHE_DIR="${NOBLEOS_LLVM_CACHE:-$HOME/.cache/nobleos/llvm}"
TOOLCHAIN_DIR="${CACHE_DIR}/${UNPACK_DIR_NAME}"
TOOLCHAIN_BIN="${TOOLCHAIN_DIR}/bin"
ARCHIVE_PATH="${CACHE_DIR}/${ARCHIVE_NAME}"

is_toolchain_complete() {
    local bin_dir="$1"
    local tool
    for tool in clang clang-cl lld-link llvm-lib llvm-rc llvm-mt; do
        if [[ ! -x "${bin_dir}/${tool}" ]]; then
            return 1
        fi
    done
    [[ -d "${TOOLCHAIN_DIR}/include" && -d "${TOOLCHAIN_DIR}/lib" ]]
}

verify_sha256() {
    local file_path="$1"
    local expected="$2"
    printf '%s  %s\n' "${expected}" "${file_path}" | sha256sum -c --status -
}

download_archive() {
    local url="$1"
    local dest="$2"
    local tmp_dest="${dest}.tmp.$$"

    rm -f "${tmp_dest}"
    if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 3 -o "${tmp_dest}" "${url}" >&2
    elif command -v wget >/dev/null 2>&1; then
        wget -O "${tmp_dest}" "${url}" >&2
    else
        echo "error: neither curl nor wget is available to download ${url}" >&2
        exit 1
    fi
    mv -f "${tmp_dest}" "${dest}"
}

if is_toolchain_complete "${TOOLCHAIN_BIN}"; then
    printf '%s\n' "${TOOLCHAIN_BIN}"
    exit 0
fi

mkdir -p "${CACHE_DIR}"

if [[ ! -f "${ARCHIVE_PATH}" ]] || ! verify_sha256 "${ARCHIVE_PATH}" "${ARCHIVE_SHA256}"; then
    download_archive "${ARCHIVE_URL}" "${ARCHIVE_PATH}"
    if ! verify_sha256 "${ARCHIVE_PATH}" "${ARCHIVE_SHA256}"; then
        echo "error: SHA-256 verification failed for ${ARCHIVE_PATH}" >&2
        rm -f "${ARCHIVE_PATH}"
        exit 1
    fi
fi

TMP_UNPACK_DIR="${CACHE_DIR}/.${UNPACK_DIR_NAME}.tmp.$$"
rm -rf "${TMP_UNPACK_DIR}"
mkdir -p "${TMP_UNPACK_DIR}"
trap 'rm -rf "${TMP_UNPACK_DIR}"' EXIT

tar -xJf "${ARCHIVE_PATH}" -C "${TMP_UNPACK_DIR}"
if [[ ! -d "${TMP_UNPACK_DIR}/${UNPACK_DIR_NAME}" ]]; then
    echo "error: expected ${UNPACK_DIR_NAME} inside ${ARCHIVE_PATH}" >&2
    exit 1
fi

rm -rf "${TOOLCHAIN_DIR}"
mv "${TMP_UNPACK_DIR}/${UNPACK_DIR_NAME}" "${TOOLCHAIN_DIR}"
rm -rf "${TMP_UNPACK_DIR}"
trap - EXIT

if ! is_toolchain_complete "${TOOLCHAIN_BIN}"; then
    echo "error: unpacked toolchain at ${TOOLCHAIN_DIR} is incomplete" >&2
    exit 1
fi

printf '%s\n' "${TOOLCHAIN_BIN}"
