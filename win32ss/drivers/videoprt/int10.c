/*
 * VideoPort driver
 *
 * Copyright (C) 2002, 2003, 2004 ReactOS Team
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301  USA
 *
 */

#include "videoprt.h"

#include <ndk/kefuncs.h>
#include <ndk/mmfuncs.h>

#define NDEBUG
#include <debug.h>

/* GLOBAL VARIABLES ***********************************************************/


KMUTEX VideoPortInt10Mutex;


/* X86 EMULATOR & V86 MODE INITIALIZATION *************************************/

#if (NTDDI_VERSION < NTDDI_VISTA) && (DLL_EXPORT_VERSION < _WIN32_WINNT_VISTA)
/*
 * x86 Emulator callbacks
 */
#include <ndk/haltypes.h> // For X86_BIOS_REGISTERS

static BOOLEAN
(NTAPI *x86BiosCall)(
    _In_ ULONG InterruptNumber,
    _Inout_ PX86_BIOS_REGISTERS Registers);

static NTSTATUS
(NTAPI *x86BiosAllocateBuffer)(
    _Inout_ PULONG Size,
    _Out_ PUSHORT Segment,
    _Out_ PUSHORT Offset);

static NTSTATUS
(NTAPI *x86BiosFreeBuffer)(
    _In_ USHORT Segment,
    _In_ USHORT Offset);

static NTSTATUS
(NTAPI *x86BiosReadMemory)(
    _In_ USHORT Segment,
    _In_ USHORT Offset,
    _Out_writes_bytes_(Size) PVOID Buffer,
    _In_ ULONG Size);

static NTSTATUS
(NTAPI *x86BiosWriteMemory)(
    _In_ USHORT Segment,
    _In_ USHORT Offset,
    _In_reads_bytes_(Size) PVOID Buffer,
    _In_ ULONG Size);

#else // (NTDDI_VERSION >= NTDDI_VISTA) || (DLL_EXPORT_VERSION >= _WIN32_WINNT_VISTA)
#include <ndk/halfuncs.h> // For x86Bios*()
#endif

static BOOLEAN
IntInitializeX86Emu(VOID)
{
#if (NTDDI_VERSION < NTDDI_VISTA) && (DLL_EXPORT_VERSION < _WIN32_WINNT_VISTA)
    UNICODE_STRING ImportName;
#define LOAD_IMPORT(func) \
    (RtlInitUnicodeString(&ImportName, L ## #func), \
     (func) = MmGetSystemRoutineAddress(&ImportName))

    if (!LOAD_IMPORT(x86BiosCall)) // Check also HalInitializeBios ?
        return FALSE; /* No emulator available */
    if (!LOAD_IMPORT(x86BiosAllocateBuffer))
        return FALSE;
    if (!LOAD_IMPORT(x86BiosFreeBuffer))
        return FALSE;
    if (!LOAD_IMPORT(x86BiosReadMemory))
        return FALSE;
    if (!LOAD_IMPORT(x86BiosWriteMemory))
        return FALSE;
#undef LOAD_IMPORT
#endif

    return TRUE;
}



/* VideoPortServicesInt10 CALLBACKS *******************************************/

#define INT10(func) IntInt10##func##Emu


static VP_STATUS
NTAPI
IntInt10AllocateBufferEmu(
    _In_ PVOID Context,
    _Out_ PUSHORT Seg,
    _Out_ PUSHORT Off,
    _Inout_ PULONG Length)
{
    NTSTATUS Status;

    UNREFERENCED_PARAMETER(Context);

    Status = x86BiosAllocateBuffer(Length, Seg, Off);
    return (NT_SUCCESS(Status) ? NO_ERROR : ERROR_NOT_ENOUGH_MEMORY);
}


VP_STATUS
NTAPI
IntInt10AllocateBuffer(
    _In_ PVOID Context,
    _Out_ PUSHORT Seg,
    _Out_ PUSHORT Off,
    _Inout_ PULONG Length)
{
    VP_STATUS Status;

    TRACE_(VIDEOPRT, "IntInt10AllocateBuffer\n");

    Status = INT10(AllocateBuffer)(Context, Seg, Off, Length);
    if (Status == NO_ERROR)
    {
        INFO_(VIDEOPRT, "- Segment: 0x%x\n", *Seg);
        INFO_(VIDEOPRT, "- Offset : 0x%x\n", *Off);
        INFO_(VIDEOPRT, "- Length : 0x%x\n", *Length);
    }
    return Status;
}


static VP_STATUS
NTAPI
IntInt10FreeBufferEmu(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off)
{
    NTSTATUS Status;

    UNREFERENCED_PARAMETER(Context);

    Status = x86BiosFreeBuffer(Seg, Off);
    return (NT_SUCCESS(Status) ? NO_ERROR : ERROR_INVALID_PARAMETER);
}


VP_STATUS
NTAPI
IntInt10FreeBuffer(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off)
{
    TRACE_(VIDEOPRT, "IntInt10FreeBuffer\n");
    INFO_(VIDEOPRT, "- Segment: 0x%x\n", Seg);
    INFO_(VIDEOPRT, "- Offset : 0x%x\n", Off);

    return INT10(FreeBuffer)(Context, Seg, Off);
}


static VP_STATUS
NTAPI
IntInt10ReadMemoryEmu(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off,
    _Out_writes_bytes_(Length) PVOID Buffer,
    _In_ ULONG Length)
{
    NTSTATUS Status;

    UNREFERENCED_PARAMETER(Context);

    Status = x86BiosReadMemory(Seg, Off, Buffer, Length);
    return (NT_SUCCESS(Status) ? NO_ERROR : ERROR_INVALID_PARAMETER);
}


VP_STATUS
NTAPI
IntInt10ReadMemory(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off,
    _Out_writes_bytes_(Length) PVOID Buffer,
    _In_ ULONG Length)
{
    TRACE_(VIDEOPRT, "IntInt10ReadMemory\n");
    INFO_(VIDEOPRT, "- Segment: 0x%x\n", Seg);
    INFO_(VIDEOPRT, "- Offset : 0x%x\n", Off);
    INFO_(VIDEOPRT, "- Buffer : 0x%x\n", Buffer);
    INFO_(VIDEOPRT, "- Length : 0x%x\n", Length);

    return INT10(ReadMemory)(Context, Seg, Off, Buffer, Length);
}


static VP_STATUS
NTAPI
IntInt10WriteMemoryEmu(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off,
    _In_reads_bytes_(Length) PVOID Buffer,
    _In_ ULONG Length)
{
    NTSTATUS Status;

    UNREFERENCED_PARAMETER(Context);

    Status = x86BiosWriteMemory(Seg, Off, Buffer, Length);
    return (NT_SUCCESS(Status) ? NO_ERROR : ERROR_INVALID_PARAMETER);
}


VP_STATUS
NTAPI
IntInt10WriteMemory(
    _In_ PVOID Context,
    _In_ USHORT Seg,
    _In_ USHORT Off,
    _In_reads_bytes_(Length) PVOID Buffer,
    _In_ ULONG Length)
{
    TRACE_(VIDEOPRT, "IntInt10WriteMemory\n");
    INFO_(VIDEOPRT, "- Segment: 0x%x\n", Seg);
    INFO_(VIDEOPRT, "- Offset : 0x%x\n", Off);
    INFO_(VIDEOPRT, "- Buffer : 0x%x\n", Buffer);
    INFO_(VIDEOPRT, "- Length : 0x%x\n", Length);

    return INT10(WriteMemory)(Context, Seg, Off, Buffer, Length);
}


static VP_STATUS
NTAPI
IntInt10CallBiosEmu(
    _In_ PVOID Context,
    _Inout_ PINT10_BIOS_ARGUMENTS BiosArguments)
{
    X86_BIOS_REGISTERS BiosContext;
    BOOLEAN Success;

    UNREFERENCED_PARAMETER(Context);


    /* Clear the context and fill out the BIOS arguments */
    RtlZeroMemory(&BiosContext, sizeof(BiosContext));
    BiosContext.Eax = BiosArguments->Eax;
    BiosContext.Ebx = BiosArguments->Ebx;
    BiosContext.Ecx = BiosArguments->Ecx;
    BiosContext.Edx = BiosArguments->Edx;
    BiosContext.Esi = BiosArguments->Esi;
    BiosContext.Edi = BiosArguments->Edi;
    BiosContext.Ebp = BiosArguments->Ebp;
    BiosContext.SegDs = BiosArguments->SegDs;
    BiosContext.SegEs = BiosArguments->SegEs;

    /* Do the ROM BIOS call */
    (void)KeWaitForMutexObject(&VideoPortInt10Mutex,
                               Executive,
                               KernelMode,
                               FALSE,
                               NULL);

    Success = x86BiosCall(0x10, &BiosContext);

    KeReleaseMutex(&VideoPortInt10Mutex, FALSE);

    /* Return the arguments */
    BiosArguments->Eax = BiosContext.Eax;
    BiosArguments->Ebx = BiosContext.Ebx;
    BiosArguments->Ecx = BiosContext.Ecx;
    BiosArguments->Edx = BiosContext.Edx;
    BiosArguments->Esi = BiosContext.Esi;
    BiosArguments->Edi = BiosContext.Edi;
    BiosArguments->Ebp = BiosContext.Ebp;
    BiosArguments->SegDs = (USHORT)BiosContext.SegDs;
    BiosArguments->SegEs = (USHORT)BiosContext.SegEs;

    return (Success ? NO_ERROR : ERROR_INVALID_PARAMETER);
}


VP_STATUS
NTAPI
IntInt10CallBios(
    _In_ PVOID Context,
    _Inout_ PINT10_BIOS_ARGUMENTS BiosArguments)
{
    return INT10(CallBios)(Context, BiosArguments);
}




/* PRIVATE FUNCTIONS **********************************************************/

NTSTATUS
IntInitializeInt10(VOID)
{
    static BOOLEAN FirstInitialization = FALSE;

    if (!FirstInitialization)
    {
        FirstInitialization = TRUE;
        /* Initialize the x86 emulator */
        return (IntInitializeX86Emu() ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED);
    }

    /* We should only do that for CSRSS */
    ASSERT(PsGetCurrentProcess() == (PEPROCESS)CsrProcess);
    return STATUS_SUCCESS;
}


/* PUBLIC FUNCTIONS ***********************************************************/

/*
 * @implemented
 */
VP_STATUS
NTAPI
VideoPortInt10(
    IN PVOID HwDeviceExtension,
    IN PVIDEO_X86_BIOS_ARGUMENTS BiosArguments)
{
    VP_STATUS Status;
    INT10_BIOS_ARGUMENTS Int10BiosArguments;

    /* Copy arguments to other format */
    RtlCopyMemory(&Int10BiosArguments, BiosArguments, sizeof(*BiosArguments));
    Int10BiosArguments.SegDs = 0;
    Int10BiosArguments.SegEs = 0;

    /* Do the BIOS call */
    Status = IntInt10CallBios(NULL, &Int10BiosArguments);

    /* Copy results back */
    RtlCopyMemory(BiosArguments, &Int10BiosArguments, sizeof(*BiosArguments));

    return Status;
}
