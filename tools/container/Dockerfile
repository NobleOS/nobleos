# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Container image holding the pinned Linux build toolchain
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# Base image digest for library/ubuntu:26.04, linux/amd64 manifest.
# Looked up 2026-12-09 with:
#   TOKEN=$(curl -fsSL "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/ubuntu:pull" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
#   curl -fsSL -H "Authorization: Bearer ${TOKEN}" \
#       -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json' \
#       "https://registry-1.docker.io/v2/library/ubuntu/manifests/26.04" \
#     | python3 -c 'import json,sys; [print(m["digest"]) for m in json.load(sys.stdin)["manifests"] if m["platform"]["os"] == "linux" and m["platform"]["architecture"] == "amd64"]'
#
# 26.04 rather than 24.04: the pinned LLVM 23.1.7 release's lldb links
# libpython3.14.so.1.0, and only 26.04 ships Python 3.14.  lldb is part of the
# image for the kernel debugger, so the base must be able to load it.
FROM ubuntu:26.04@sha256:59ece4bf6b7ecc5850550e13c2703fd252715fa4b0108bddb402651f68274c4c

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# CMake: CMakeLists.txt requires 3.17.0 and Ubuntu 26.04 ships 4.2.3, so the
# distribution package is new enough; no pinned CMake tarball is needed.
#
# Extra packages beyond the requested list:
#   gcc, g++, libc6-dev
#       sdk/cmake/host-tools.cmake compiles the host tools with the native
#       compiler on Linux hosts (only Windows hosts reuse clang-cl), and
#       --no-install-recommends would otherwise drop gcc's libc6-dev
#       recommendation, leaving no libc headers to compile against.
#   python3-pil
#       tools/testing/qemu-boot.py detects the desktop from screenshots for
#       builds without DBG serial markers (Release, RelWithDebInfo).
#   libpython3.14, libncurses6
#       The pinned LLVM release's lldb links libpython3.14.so.1.0 and the
#       ncurses form, panel and terminal libraries; --no-install-recommends
#       omits both (python3 does not pull the shared Python library).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        cmake \
        ninja-build \
        bison \
        flex \
        python3 \
        git \
        curl \
        ca-certificates \
        xz-utils \
        zstd \
        binutils-mingw-w64-x86-64 \
        ccache \
        qemu-system-x86 \
        ovmf \
        gcc \
        g++ \
        libc6-dev \
        libpython3.14 \
        libncurses6 \
        python3-pil \
    && rm -rf /var/lib/apt/lists/*

# fetch-llvm.sh verifies the pinned archive's SHA-256 and unpacks it under
# NOBLEOS_LLVM_CACHE, which cmake/toolchains/amd64-clang-cl.cmake reads.
# prune-llvm.sh then deletes the tools the build, tests and debugger do not
# use; it runs in this layer too, so the deleted files never reach the image.
# The archive is deleted here as well.
COPY tools/toolchain/fetch-llvm.sh /usr/local/bin/fetch-llvm.sh
COPY tools/container/prune-llvm.sh /usr/local/bin/prune-llvm.sh
ENV NOBLEOS_LLVM_CACHE=/opt/nobleos/llvm
ENV PATH=/opt/nobleos/llvm/LLVM-23.1.7-Linux-X64/bin:${PATH}
RUN fetch-llvm.sh >/dev/null \
    && prune-llvm.sh "${NOBLEOS_LLVM_CACHE}/LLVM-23.1.7-Linux-X64" \
    && rm -f "${NOBLEOS_LLVM_CACHE}"/*.tar.xz \
    && test -x "${NOBLEOS_LLVM_CACHE}/LLVM-23.1.7-Linux-X64/bin/clang-cl"

# Unprivileged build user.  build.sh and the devcontainer run as uid 1000 so
# files written into the mounted checkout stay owned by the invoking user on
# hosts where that uid matches.
# ubuntu:26.04 ships an "ubuntu" user with uid 1000; remove it first.
RUN userdel --remove ubuntu \
    && useradd --create-home --uid 1000 --user-group --shell /bin/bash builder \
    && mkdir -p /src \
    && chown builder:builder /src

WORKDIR /src
USER builder

LABEL org.opencontainers.image.source="https://github.com/NobleOS/nobleos" \
      org.opencontainers.image.description="NobleOS Linux build toolchain: LLVM 23.1.7, clang-cl, LLD, CMake, Ninja, mingw-w64 binutils, QEMU and OVMF"

CMD ["/bin/bash"]
