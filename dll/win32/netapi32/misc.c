/*
 * PROJECT:     NetAPI DLL
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Miscellaneous helpers shared by the network management APIs
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * This is a clean-room implementation written from the prototypes in
 * netapi32.h, the exported interface in netapi32.spec, the IDL descriptions
 * of the srvsvc and wkssvc RPC services, the callers inside this DLL and
 * public Microsoft documentation.  No prior implementation of this file was
 * consulted.
 */

/* INCLUDES ******************************************************************/

#include "netapi32.h"

#include <rpc.h>
#include <rpcdcep.h>

WINE_DEFAULT_DEBUG_CHANNEL(netapi32);

/* RPC client entry points generated from srvsvc.idl and wkssvc.idl.  Only
 * the out parameter differs from the IDL-generated prototype, and it is a
 * plain pointer-to-pointer at the ABI level. */
unsigned long __stdcall
NetrServerStatisticsGet(
    wchar_t *ServerName,
    wchar_t *ServiceName,
    unsigned long Level,
    unsigned long Options,
    void **Buffer);

unsigned long __stdcall
NetrWorkstationStatisticsGet(
    wchar_t *ServerName,
    wchar_t *ServiceName,
    unsigned long Level,
    unsigned long Options,
    void **Buffer);

/* Service names accepted by NetStatisticsGet, as defined in lmsname.h */
static const WCHAR ServiceServer[] = L"LanmanServer";
static const WCHAR ServiceWorkstation[] = L"LanmanWorkstation";

/* PRIVATE HELPERS ***********************************************************/

static
PWSTR
NetpAllocWStrFromUnicodeString(
    _In_ PCUNICODE_STRING String)
{
    UNICODE_STRING Destination;
    ULONG Size;

    if (String->Buffer == NULL)
        return NULL;

    Size = String->Length + sizeof(WCHAR);
    if (Size > MAXUSHORT)
        return NULL;

    if (NetApiBufferAllocate(Size, (PVOID *)&Destination.Buffer) != NERR_Success)
        return NULL;

    Destination.Length = 0;
    Destination.MaximumLength = (USHORT)Size;

    RtlCopyUnicodeString(&Destination, String);

    return Destination.Buffer;
}

static
PSTR
NetpAllocStrFromUnicodeString(
    _In_ PCUNICODE_STRING String)
{
    ANSI_STRING Destination;
    ULONG Size;
    NTSTATUS Status;

    if (String->Buffer == NULL)
        return NULL;

    Size = RtlUnicodeStringToAnsiSize(String);
    if (Size == 0)
        Size = sizeof(CHAR);
    if (Size > MAXUSHORT)
        return NULL;

    if (NetApiBufferAllocate(Size, (PVOID *)&Destination.Buffer) != NERR_Success)
        return NULL;

    Destination.Length = 0;
    Destination.MaximumLength = (USHORT)Size;

    Status = RtlUnicodeStringToAnsiString(&Destination, String, FALSE);
    if (!NT_SUCCESS(Status))
    {
        NetApiBufferFree(Destination.Buffer);
        return NULL;
    }

    return Destination.Buffer;
}

/* PUBLIC FUNCTIONS **********************************************************/

/*
 * @implemented
 */
PSTR
WINAPI
NetpAllocAnsiStrFromWStr(
    _In_ PWSTR InString)
{
    UNICODE_STRING String;

    if (InString == NULL)
        return NULL;

    RtlInitUnicodeString(&String, InString);
    return NetpAllocStrFromUnicodeString(&String);
}

/*
 * @implemented
 */
PSTR
WINAPI
NetpAllocStrFromWStr(
    _In_ PWSTR InString)
{
    return NetpAllocAnsiStrFromWStr(InString);
}

/*
 * @implemented
 */
PWSTR
WINAPI
NetpAllocWStrFromAnsiStr(
    _In_ PSTR InString)
{
    ANSI_STRING Source;
    UNICODE_STRING Destination;
    ULONG Size;
    NTSTATUS Status;

    if (InString == NULL)
        return NULL;

    RtlInitAnsiString(&Source, InString);
    Size = RtlAnsiStringToUnicodeSize(&Source);
    if (Size > MAXUSHORT)
        return NULL;

    if (NetApiBufferAllocate(Size, (PVOID *)&Destination.Buffer) != NERR_Success)
        return NULL;

    Destination.Length = 0;
    Destination.MaximumLength = (USHORT)Size;

    Status = RtlAnsiStringToUnicodeString(&Destination, &Source, FALSE);
    if (!NT_SUCCESS(Status))
    {
        NetApiBufferFree(Destination.Buffer);
        return NULL;
    }

    return Destination.Buffer;
}

/*
 * @implemented
 */
PWSTR
WINAPI
NetpAllocWStrFromStr(
    _In_ PSTR InString)
{
    return NetpAllocWStrFromAnsiStr(InString);
}

/*
 * @implemented
 */
PWSTR
WINAPI
NetpAllocWStrFromWStr(
    _In_ PWSTR InString)
{
    UNICODE_STRING String;

    if (InString == NULL)
        return NULL;

    RtlInitUnicodeString(&String, InString);
    return NetpAllocWStrFromUnicodeString(&String);
}

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetpNtStatusToApiStatus(
    _In_ NTSTATUS Status)
{
    if (NT_SUCCESS(Status))
        return NERR_Success;

    /* Translate the SAM status codes to the lanman status codes that the
     * network management APIs document for them. */
    switch (Status)
    {
        case STATUS_NO_SUCH_USER:
            return NERR_UserNotFound;

        case STATUS_USER_EXISTS:
            return NERR_UserExists;

        case STATUS_NO_SUCH_GROUP:
            return NERR_GroupNotFound;

        case STATUS_GROUP_EXISTS:
            return NERR_GroupExists;

        case STATUS_INVALID_ACCOUNT_NAME:
            return NERR_BadUsername;

        case STATUS_PASSWORD_RESTRICTION:
            return NERR_PasswordTooShort;

        case STATUS_WRONG_PASSWORD:
        case STATUS_WRONG_PASSWORD_CORE:
            return NERR_BadPassword;

        case STATUS_ACCOUNT_LOCKED_OUT:
            return NERR_AccountLockedOut;

        case STATUS_NOT_IMPLEMENTED:
            return ERROR_CALL_NOT_IMPLEMENTED;

        case STATUS_INSUFFICIENT_RESOURCES:
        case STATUS_NO_MEMORY:
            return ERROR_NOT_ENOUGH_MEMORY;

        default:
            return RtlNtStatusToDosError(Status);
    }
}

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetStatisticsGet(
    _In_ LPWSTR ServerName,
    _In_ LPWSTR Service,
    _In_ DWORD Level,
    _In_ DWORD Options,
    _Out_ LPBYTE *Buffer)
{
    NET_API_STATUS Status;

    TRACE("NetStatisticsGet(%s %s %lu %lu %p)\n",
          debugstr_w(ServerName), debugstr_w(Service), Level, Options, Buffer);

    if (Buffer == NULL)
        return ERROR_INVALID_PARAMETER;

    *Buffer = NULL;

    if (Level != 0)
        return ERROR_INVALID_LEVEL;

    if (Options != 0)
        return ERROR_INVALID_PARAMETER;

    if (Service == NULL)
        return ERROR_INVALID_PARAMETER;

    if (lstrcmpiW(Service, ServiceServer) == 0)
    {
        RpcTryExcept
        {
            Status = NetrServerStatisticsGet(ServerName,
                                             Service,
                                             Level,
                                             Options,
                                             (void **)Buffer);
        }
        RpcExcept(EXCEPTION_EXECUTE_HANDLER)
        {
            Status = I_RpcMapWin32Status(RpcExceptionCode());
        }
        RpcEndExcept;
    }
    else if (lstrcmpiW(Service, ServiceWorkstation) == 0)
    {
        RpcTryExcept
        {
            Status = NetrWorkstationStatisticsGet(ServerName,
                                                  Service,
                                                  Level,
                                                  Options,
                                                  (void **)Buffer);
        }
        RpcExcept(EXCEPTION_EXECUTE_HANDLER)
        {
            Status = I_RpcMapWin32Status(RpcExceptionCode());
        }
        RpcEndExcept;
    }
    else
    {
        Status = ERROR_INVALID_PARAMETER;
    }

    return Status;
}

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetRegisterDomainNameChangeNotification(
    _Out_ PHANDLE NotificationEventHandle)
{
    TRACE("NetRegisterDomainNameChangeNotification(%p)\n", NotificationEventHandle);

    if (NotificationEventHandle == NULL)
        return ERROR_INVALID_PARAMETER;

    /* ReactOS has no source of domain name change notifications */
    *NotificationEventHandle = NULL;
    return ERROR_CALL_NOT_IMPLEMENTED;
}

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetUnregisterDomainNameChangeNotification(
    _In_ HANDLE NotificationEventHandle)
{
    TRACE("NetUnregisterDomainNameChangeNotification(%p)\n", NotificationEventHandle);

    /* Nothing was ever registered by the matching NetRegister call */
    return ERROR_CALL_NOT_IMPLEMENTED;
}

/* EOF */
