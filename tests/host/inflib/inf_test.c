/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     inflib INF parser test
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * Parses a buffered INF file and checks sections, keys, string, integer and
 * comma-separated fields.
 */

#include <stdio.h>
#include <string.h>

#include "inflib.h"
#include "infhost.h"

static const char TestInf[] =
    "; a comment\r\n"
    "[Version]\r\n"
    "Signature=\"$Windows NT$\"\r\n"
    "Class=Test\r\n"
    "\r\n"
    "[Section]\r\n"
    "String=Value\r\n"
    "Number=42\r\n"
    "Hex=0x2A\r\n"
    "List=a,b,c\r\n"
    "Empty=\r\n";

static int
EqualsAscii(
    const WCHAR *Wide,
    const char *Ascii)
{
    while (*Ascii != 0)
    {
        if (*Wide++ != (WCHAR)(unsigned char)*Ascii++)
            return 0;
    }
    return *Wide == 0;
}

#define CHECK(condition, message) \
    do { \
        if (!(condition)) \
        { \
            fprintf(stderr, "FAIL: %s\n", message); \
            goto Fail; \
        } \
    } while (0)

int
main(void)
{
    HINF Inf = NULL;
    PINFCONTEXT Context = NULL;
    ULONG ErrorLine = 0;
    ULONG RequiredSize = 0;
    WCHAR Buffer[128];
    WCHAR *Field;
    INT Integer;
    LONG LineCount;

    if (InfHostOpenBufferedFile(&Inf,
                                (void *)TestInf,
                                sizeof(TestInf) - 1,
                                0x0409, /* MAKELANGID(LANG_ENGLISH, SUBLANG_ENGLISH_US) */
                                &ErrorLine) != 0)
    {
        fprintf(stderr, "FAIL: could not parse the INF buffer (line %lu)\n",
                (unsigned long)ErrorLine);
        return 1;
    }

    /* Section and key lookup. */
    CHECK(InfHostFindFirstLine(Inf, L"Section", L"String", &Context) == 0,
          "String key not found");
    CHECK(InfHostGetFieldCount(Context) == 1, "String has more than one field");
    CHECK(InfHostGetStringField(Context, 1, Buffer, sizeof(Buffer), &RequiredSize) == 0,
          "could not read the String field");
    CHECK(EqualsAscii(Buffer, "Value"), "String field has the wrong value");
    InfHostFreeContext(Context);
    Context = NULL;

    /* Integer fields, decimal and hexadecimal. */
    CHECK(InfHostFindFirstLine(Inf, L"Section", L"Number", &Context) == 0,
          "Number key not found");
    CHECK(InfHostGetIntField(Context, 1, &Integer) == 0, "Number is not an integer");
    CHECK(Integer == 42, "Number is not 42");
    InfHostFreeContext(Context);
    Context = NULL;

    CHECK(InfHostFindFirstLine(Inf, L"Section", L"Hex", &Context) == 0,
          "Hex key not found");
    CHECK(InfHostGetIntField(Context, 1, &Integer) == 0, "Hex is not an integer");
    CHECK(Integer == 42, "Hex is not 42");
    InfHostFreeContext(Context);
    Context = NULL;

    /* Comma-separated fields. */
    CHECK(InfHostFindFirstLine(Inf, L"Section", L"List", &Context) == 0,
          "List key not found");
    CHECK(InfHostGetFieldCount(Context) == 3, "List does not have three fields");
    CHECK(InfHostGetDataField(Context, 2, &Field) == 0, "List field 2 is missing");
    CHECK(EqualsAscii(Field, "b"), "List field 2 is not b");
    InfHostFreeContext(Context);
    Context = NULL;

    /* A key without a value parses, but has no data field. */
    CHECK(InfHostFindFirstLine(Inf, L"Section", L"Empty", &Context) == 0,
          "Empty key not found");
    CHECK(InfHostGetData(Context, NULL, &Field) == 0,
          "Empty key has no data");
    CHECK(Field == NULL || EqualsAscii(Field, ""),
          "Empty key has a value");
    InfHostFreeContext(Context);
    Context = NULL;

    LineCount = InfHostGetLineCount(Inf, L"Section");
    CHECK(LineCount == 5, "wrong line count for Section");

    /* Missing sections and keys are reported as errors. */
    CHECK(InfHostFindFirstLine(Inf, L"Missing", NULL, &Context) != 0,
          "a missing section was found");
    CHECK(InfHostFindFirstLine(Inf, L"Section", L"Missing", &Context) != 0,
          "a missing key was found");

    InfHostCloseFile(Inf);
    printf("inflib INF parse: ok\n");
    return 0;

Fail:
    if (Context != NULL)
        InfHostFreeContext(Context);
    if (Inf != NULL)
        InfHostCloseFile(Inf);
    return 1;
}

/* EOF */
