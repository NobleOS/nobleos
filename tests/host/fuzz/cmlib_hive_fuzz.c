/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     libFuzzer target for the cmlib hive reader
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * The raw input first goes through header validation.  It is then copied
 * into a bounded buffer whose header has been made valid, so mutations reach
 * the bin and free-cell parsing instead of always being rejected up front.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if !defined(_WIN32)
#include <unistd.h>
#endif

#include "cmlib.h"

int
LLVMFuzzerInitialize(
    int *argc,
    char ***argv)
{
    (void)argc;
    (void)argv;
#if !defined(_WIN32)
    /* cmlib prints rejected hives with printf; keep the CTest log usable. */
    freopen("/dev/null", "w", stdout);
#endif
    return 0;
}

static BOOLEAN NTAPI
NullFileSetSize(
    PHHIVE RegistryHive,
    ULONG FileType,
    ULONG FileSize,
    ULONG OldFileSize)
{
    UNREFERENCED_PARAMETER(RegistryHive);
    UNREFERENCED_PARAMETER(FileType);
    UNREFERENCED_PARAMETER(FileSize);
    UNREFERENCED_PARAMETER(OldFileSize);
    return TRUE;
}

static BOOLEAN NTAPI
NullFileWrite(
    PHHIVE RegistryHive,
    ULONG FileType,
    PULONG FileOffset,
    PVOID Buffer,
    SIZE_T BufferLength)
{
    UNREFERENCED_PARAMETER(RegistryHive);
    UNREFERENCED_PARAMETER(FileType);
    UNREFERENCED_PARAMETER(FileOffset);
    UNREFERENCED_PARAMETER(Buffer);
    UNREFERENCED_PARAMETER(BufferLength);
    return TRUE;
}

static BOOLEAN NTAPI
NullFileRead(
    PHHIVE RegistryHive,
    ULONG FileType,
    PULONG FileOffset,
    PVOID Buffer,
    SIZE_T BufferLength)
{
    UNREFERENCED_PARAMETER(RegistryHive);
    UNREFERENCED_PARAMETER(FileType);
    UNREFERENCED_PARAMETER(FileOffset);
    UNREFERENCED_PARAMETER(Buffer);
    UNREFERENCED_PARAMETER(BufferLength);
    return TRUE;
}

static BOOLEAN NTAPI
NullFileFlush(
    PHHIVE RegistryHive,
    ULONG FileType,
    PLARGE_INTEGER FileOffset,
    ULONG Length)
{
    UNREFERENCED_PARAMETER(RegistryHive);
    UNREFERENCED_PARAMETER(FileType);
    UNREFERENCED_PARAMETER(FileOffset);
    UNREFERENCED_PARAMETER(Length);
    return TRUE;
}

int
LLVMFuzzerTestOneInput(
    const unsigned char *Data,
    size_t Size)
{
    HBASE_BLOCK RawHeader;
    PHBASE_BLOCK Header;
    unsigned char *Copy;
    size_t Length;
    HHIVE Hive;
    NTSTATUS Status;

    if (Size == 0)
        return 0;

    /* Validate an aligned copy of the header exactly as supplied. */
    memset(&RawHeader, 0, sizeof(RawHeader));
    memcpy(&RawHeader, Data, Size < sizeof(RawHeader) ? Size : sizeof(RawHeader));
    HvpVerifyHiveHeader(&RawHeader, HFILE_TYPE_PRIMARY);

    /* Need a base block and at least one bin worth of input. */
    if (Size <= HBLOCK_SIZE)
        return 0;

    Length = ((Size - HBLOCK_SIZE) / HBLOCK_SIZE) * HBLOCK_SIZE;
    if (Length == 0)
        return 0;

    Copy = malloc(HBLOCK_SIZE + Length);
    if (Copy == NULL)
        return 0;
    memcpy(Copy, Data, HBLOCK_SIZE + Length);

    Header = (PHBASE_BLOCK)Copy;
    Header->Signature = HV_HBLOCK_SIGNATURE;
    Header->Major = HSYS_MAJOR;
    Header->Minor = HSYS_MINOR;
    Header->Type = HFILE_TYPE_PRIMARY;
    Header->Format = HBASE_FORMAT_MEMORY;
    Header->Cluster = 1;
    Header->Length = (ULONG)Length;
    Header->Sequence1 = 1;
    Header->Sequence2 = 1;
    Header->CheckSum = HvpHiveHeaderChecksum(Header);

    Status = HvInitialize(&Hive,
                          HINIT_MEMORY,
                          0,
                          HFILE_TYPE_PRIMARY,
                          Copy,
                          CmpAllocate,
                          CmpFree,
                          NullFileSetSize,
                          NullFileWrite,
                          NullFileRead,
                          NullFileFlush,
                          1,
                          NULL);
    if (NT_SUCCESS(Status))
        HvFree(&Hive);

    free(Copy);
    return 0;
}

/* EOF */
