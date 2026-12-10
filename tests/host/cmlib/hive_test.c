/*
 * PROJECT:     NobleOS host tests
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     cmlib hive create/read test
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * Creates a hive in memory, allocates and fills a stable cell, writes the
 * hive through the file callbacks, validates the written header, then loads
 * the bytes back as a memory hive and checks the cell contents.  With
 * --emit <file> the written hive is also saved, which is how the fuzz corpus
 * seed is produced.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cmlib.h"

#define HIVE_FILE_CAPACITY (256 * 1024)

typedef struct _TEST_HIVE
{
    HHIVE Hive;
    PUCHAR Data;
    ULONG Size;
    ULONG Capacity;
} TEST_HIVE;

static BOOLEAN NTAPI
MemoryFileSetSize(
    PHHIVE RegistryHive,
    ULONG FileType,
    ULONG FileSize,
    ULONG OldFileSize)
{
    UNREFERENCED_PARAMETER(RegistryHive);
    UNREFERENCED_PARAMETER(FileType);
    UNREFERENCED_PARAMETER(OldFileSize);
    UNREFERENCED_PARAMETER(FileSize);
    return TRUE;
}

static BOOLEAN NTAPI
MemoryFileWrite(
    PHHIVE RegistryHive,
    ULONG FileType,
    PULONG FileOffset,
    PVOID Buffer,
    SIZE_T BufferLength)
{
    TEST_HIVE *TestHive = (TEST_HIVE *)RegistryHive;

    UNREFERENCED_PARAMETER(FileType);

    if (*FileOffset > TestHive->Capacity ||
        BufferLength > TestHive->Capacity - *FileOffset)
    {
        return FALSE;
    }

    memcpy(TestHive->Data + *FileOffset, Buffer, BufferLength);
    if (*FileOffset + BufferLength > TestHive->Size)
        TestHive->Size = *FileOffset + (ULONG)BufferLength;
    return TRUE;
}

static BOOLEAN NTAPI
MemoryFileRead(
    PHHIVE RegistryHive,
    ULONG FileType,
    PULONG FileOffset,
    PVOID Buffer,
    SIZE_T BufferLength)
{
    TEST_HIVE *TestHive = (TEST_HIVE *)RegistryHive;

    UNREFERENCED_PARAMETER(FileType);

    if (*FileOffset > TestHive->Size ||
        BufferLength > TestHive->Size - *FileOffset)
    {
        return FALSE;
    }

    memcpy(Buffer, TestHive->Data + *FileOffset, BufferLength);
    return TRUE;
}

static BOOLEAN NTAPI
MemoryFileFlush(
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

static NTSTATUS
OpenTestHive(
    TEST_HIVE *TestHive,
    ULONG OperationType,
    PVOID HiveData)
{
    memset(TestHive, 0, sizeof(*TestHive));
    TestHive->Capacity = HIVE_FILE_CAPACITY;
    TestHive->Data = malloc(TestHive->Capacity);
    if (TestHive->Data == NULL)
        return STATUS_NO_MEMORY;

    return HvInitialize(&TestHive->Hive,
                        OperationType,
                        0,
                        HFILE_TYPE_PRIMARY,
                        HiveData,
                        CmpAllocate,
                        CmpFree,
                        MemoryFileSetSize,
                        MemoryFileWrite,
                        MemoryFileRead,
                        MemoryFileFlush,
                        1,
                        NULL);
}

static void
CloseTestHive(
    TEST_HIVE *TestHive)
{
    HvFree(&TestHive->Hive);
    free(TestHive->Data);
    TestHive->Data = NULL;
}

int
main(
    int argc,
    char *argv[])
{
    static const UCHAR Pattern[] =
        "cmlib host hive test payload \x01\x02\x03\x04";
    TEST_HIVE Created, Loaded;
    HCELL_INDEX Cell;
    PVOID CellData;
    NTSTATUS Status;
    const char *EmitPath = NULL;
    int i;

    for (i = 1; i < argc; i++)
    {
        if (strcmp(argv[i], "--emit") == 0 && i + 1 < argc)
        {
            EmitPath = argv[++i];
        }
        else
        {
            fprintf(stderr, "usage: %s [--emit <hive file>]\n", argv[0]);
            return 2;
        }
    }

    /* Create a hive and put one allocated cell in it. */
    Status = OpenTestHive(&Created, HINIT_CREATE, NULL);
    if (!NT_SUCCESS(Status))
    {
        fprintf(stderr, "HvInitialize(HINIT_CREATE) failed: 0x%08x\n", Status);
        return 1;
    }

    Cell = HvAllocateCell(&Created.Hive, sizeof(Pattern), Stable, HCELL_NIL);
    if (Cell == HCELL_NIL)
    {
        fprintf(stderr, "HvAllocateCell failed\n");
        CloseTestHive(&Created);
        return 1;
    }

    CellData = HvGetCell(&Created.Hive, Cell);
    if (CellData == NULL)
    {
        fprintf(stderr, "HvGetCell failed on the created hive\n");
        CloseTestHive(&Created);
        return 1;
    }
    memcpy(CellData, Pattern, sizeof(Pattern));
    Created.Hive.BaseBlock->RootCell = Cell;

    if (!HvWriteHive(&Created.Hive))
    {
        fprintf(stderr, "HvWriteHive failed\n");
        CloseTestHive(&Created);
        return 1;
    }

    if (Created.Size != sizeof(HBASE_BLOCK) + Created.Hive.BaseBlock->Length)
    {
        fprintf(stderr, "written hive is %lu bytes, header says %lu\n",
                (unsigned long)Created.Size,
                (unsigned long)(sizeof(HBASE_BLOCK) + Created.Hive.BaseBlock->Length));
        CloseTestHive(&Created);
        return 1;
    }

    if (!HvpVerifyHiveHeader((PHBASE_BLOCK)Created.Data, HFILE_TYPE_PRIMARY))
    {
        fprintf(stderr, "the written hive header does not verify\n");
        CloseTestHive(&Created);
        return 1;
    }

    if (EmitPath != NULL)
    {
        FILE *File = fopen(EmitPath, "wb");
        if (File == NULL ||
            fwrite(Created.Data, 1, Created.Size, File) != Created.Size)
        {
            fprintf(stderr, "could not write %s\n", EmitPath);
            if (File != NULL)
                fclose(File);
            CloseTestHive(&Created);
            return 1;
        }
        fclose(File);
    }

    /* Load the bytes back and read the cell out of the new hive. */
    Status = OpenTestHive(&Loaded, HINIT_MEMORY, Created.Data);
    if (!NT_SUCCESS(Status))
    {
        fprintf(stderr, "HvInitialize(HINIT_MEMORY) failed: 0x%08x\n", Status);
        CloseTestHive(&Created);
        return 1;
    }

    CellData = HvGetCell(&Loaded.Hive, Cell);
    if (CellData == NULL)
    {
        fprintf(stderr, "HvGetCell failed on the loaded hive\n");
        CloseTestHive(&Loaded);
        CloseTestHive(&Created);
        return 1;
    }

    if (memcmp(CellData, Pattern, sizeof(Pattern)) != 0)
    {
        fprintf(stderr, "cell contents changed across write/read\n");
        CloseTestHive(&Loaded);
        CloseTestHive(&Created);
        return 1;
    }

    if (HvGetCellSize(&Loaded.Hive, CellData) < sizeof(Pattern))
    {
        fprintf(stderr, "unexpected cell size %ld\n",
                (long)HvGetCellSize(&Loaded.Hive, CellData));
        CloseTestHive(&Loaded);
        CloseTestHive(&Created);
        return 1;
    }

    CloseTestHive(&Loaded);
    CloseTestHive(&Created);

    printf("cmlib hive create/read: ok\n");
    return 0;
}

/* EOF */
