/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     libFuzzer target for the inflib INF parser
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include <stdio.h>

#if !defined(_WIN32)
#include <unistd.h>
#endif

#include "inflib.h"
#include "infhost.h"

int
LLVMFuzzerInitialize(
    int *argc,
    char ***argv)
{
    (void)argc;
    (void)argv;
#if !defined(_WIN32)
    /* The parser prints rejected INF files; keep the CTest log usable. */
    freopen("/dev/null", "w", stdout);
#endif
    return 0;
}

int
LLVMFuzzerTestOneInput(
    const unsigned char *Data,
    size_t Size)
{
    HINF Inf = NULL;
    PINFCONTEXT Context;
    ULONG ErrorLine = 0;
    LANGID LanguageId = 0x0409; /* MAKELANGID(LANG_ENGLISH, SUBLANG_ENGLISH_US) */

    /* Keep a single input from asking for unbounded work. */
    if (Size == 0 || Size > (1 * 1024 * 1024))
        return 0;

    if (InfHostOpenBufferedFile(&Inf,
                                (void *)Data,
                                (ULONG)Size,
                                LanguageId,
                                &ErrorLine) != 0)
    {
        return 0;
    }

    /* Look up a few sections and lines the parser should have built. */
    Context = NULL;
    if (InfHostFindFirstLine(Inf, L"Version", NULL, &Context) == 0)
    {
        INT Value;
        (void)InfHostGetIntField(Context, 1, &Value);
        InfHostFreeContext(Context);
    }

    Context = NULL;
    if (InfHostFindFirstLine(Inf, L"Strings", NULL, &Context) == 0)
    {
        WCHAR Buffer[64];
        ULONG RequiredSize;
        (void)InfHostGetStringField(Context, 1, Buffer, sizeof(Buffer), &RequiredSize);
        InfHostFreeContext(Context);
    }

    (void)InfHostGetLineCount(Inf, L"Version");
    InfHostCloseFile(Inf);
    return 0;
}

/* EOF */
