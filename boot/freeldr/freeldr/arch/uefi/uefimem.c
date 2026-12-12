/*
 * PROJECT:     FreeLoader UEFI Support
 * LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
 * PURPOSE:     Memory Management Functions
 * COPYRIGHT:   Copyright 2022 Justin Miller <justinmiller100@gmail.com>
 */

/* INCLUDES ******************************************************************/

#include <uefildr.h>

#include <debug.h>
DBG_DEFAULT_CHANNEL(WARNING);

#define NEXT_MEMORY_DESCRIPTOR(Descriptor, DescriptorSize) \
    (EFI_MEMORY_DESCRIPTOR*)((char*)(Descriptor) + (DescriptorSize))
#define EXIT_STACK_SIZE 0x1000
#define UNUSED_MAX_DESCRIPTOR_COUNT 10000

/* A get/exit attempt may have to be repeated when the map changes between
 * calls (allocating the map buffer itself changes it), so bound the loops. */
#define MAX_MEMORY_MAP_ATTEMPTS 16
#define MAX_EXIT_BOOT_SERVICES_ATTEMPTS 8

ULONG
AddMemoryDescriptor(
    _Inout_ PFREELDR_MEMORY_DESCRIPTOR List,
    _In_ ULONG MaxCount,
    _In_ PFN_NUMBER BasePage,
    _In_ PFN_NUMBER PageCount,
    _In_ TYPE_OF_MEMORY MemoryType);

/* GLOBALS *******************************************************************/

extern EFI_SYSTEM_TABLE* GlobalSystemTable;
extern EFI_HANDLE GlobalImageHandle;

EFI_MEMORY_DESCRIPTOR* EfiMemoryMap = NULL;
/* Size in bytes of the EfiMemoryMap buffer. */
static UINTN EfiMemoryMapCapacity = 0;
UINT32 FreeldrDescCount;
PVOID OsLoaderBase;
SIZE_T OsLoaderSize;
EFI_HANDLE PublicBootHandle;
PVOID ExitStack;
PVOID EndofExitStack;

void _exituefi(VOID);

/* FUNCTIONS *****************************************************************/

static
EFI_STATUS
PUEFI_LoadMemoryMap(
    _Out_ UINTN*  LocMapSize,
    _Out_ UINTN*  LocMapKey,
    _Out_ UINTN*  LocDescriptorSize,
    _Out_ UINT32* LocDescriptorVersion)
{
    EFI_BOOT_SERVICES* BootServices = GlobalSystemTable->BootServices;
    EFI_STATUS Status;
    UINTN MapSize = 0;
    UINTN MapKey = 0;
    UINTN DescriptorSize = 0;
    UINT32 DescriptorVersion = 0;
    UINTN Capacity = (UINTN)EFI_PAGE_SIZE * 4;
    ULONG Attempt;

    /* Drop the map of a previous call; the firmware's map has changed since. */
    if (EfiMemoryMap != NULL)
    {
        BootServices->FreePool(EfiMemoryMap);
        EfiMemoryMap = NULL;
    }

    for (Attempt = 0; Attempt < MAX_MEMORY_MAP_ATTEMPTS; Attempt++)
    {
        /* Always pass a real buffer: some firmware rejects a NULL buffer
         * instead of returning the size that is needed. The allocation
         * itself changes the map, so start with some room to grow. */
        if (EfiMemoryMap == NULL)
        {
            Status = BootServices->AllocatePool(EfiLoaderData,
                                                Capacity,
                                                (VOID**)&EfiMemoryMap);
            if (EFI_ERROR(Status))
            {
                EfiMemoryMap = NULL;
                return Status;
            }
        }

        /* Always tell the firmware the actual size of the buffer we pass. */
        MapSize = Capacity;

        Status = BootServices->GetMemoryMap(&MapSize,
                                            EfiMemoryMap,
                                            &MapKey,
                                            &DescriptorSize,
                                            &DescriptorVersion);
        if (Status == EFI_SUCCESS)
            break;

        if (Status != EFI_BUFFER_TOO_SMALL)
        {
            BootServices->FreePool(EfiMemoryMap);
            EfiMemoryMap = NULL;
            return Status;
        }

        /* MapSize now holds the size that is required. Free the old buffer
         * and allocate a new one with headroom: the allocation itself adds
         * a pool descriptor to the map, and a retried ExitBootServices must
         * be able to fetch a grown map into this same buffer. */
        if (DescriptorSize == 0)
            DescriptorSize = sizeof(EFI_MEMORY_DESCRIPTOR);

        Capacity = MapSize + (DescriptorSize * 8);
        BootServices->FreePool(EfiMemoryMap);
        EfiMemoryMap = NULL;
    }

    if (Status != EFI_SUCCESS)
    {
        /* The map kept outgrowing the buffer; give up instead of looping. */
        if (EfiMemoryMap != NULL)
        {
            BootServices->FreePool(EfiMemoryMap);
            EfiMemoryMap = NULL;
        }
        return EFI_BUFFER_TOO_SMALL;
    }

    EfiMemoryMapCapacity = Capacity;
    *LocMapSize = MapSize;
    *LocMapKey = MapKey;
    *LocDescriptorSize = DescriptorSize;
    *LocDescriptorVersion = DescriptorVersion;
    return EFI_SUCCESS;
}

static
VOID
UefiSetMemory(
    _Inout_ PFREELDR_MEMORY_DESCRIPTOR MemoryMap,
    _In_ ULONG_PTR BaseAddress,
    _In_ PFN_COUNT SizeInPages,
    _In_ TYPE_OF_MEMORY MemoryType)
{
    ULONG_PTR BasePage, PageCount;

    BasePage = BaseAddress / EFI_PAGE_SIZE;
    PageCount = SizeInPages;

    /* Add the memory descriptor */
    FreeldrDescCount = AddMemoryDescriptor(MemoryMap,
                                           UNUSED_MAX_DESCRIPTOR_COUNT,
                                           BasePage,
                                           PageCount,
                                           MemoryType);
}

static
TYPE_OF_MEMORY
UefiConvertToFreeldrDesc(EFI_MEMORY_TYPE EfiMemoryType)
{
    switch (EfiMemoryType)
    {
        case EfiReservedMemoryType:
            return LoaderReserve;
        case EfiLoaderCode:
            return LoaderLoadedProgram;
        case EfiLoaderData:
            return LoaderLoadedProgram;
        case EfiBootServicesCode:
            return LoaderFirmwareTemporary;
        case EfiBootServicesData:
            return LoaderFirmwareTemporary;
        case EfiRuntimeServicesCode:
            return LoaderFirmwarePermanent;
        case EfiRuntimeServicesData:
            return LoaderFirmwarePermanent;
        case EfiConventionalMemory:
            return LoaderFree;
        case EfiUnusableMemory:
            return LoaderBad;
        case EfiACPIReclaimMemory:
            return LoaderSpecialMemory;
        case EfiACPIMemoryNVS:
            return LoaderSpecialMemory;
        case EfiMemoryMappedIO:
            return LoaderReserve;
        case EfiMemoryMappedIOPortSpace:
            return LoaderReserve;
        default:
            break;
    }
    return LoaderReserve;
}

PFREELDR_MEMORY_DESCRIPTOR
UefiMemGetMemoryMap(ULONG *MemoryMapSize)
{
    EFI_LOADED_IMAGE_PROTOCOL *LoadedImage;
    UINT32 DescriptorVersion;
    SIZE_T FreeldrMemMapSize;
    UINTN DescriptorSize = 0;
    EFI_STATUS Status;
    UINTN MapSize = 0;
    UINTN MapKey = 0;
    UINT32 Index;

    EFI_GUID EfiLoadedImageProtocol = EFI_LOADED_IMAGE_PROTOCOL_GUID;
    PFREELDR_MEMORY_DESCRIPTOR FreeldrMem = NULL;
    EFI_MEMORY_DESCRIPTOR* MapEntry = NULL;
    UINT32 EntryCount = 0;
    FreeldrDescCount = 0;

    Status = GlobalSystemTable->BootServices->HandleProtocol(GlobalImageHandle,
                                                             &EfiLoadedImageProtocol,
                                                             (VOID**)&LoadedImage);
    if (Status != EFI_SUCCESS)
    {
        TRACE("Failed to find LoadedImageHandle with status: %d\n", Status);
        UiMessageBoxCritical("Unable to initialize memory manager.");
        return NULL;
    }
    OsLoaderBase = LoadedImage->ImageBase;
    OsLoaderSize = LoadedImage->ImageSize;
    PublicBootHandle = LoadedImage->DeviceHandle;

    TRACE("UefiMemGetMemoryMap: Gather memory map\n");
    Status = PUEFI_LoadMemoryMap(&MapSize,
                                 &MapKey,
                                 &DescriptorSize,
                                 &DescriptorVersion);
    if (EFI_ERROR(Status) || (DescriptorSize == 0))
    {
        TRACE("Failed to get the memory map with status: 0x%lx\n", (ULONG)Status);
        UiMessageBoxCritical("Unable to initialize memory manager.");
        return NULL;
    }

    TRACE("Value of MapKey: %d\n", MapKey);
    TRACE("Value of MapSize: %d\n", MapSize);
    TRACE("Value of DescriptorSize: %d\n", DescriptorSize);
    TRACE("Value of DescriptorVersion: %d\n", DescriptorVersion);

    EntryCount = (MapSize / DescriptorSize);
    if (EntryCount == 0)
    {
        /* Never hand an empty map to the memory manager: its page count
         * calculation underflows and the loader crashes. */
        TRACE("Firmware returned an empty memory map\n");
        UiMessageBoxCritical("Unable to initialize memory manager.");
        return NULL;
    }

    FreeldrMemMapSize = (sizeof(FREELDR_MEMORY_DESCRIPTOR) * EntryCount);
    Status = GlobalSystemTable->BootServices->AllocatePool(EfiLoaderData,
                                                           FreeldrMemMapSize,
                                                           (void**)&FreeldrMem);
    if (Status != EFI_SUCCESS)
    {
        TRACE("Failed to allocate pool with status %d\n", Status);
        UiMessageBoxCritical("Unable to initialize memory manager.");
        return NULL;
    }

    RtlZeroMemory(FreeldrMem, FreeldrMemMapSize);
    MapEntry = EfiMemoryMap;
	for (Index = 0; Index < EntryCount; ++Index)
    {
        TYPE_OF_MEMORY MemoryType = UefiConvertToFreeldrDesc(MapEntry->Type);
        if (MemoryType == LoaderFree)
        {
            Status = GlobalSystemTable->BootServices->AllocatePages(AllocateAddress,
                                                                    EfiLoaderData,
                                                                    MapEntry->NumberOfPages,
                                                                    &MapEntry->PhysicalStart);
            if (Status != EFI_SUCCESS)
            {
                /* We failed to reserve the page, so change its type */
                MemoryType = LoaderFirmwareTemporary;
            }
        }

        /* We really don't want to touch these reserved spots at all */
        if (MemoryType != LoaderReserve)
        {
            UefiSetMemory(FreeldrMem,
                          MapEntry->PhysicalStart,
                          MapEntry->NumberOfPages,
                          MemoryType);
        }

        MapEntry = NEXT_MEMORY_DESCRIPTOR(MapEntry, DescriptorSize);
    }

    /* Windows expects the first page to be reserved, otherwise it asserts.
     * However it can be just a free page on some UEFI systems. */
    UefiSetMemory(FreeldrMem, 0x000000, 1, LoaderFirmwarePermanent);
    *MemoryMapSize = FreeldrDescCount;
    return FreeldrMem;
}

VOID
UefiExitBootServices(VOID)
{
    EFI_BOOT_SERVICES* BootServices = GlobalSystemTable->BootServices;
    EFI_STATUS Status = EFI_SUCCESS;
    UINTN MapKey = 0;
    UINTN MapSize = 0;
    UINTN DescriptorSize = 0;
    UINT32 DescriptorVersion = 0;
    ULONG Attempt = 0;

    TRACE("Attempting to exit bootservices\n");

    /* Allocating is still allowed here, before the first ExitBootServices
     * call. */
    Status = PUEFI_LoadMemoryMap(&MapSize,
                                 &MapKey,
                                 &DescriptorSize,
                                 &DescriptorVersion);
    if (EFI_ERROR(Status))
    {
        TRACE("Failed to get the memory map with status: 0x%lx\n", (ULONG)Status);
    }
    else
    {
        for (Attempt = 0; Attempt < MAX_EXIT_BOOT_SERVICES_ATTEMPTS; Attempt++)
        {
            Status = BootServices->ExitBootServices(GlobalImageHandle, MapKey);
            if (Status == EFI_SUCCESS)
            {
                TRACE("Exited bootservices\n");
                return;
            }

            TRACE("ExitBootServices attempt %lu failed with status: 0x%lx\n",
                  Attempt + 1, (ULONG)Status);

            /* After a failed ExitBootServices the firmware may have shut
             * down part of the boot services: only GetMemoryMap may be
             * called, so fetch the new map key into the existing buffer
             * without freeing or allocating. */
            MapSize = EfiMemoryMapCapacity;
            Status = BootServices->GetMemoryMap(&MapSize,
                                                EfiMemoryMap,
                                                &MapKey,
                                                &DescriptorSize,
                                                &DescriptorVersion);
            if (EFI_ERROR(Status))
            {
                TRACE("Failed to get the memory map with status: 0x%lx\n", (ULONG)Status);
                break;
            }
        }
    }

    FrLdrBugCheckWithMessage(EXIT_BOOTSERVICES_FAILURE,
                             __FILE__,
                             __LINE__,
                             "Failed to exit boot services after %lu attempts (status 0x%lx)",
                             Attempt, (ULONG)Status);
}

VOID
UefiPrepareForReactOS(VOID)
{
    _exituefi();
}
