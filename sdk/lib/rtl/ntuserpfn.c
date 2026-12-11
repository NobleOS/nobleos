/*
 * PROJECT:     ReactOS runtime library
 * LICENSE:     MIT (https://spdx.org/licenses/MIT)
 * PURPOSE:     NtUser PFN registration
 * COPYRIGHT:   Copyright 2026 Timo Kreuzer <timo.kreuzer@reactos.org>
 */

#include <rtl.h>
#include <ndk/rtlfuncs.h>

#define NDEBUG
#include <debug.h>

typedef struct _NTUSER_PFN
{
    PVOID WndProcsA[RTLP_NUMBER_OF_NTUSER_WNDPROCS];
    PVOID WndProcsW[RTLP_NUMBER_OF_NTUSER_WNDPROCS];
    PVOID WorkerProcs[RTLP_NUMBER_OF_NTUSER_WORKERPROCS];
} NTUSER_PFN, *PNTUSER_PFN;

/* The dispatch thunks in ntuserdisp.s jump through this table. It lives in a
 * section of its own, so it has a page of its own: RtlInitializeNtUserPfn
 * fills it once and then makes that page read-only. The object must not be
 * const, and its section must be writable at compile time: the compiler
 * treats a const object, or one in a read-only section, as constant and
 * drops the stores that fill it. */
#pragma section(".ntupfn", read, write)
__declspec(allocate(".ntupfn")) NTUSER_PFN RtlpNtUserPfns = { 0 };

extern const NTUSER_PFN NtDllUserStubs;

static BOOLEAN NtUserPfnsInitialized;

NTSTATUS
NTAPI
RtlInitializeNtUserPfn(
    _In_reads_bytes_(SizeOfWndProcsA) LPCVOID WndProcsA,
    _In_ SIZE_T SizeOfWndProcsA,
    _In_reads_bytes_(SizeOfWndProcsW) LPCVOID WndProcsW,
    _In_ SIZE_T SizeOfWndProcsW,
    _In_reads_bytes_(SizeOfWorkerProcs) LPCVOID WorkerProcs,
    _In_ SIZE_T SizeOfWorkerProcs)
{
    ULONG OldProtect;
    PVOID BaseAddress;
    SIZE_T RegionSize;
    NTSTATUS Status;

    /* Validate parameters */
    if ((SizeOfWndProcsA != sizeof(RtlpNtUserPfns.WndProcsA)) ||
        (SizeOfWndProcsW != sizeof(RtlpNtUserPfns.WndProcsW)) ||
        (SizeOfWorkerProcs != sizeof(RtlpNtUserPfns.WorkerProcs)))
    {
        return STATUS_INVALID_PARAMETER;
    }

    /* Check if already initialized */
    if (NtUserPfnsInitialized != FALSE)
    {
        return STATUS_INVALID_PARAMETER;
    }

    RtlCopyMemory(RtlpNtUserPfns.WndProcsA, WndProcsA, SizeOfWndProcsA);
    RtlCopyMemory(RtlpNtUserPfns.WndProcsW, WndProcsW, SizeOfWndProcsW);
    RtlCopyMemory(RtlpNtUserPfns.WorkerProcs, WorkerProcs, SizeOfWorkerProcs);

    /* The table holds code pointers: keep it read-only from now on */
    BaseAddress = &RtlpNtUserPfns;
    RegionSize = sizeof(RtlpNtUserPfns);
    Status = NtProtectVirtualMemory(NtCurrentProcess(),
                                    &BaseAddress,
                                    &RegionSize,
                                    PAGE_READONLY,
                                    &OldProtect);
    if (!NT_SUCCESS(Status))
    {
        return Status;
    }

    NtUserPfnsInitialized = TRUE;

    return STATUS_SUCCESS;
}


NTSTATUS
NTAPI
RtlRetrieveNtUserPfn(
    _Outptr_ const VOID** NtdllWndProcsA,
    _Outptr_ const VOID** NtdllWndProcsW,
    _Outptr_ const VOID** NtdllWorkerProcs)
{
    if (NtUserPfnsInitialized == FALSE)
    {
        return STATUS_INVALID_PARAMETER;
    }

    *NtdllWndProcsA = NtDllUserStubs.WndProcsA;
    *NtdllWndProcsW = NtDllUserStubs.WndProcsW;
    *NtdllWorkerProcs = NtDllUserStubs.WorkerProcs;

    return STATUS_SUCCESS;
}
