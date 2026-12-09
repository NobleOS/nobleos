/*
 * PROJECT:     NobleOS Host Tools
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     Parse SOURCE_DATE_EPOCH for reproducible host tool outputs
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#pragma once

#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <time.h>

/** Parse SOURCE_DATE_EPOCH into *EpochOut; returns non-zero if valid and set. */
static inline int
NobleOsParseSourceDateEpoch(time_t *EpochOut)
{
    const char *Sde = getenv("SOURCE_DATE_EPOCH");
    char *EndPtr = NULL;
    unsigned long long Val;

    if (!Sde || !*Sde)
        return 0;

    errno = 0;
    Val = strtoull(Sde, &EndPtr, 10);
    if (errno != 0 || EndPtr == Sde || *EndPtr != '\0' || Val > (unsigned long long)LONG_MAX)
        return 0;

    *EpochOut = (time_t)Val;
    return 1;
}
