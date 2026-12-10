/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     libFuzzer target for spec2def's .spec parser
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include <stddef.h>
#include <stdio.h>

#if !defined(_WIN32)
#include <unistd.h>
#endif

int
LLVMFuzzerInitialize(
    int *argc,
    char ***argv)
{
    (void)argc;
    (void)argv;
#if !defined(_WIN32)
    /* Parser warnings go to stdout; keep the CTest log usable. */
    freopen("/dev/null", "w", stdout);
#endif
    return 0;
}

int
Spec2DefFuzzOne(
    const char *Data,
    size_t Size);

int
LLVMFuzzerTestOneInput(
    const unsigned char *Data,
    size_t Size)
{
    return Spec2DefFuzzOne((const char *)Data, Size);
}

/* EOF */
