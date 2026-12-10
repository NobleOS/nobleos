/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     Allocator callbacks cmlib expects from its host user
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include <stdlib.h>

#include "cmlib.h"

PVOID
NTAPI
CmpAllocate(
    IN SIZE_T Size,
    IN BOOLEAN Paged,
    IN ULONG Tag)
{
    UNREFERENCED_PARAMETER(Paged);
    UNREFERENCED_PARAMETER(Tag);
    return malloc(Size);
}

VOID
NTAPI
CmpFree(
    IN PVOID Ptr,
    IN ULONG Quota)
{
    UNREFERENCED_PARAMETER(Quota);
    free(Ptr);
}

/* EOF */
