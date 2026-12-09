#!/usr/bin/env bash
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Delete the LLVM tools the NobleOS build, tests and debugger do not use
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# The pinned LLVM release is a full distribution (12 GB unpacked).  The build
# and the scripts use only a small part of it, so this script reduces it to
# that part before the image layer is committed.  It runs in the same Docker
# build step as fetch-llvm.sh, so the deleted files never reach the image.
#
# Usage: prune-llvm.sh <llvm-dir>
#
# The script fails if a tool it keeps is missing, does not run, or if the
# clang resource directory (headers and runtimes) did not survive.

set -euo pipefail

# Real executables.  Symlinks below point at these.
#   clang-23         clang, clang++, clang-cl and clang-cpp: the C/C++ and ASM
#                    compiler (cmake/toolchains/amd64-clang-cl.cmake) and the
#                    compiler behind the Phase 2 static analyzer.
#   lld              lld-link and ld.lld: the linker.
#   llvm-ar          llvm-lib, llvm-ranlib: archiver.
#   llvm-rc          llvm-windres: resource compiler.
#   llvm-mt          manifest tool.
#   lldb             tools/testing/debug-kernel.sh.
#   llvm-symbolizer  crash symbolisation (docs/debugging.md).
#   clang-tidy       Phase 2 static analysis.
#   clang-format     CODING_STYLE.md formatting and the Phase 2 gate.
#   llvm-profdata    Phase 2 coverage profile merging.
#   llvm-cov         Phase 2 coverage reports.
readonly KEEP_BINARIES=(
    clang-23
    lld
    llvm-ar
    llvm-rc
    llvm-mt
    lldb
    llvm-symbolizer
    clang-tidy
    clang-format
    llvm-profdata
    llvm-cov
)

# Symlinks kept alongside them.  The build resolves compiler, linker and
# archiver by these names; the remaining aliases cost nothing and are the
# conventional entry points for the same binaries.
readonly KEEP_SYMLINKS=(
    clang
    clang++
    clang-cl
    clang-cpp
    lld-link
    ld.lld
    llvm-lib
    llvm-ranlib
    llvm-windres
    llvm-addr2line
)

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

usage() {
    printf 'usage: %s <llvm-dir>\n' "${0##*/}" >&2
    exit 2
}

[[ $# -eq 1 ]] || usage
llvm_dir="$1"
[[ -d "${llvm_dir}" ]] || die "not a directory: ${llvm_dir}"
llvm_dir="$(cd "${llvm_dir}" && pwd)"

bin_dir="${llvm_dir}/bin"
lib_dir="${llvm_dir}/lib"
[[ -d "${bin_dir}" && -d "${lib_dir}" ]] || die "not an LLVM toolchain: ${llvm_dir}"

# Refuse to touch anything that is not the pinned distribution layout.
for required in clang clang-cl lld-link llvm-lib; do
    [[ -e "${bin_dir}/${required}" ]] || die "not an LLVM toolchain: missing ${bin_dir}/${required}"
done

# Everything that must survive the prune must be present before it starts.
for name in "${KEEP_BINARIES[@]}" "${KEEP_SYMLINKS[@]}"; do
    [[ -e "${bin_dir}/${name}" ]] || die "expected kept tool is missing: ${bin_dir}/${name}"
done

declare -A keep_name=()
for name in "${KEEP_BINARIES[@]}" "${KEEP_SYMLINKS[@]}"; do
    keep_name["${name}"]=1
done

# bin/: remove every tool and symlink not on the keep-list.
for entry in "${bin_dir}"/*; do
    [[ -e "${entry}" || -L "${entry}" ]] || continue
    name="${entry##*/}"
    if [[ -z "${keep_name["${name}"]:-}" ]]; then
        rm -f "${entry}"
    fi
done

# lib/: keep the clang resource directory (headers, builtins, sanitizer and
# fuzzer runtimes) and the LLDB shared library.  Everything else, including
# static libraries, is build-tree material the tools do not load at run time.
for entry in "${lib_dir}"/*; do
    [[ -e "${entry}" || -L "${entry}" ]] || continue
    name="${entry##*/}"
    case "${name}" in
        clang|liblldb.so|liblldb.so.*) ;;
        *) rm -rf "${entry}" ;;
    esac
done

# include/, libexec/ and share/ are only useful for compiling against LLVM.
for entry in "${llvm_dir}"/*; do
    name="${entry##*/}"
    case "${name}" in
        bin|lib) ;;
        *) rm -rf "${entry}" ;;
    esac
done

# Every kept tool must still start.  llvm-rc and llvm-mt have no --version, so
# ask them for their help text instead.
verify_tool() {
    local tool="$1"
    shift
    local output
    if ! output="$("${bin_dir}/${tool}" "$@" 2>&1)"; then
        die "kept tool does not run: ${tool} $*: ${output}"
    fi
    [[ -n "${output}" ]] || die "kept tool printed nothing: ${tool} $*"
}

for tool in "${KEEP_BINARIES[@]}"; do
    case "${tool}" in
        # lld dispatches on argv[0] and fails as plain "lld"; the lld-link and
        # ld.lld symlinks below exercise it.  llvm-rc and llvm-mt have no
        # --version option; they are probed with -h at the end.
        lld|llvm-rc|llvm-mt) continue ;;
    esac
    verify_tool "${tool}" --version
done
for tool in "${KEEP_SYMLINKS[@]}"; do
    verify_tool "${tool}" --version
done
verify_tool llvm-rc -h
verify_tool llvm-mt -h

resource_dir="$("${bin_dir}/clang" -print-resource-dir)"
[[ -d "${resource_dir}/include" ]] || die "clang resource headers are missing: ${resource_dir}/include"
[[ -d "${resource_dir}/lib" ]] || die "clang runtimes are missing: ${resource_dir}/lib"

printf 'pruned %s: kept %d tools and the clang resource directory\n' \
    "${llvm_dir}" "$(( ${#KEEP_BINARIES[@]} + ${#KEEP_SYMLINKS[@]} ))"
