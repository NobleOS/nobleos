/*
 * PROJECT:     ReactOS File System Recognizer
 * LICENSE:     GPL-3.0-or-later (https://spdx.org/licenses/GPL-3.0-or-later)
 * PURPOSE:     CDFS Recognizer
 * COPYRIGHT:   Copyright 2002 Eric Kohl
 *              Copyright 2007 Alex Ionescu <alex.ionescu@reactos.org>
 *              Copyright 2017 Colin Finck <colin@reactos.org>
 *              Copyright 2026 IASoft (PVT) LTD
 *
 * The volume check is new. The FSCTL dispatch follows the shared fs_rec
 * pattern that the GPL-2.0-or-later recognizers (fat.c, fatx.c) also use.
 */

/* INCLUDES *****************************************************************/

#include "fs_rec.h"

#define NDEBUG
#include <debug.h>

#include "cdfs.h"

/* FUNCTIONS ****************************************************************/

/*
 * Reads the first ISO 9660 volume descriptor (sector 16, byte offset 32768)
 * and checks that it is a version 1 primary volume descriptor.
 */
static
BOOLEAN
FsRecIsCdfsVolume(IN PDEVICE_OBJECT DeviceObject,
                  IN ULONG SectorSize)
{
    LARGE_INTEGER Offset;
    PVD_HEADER VolumeDescriptor = NULL;
    BOOLEAN Result = FALSE;
    PAGED_CODE();

    /* The volume descriptors start at sector 16 of 2048-byte sectors */
    Offset.QuadPart = VD_HEADER_OFFSET;

    if (FsRecReadBlock(DeviceObject,
                       &Offset,
                       sizeof(VD_HEADER),
                       SectorSize,
                       (PVOID *)&VolumeDescriptor,
                       NULL))
    {
        /* A primary volume descriptor identifies a plain ISO 9660 volume */
        if (VolumeDescriptor->Type == VD_TYPE_PRIMARY &&
            RtlEqualMemory(VolumeDescriptor->Identifier,
                           VD_IDENTIFIER,
                           VD_IDENTIFIER_LENGTH) &&
            VolumeDescriptor->Version == VD_VERSION)
        {
            Result = TRUE;
        }

        /* The block helper allocated the sector for us */
        ExFreePool(VolumeDescriptor);
    }

    return Result;
}

NTSTATUS
NTAPI
FsRecCdfsFsControl(IN PDEVICE_OBJECT DeviceObject,
                   IN PIRP Irp)
{
    PIO_STACK_LOCATION Stack;
    NTSTATUS Status;
    PDEVICE_OBJECT MountDevice;
    ULONG SectorSize;
    PAGED_CODE();

    /* Get the I/O Stack and check the function type */
    Stack = IoGetCurrentIrpStackLocation(Irp);
    switch (Stack->MinorFunction)
    {
        case IRP_MN_MOUNT_VOLUME:

            /* Assume failure */
            Status = STATUS_UNRECOGNIZED_VOLUME;

            /* Get the device object and request the sector size */
            MountDevice = Stack->Parameters.MountVolume.DeviceObject;
            if (FsRecGetDeviceSectorSize(MountDevice, &SectorSize))
            {
                /* Check if it's an actual CDFS volume */
                if (FsRecIsCdfsVolume(MountDevice, SectorSize))
                {
                    /* It is! */
                    Status = STATUS_FS_DRIVER_REQUIRED;
                }
            }

            break;

        case IRP_MN_LOAD_FILE_SYSTEM:

            /* Load the file system */
            Status = FsRecLoadFileSystem(DeviceObject,
                                         L"\\Registry\\Machine\\System\\CurrentControlSet\\Services\\Cdfs");
            break;

        default:

            /* Invalid request */
            Status = STATUS_INVALID_DEVICE_REQUEST;
    }

    /* Return Status */
    return Status;
}

/* EOF */
