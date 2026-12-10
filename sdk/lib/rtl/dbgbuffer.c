/*
 * PROJECT:     ReactOS system libraries
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Allocation and querying of RTL_DEBUG_INFORMATION buffers
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * This is a clean-room implementation written from the exported interface
 * in dll/ntdll/def/ntdll.spec, the public RTL_DEBUG_INFORMATION layout in
 * the NDK, the behaviour relied upon by the kernel32 toolhelp callers and
 * the rostests API tests, and the observed behaviour of the documented
 * Windows APIs.  No prior implementation of this file was consulted.
 *
 * The buffer itself lives at the base of a pagefile-backed section, so the
 * same data can be shared with the process being queried.  For a query of
 * another process the section is mapped into that process and a thread is
 * started there, which fills the shared buffer from within the target.
 */

/* INCLUDES *****************************************************************/

#include <rtl.h>

#define NDEBUG
#include <debug.h>

/* PRIVATE TYPES ************************************************************/

/* RtlQueryProcessHeapInformation is implemented in heap.c, and is declared
 * there in terms of the legacy DEBUG_BUFFER type; the layout is compatible
 * with RTL_DEBUG_INFORMATION. */
struct _DEBUG_BUFFER;

/* FUNCTIONS IMPORTED FROM THE RTL LIBRARY OR THE NT DLL ********************/

NTSTATUS
NTAPI
RtlQueryProcessHeapInformation(IN struct _DEBUG_BUFFER *DebugBuffer);

NTSTATUS
NTAPI
RtlQueryProcessBackTraceInformation(IN OUT PRTL_DEBUG_INFORMATION DebugBuffer);

NTSTATUS
NTAPI
RtlQueryProcessLockInformation(IN OUT PRTL_DEBUG_INFORMATION DebugBuffer);

/* PRIVATE HELPERS **********************************************************/

/*
 * The debug buffer is used from two different views: the view of the calling
 * process (ViewBaseClient) and, for a query of another process, the view of
 * the target process (ViewBaseTarget).  Data pointers stored in the header
 * are always expressed in terms of the client view so that the caller can
 * dereference them directly.
 */

static PVOID
RtlpDebugBufferClientPointer(IN PRTL_DEBUG_INFORMATION Buffer,
                             IN PVOID CurrentPointer)
{
    /* Convert an address in the view the current process has mapped to the
     * equivalent address in the client view. */
    return (PVOID)((ULONG_PTR)CurrentPointer -
                   ((ULONG_PTR)Buffer - (ULONG_PTR)Buffer->ViewBaseClient));
}

/*
 * Reserve room for Size additional bytes in the data area of the buffer and
 * return a pointer to them.  The caller passes the header address as seen in
 * its own view; the returned pointer is valid in that same view.
 */
PVOID
NTAPI
RtlpDebugBufferCommit(IN OUT PRTL_DEBUG_INFORMATION Buffer,
                      IN SIZE_T Size)
{
    SIZE_T Offset, NewOffset, CommitOffset, CommitSize;
    PVOID CommitBase;
    NTSTATUS Status;

    /* Pad the new allocation so that it is naturally aligned */
    Offset = ROUND_UP(Buffer->OffsetFree, sizeof(ULONG_PTR));

    /* Refuse to overflow the section */
    if ((Offset > Buffer->ViewSize) || (Size > Buffer->ViewSize - Offset))
        return NULL;

    NewOffset = Offset + Size;

    /* Commit the pages that back the new allocation */
    CommitOffset = ROUND_DOWN(Offset, PAGE_SIZE);
    CommitSize = ROUND_UP(NewOffset, PAGE_SIZE) - CommitOffset;
    if (CommitSize != 0)
    {
        CommitBase = (PVOID)((ULONG_PTR)Buffer + CommitOffset);
        Status = NtAllocateVirtualMemory(NtCurrentProcess(),
                                         &CommitBase,
                                         0,
                                         &CommitSize,
                                         MEM_COMMIT,
                                         PAGE_READWRITE);
        if (!NT_SUCCESS(Status))
            return NULL;
    }

    Buffer->OffsetFree = NewOffset;
    if (Buffer->CommitSize < ROUND_UP(NewOffset, PAGE_SIZE))
        Buffer->CommitSize = ROUND_UP(NewOffset, PAGE_SIZE);

    return (PVOID)((ULONG_PTR)Buffer + Offset);
}

/*
 * Fill the shared buffer with the requested classes of information.  This
 * runs either in the calling process (self query) or in a thread created in
 * the target process, so every address is relative to Buffer.
 */
static NTSTATUS
RtlpQueryProcessDebugInformationWorker(IN PRTL_DEBUG_INFORMATION Buffer)
{
    ULONG Mask = Buffer->Flags;
    ULONG RequiredSize;
    PVOID Ptr;
    NTSTATUS Status;

    Buffer->Modules = NULL;
    Buffer->BackTraces = NULL;
    Buffer->Heaps = NULL;
    Buffer->Locks = NULL;

    if (Mask & RTL_DEBUG_QUERY_MODULES)
    {
        /* Ask the loader how much room the module list needs */
        RequiredSize = 0;
        Status = LdrQueryProcessModuleInformation(NULL, 0, &RequiredSize);
        if ((Status != STATUS_INFO_LENGTH_MISMATCH) && !NT_SUCCESS(Status))
            return Status;

        Ptr = RtlpDebugBufferCommit(Buffer, RequiredSize);
        if (Ptr == NULL)
            return STATUS_BUFFER_TOO_SMALL;

        Status = LdrQueryProcessModuleInformation(Ptr, RequiredSize, &RequiredSize);
        if (!NT_SUCCESS(Status))
            return Status;

        Buffer->Modules = RtlpDebugBufferClientPointer(Buffer, Ptr);
    }

    if (Mask & RTL_DEBUG_QUERY_BACKTRACES)
    {
        Status = RtlQueryProcessBackTraceInformation(Buffer);
        if (!NT_SUCCESS(Status))
            return Status;
    }

    if (Mask & (RTL_DEBUG_QUERY_HEAPS | RTL_DEBUG_QUERY_HEAP_TAGS | RTL_DEBUG_QUERY_HEAP_BLOCKS))
    {
        Status = RtlQueryProcessHeapInformation((struct _DEBUG_BUFFER *)Buffer);
        if (!NT_SUCCESS(Status))
            return Status;
    }

    if (Mask & RTL_DEBUG_QUERY_LOCKS)
    {
        Status = RtlQueryProcessLockInformation(Buffer);
        if (!NT_SUCCESS(Status))
            return Status;
    }

    return STATUS_SUCCESS;
}

/*
 * Entry point of the thread created in the target process.  The parameter is
 * the address at which the target has the debug buffer section mapped.
 */
static ULONG
NTAPI
RtlpQueryProcessDebugInformationRemote(IN PVOID Parameter)
{
    PRTL_DEBUG_INFORMATION Buffer = Parameter;
    NTSTATUS Status;

    Status = RtlpQueryProcessDebugInformationWorker(Buffer);

    /* Threads started by RtlCreateUserThread have no return thunk */
    RtlExitUserThread(Status);
    return (ULONG)Status;
}

/* PUBLIC FUNCTIONS *********************************************************/

/*
 * @implemented
 */
PRTL_DEBUG_INFORMATION
NTAPI
RtlCreateQueryDebugBuffer(IN ULONG Size,
                          IN BOOLEAN EventPair)
{
    PRTL_DEBUG_INFORMATION Buffer;
    HANDLE SectionHandle = NULL;
    HANDLE EventPairHandle = NULL;
    LARGE_INTEGER MaximumSize;
    LARGE_INTEGER SectionOffset;
    SIZE_T ViewSize;
    PVOID ViewBase = NULL;
    NTSTATUS Status;

    /* The default buffer is four megabytes; explicit sizes are rounded up to
     * a page.  Anything that cannot be expressed as a positive 32-bit size is
     * rejected, matching the behaviour of the Windows routine. */
    ViewSize = (Size == 0) ? 0x400000 : ROUND_UP((SIZE_T)Size, PAGE_SIZE);
    if (ViewSize > MAXLONG)
        return NULL;

    MaximumSize.QuadPart = ViewSize;

    Status = NtCreateSection(&SectionHandle,
                             SECTION_ALL_ACCESS,
                             NULL,
                             &MaximumSize,
                             PAGE_READWRITE,
                             SEC_COMMIT,
                             NULL);
    if (!NT_SUCCESS(Status))
        return NULL;

    SectionOffset.QuadPart = 0;
    ViewSize = 0;
    Status = NtMapViewOfSection(SectionHandle,
                                NtCurrentProcess(),
                                &ViewBase,
                                0,
                                0,
                                &SectionOffset,
                                &ViewSize,
                                ViewUnmap,
                                0,
                                PAGE_READWRITE);
    if (!NT_SUCCESS(Status))
    {
        NtClose(SectionHandle);
        return NULL;
    }

    if (EventPair)
    {
        Status = NtCreateEventPair(&EventPairHandle,
                                   EVENT_PAIR_ALL_ACCESS,
                                   NULL);
        if (!NT_SUCCESS(Status))
        {
            NtUnmapViewOfSection(NtCurrentProcess(), ViewBase);
            NtClose(SectionHandle);
            return NULL;
        }
    }

    /* The header occupies the beginning of the shared section */
    Buffer = ViewBase;
    RtlZeroMemory(Buffer, sizeof(*Buffer));
    Buffer->SectionHandleClient = SectionHandle;
    Buffer->ViewBaseClient = Buffer;
    Buffer->EventPairClient = EventPairHandle;
    Buffer->OffsetFree = sizeof(*Buffer);
    Buffer->CommitSize = PAGE_SIZE;
    Buffer->ViewSize = ViewSize;
    Buffer->ProcessHeap = RtlGetProcessHeap();

    return Buffer;
}

/*
 * @implemented
 */
NTSTATUS
NTAPI
RtlDestroyQueryDebugBuffer(IN PRTL_DEBUG_INFORMATION DebugBuffer)
{
    HANDLE SectionHandle;
    HANDLE EventPairHandle;
    PVOID ViewBase;

    if (DebugBuffer == NULL)
        return STATUS_INVALID_PARAMETER;

    /* Save everything before the view goes away */
    SectionHandle = DebugBuffer->SectionHandleClient;
    EventPairHandle = DebugBuffer->EventPairClient;
    ViewBase = DebugBuffer->ViewBaseClient;

    if (DebugBuffer->TargetThreadHandle != NULL)
        NtClose(DebugBuffer->TargetThreadHandle);
    if (DebugBuffer->TargetProcessHandle != NULL)
        NtClose(DebugBuffer->TargetProcessHandle);

    if (ViewBase != NULL)
        NtUnmapViewOfSection(NtCurrentProcess(), ViewBase);

    if (EventPairHandle != NULL)
        NtClose(EventPairHandle);

    if (SectionHandle != NULL)
        NtClose(SectionHandle);

    return STATUS_SUCCESS;
}

/*
 * @implemented
 */
NTSTATUS
NTAPI
RtlQueryProcessDebugInformation(IN ULONG ProcessId,
                                IN ULONG DebugInfoClassMask,
                                IN OUT PRTL_DEBUG_INFORMATION DebugBuffer)
{
    OBJECT_ATTRIBUTES ObjectAttributes;
    CLIENT_ID ClientId;
    THREAD_BASIC_INFORMATION ThreadInfo;
    HANDLE ProcessHandle = NULL;
    HANDLE ThreadHandle = NULL;
    PVOID RemoteBase = NULL;
    LARGE_INTEGER SectionOffset;
    SIZE_T ViewSize;
    NTSTATUS Status;

    if ((DebugBuffer == NULL) ||
        (DebugBuffer->ViewBaseClient == NULL) ||
        (DebugBuffer->SectionHandleClient == NULL))
    {
        return STATUS_INVALID_PARAMETER;
    }

    /* Start a fresh snapshot */
    DebugBuffer->Flags = DebugInfoClassMask;
    DebugBuffer->OffsetFree = sizeof(*DebugBuffer);
    DebugBuffer->Modules = NULL;
    DebugBuffer->BackTraces = NULL;
    DebugBuffer->Heaps = NULL;
    DebugBuffer->Locks = NULL;

    /* A query of our own process can be done right here */
    if (ProcessId == (ULONG)(ULONG_PTR)NtCurrentTeb()->ClientId.UniqueProcess)
        return RtlpQueryProcessDebugInformationWorker(DebugBuffer);

    /* Open the target; a thread id instead of a process id fails here */
    InitializeObjectAttributes(&ObjectAttributes,
                               NULL,
                               0,
                               NULL,
                               NULL);
    ClientId.UniqueProcess = (HANDLE)(ULONG_PTR)ProcessId;
    ClientId.UniqueThread = NULL;

    Status = NtOpenProcess(&ProcessHandle,
                           PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION |
                           PROCESS_VM_OPERATION | PROCESS_VM_READ |
                           PROCESS_DUP_HANDLE,
                           &ObjectAttributes,
                           &ClientId);
    if (!NT_SUCCESS(Status))
        return Status;

    /* Give the target a view of the debug buffer section */
    SectionOffset.QuadPart = 0;
    ViewSize = 0;
    Status = NtMapViewOfSection(DebugBuffer->SectionHandleClient,
                                ProcessHandle,
                                &RemoteBase,
                                0,
                                0,
                                &SectionOffset,
                                &ViewSize,
                                ViewUnmap,
                                0,
                                PAGE_READWRITE);
    if (!NT_SUCCESS(Status))
    {
        NtClose(ProcessHandle);
        return Status;
    }

    DebugBuffer->ViewBaseTarget = RemoteBase;
    DebugBuffer->ViewBaseDelta = (ULONG)((ULONG_PTR)DebugBuffer->ViewBaseClient -
                                         (ULONG_PTR)RemoteBase);
    DebugBuffer->TargetProcessId = (HANDLE)(ULONG_PTR)ProcessId;
    DebugBuffer->TargetProcessHandle = ProcessHandle;

    /* Let the target fill the buffer and wait for it to finish */
    Status = RtlCreateUserThread(ProcessHandle,
                                 NULL,
                                 FALSE,
                                 0,
                                 0,
                                 0,
                                 RtlpQueryProcessDebugInformationRemote,
                                 RemoteBase,
                                 &ThreadHandle,
                                 NULL);
    if (NT_SUCCESS(Status))
    {
        DebugBuffer->TargetThreadHandle = ThreadHandle;

        Status = NtWaitForSingleObject(ThreadHandle, FALSE, NULL);
        if (NT_SUCCESS(Status))
        {
            Status = NtQueryInformationThread(ThreadHandle,
                                              ThreadBasicInformation,
                                              &ThreadInfo,
                                              sizeof(ThreadInfo),
                                              NULL);
            if (NT_SUCCESS(Status))
                Status = ThreadInfo.ExitStatus;
        }

        NtClose(ThreadHandle);
        DebugBuffer->TargetThreadHandle = NULL;
    }

    /* The data has been copied out of the shared section; drop the view */
    NtUnmapViewOfSection(ProcessHandle, RemoteBase);
    DebugBuffer->ViewBaseTarget = NULL;
    DebugBuffer->TargetProcessHandle = NULL;
    NtClose(ProcessHandle);

    return Status;
}

/* EOF */
