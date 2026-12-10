#!/bin/sh
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Compiler launcher that uses ccache for everything except PCH creation
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
# ccache can return an old precompiled header when a header changes only in
# macros the PCH source doesn't use: the preprocessed output is the same, so
# ccache reports a hit. Clang records each header's size in the PCH and then
# rejects it ("has been modified since the precompiled header was built").
# Creating a PCH (/Yc) is one compile per target, so it always runs directly.

for arg in "$@"; do
    case "${arg}" in
        /Yc* | -Yc*) exec "$@" ;;
    esac
done
exec ccache "$@"
