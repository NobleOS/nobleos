/*
 * PROJECT:     NetAPI DLL
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Display information enumeration (NetQueryDisplayInformation and
 *              NetGetDisplayInformationIndex)
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * This is a clean-room implementation written from the prototypes in
 * lmaccess.h and netapi32.spec, the SAM display information interface in
 * ntsam.h and sam.idl, the SAM client helpers in samlib, and public Microsoft
 * documentation.  No prior implementation of this file was consulted.
 */

/* INCLUDES ******************************************************************/

#include "netapi32.h"

WINE_DEFAULT_DEBUG_CHANNEL(netapi32);

/* PRIVATE HELPERS ***********************************************************/

static
DOMAIN_DISPLAY_INFORMATION
NetpDisplayInformationClass(
    _In_ DWORD Level)
{
    switch (Level)
    {
        case 1:
            return DomainDisplayUser;

        case 2:
            return DomainDisplayMachine;

        case 3:
            return DomainDisplayGroup;

        default:
            return DomainDisplayServer;
    }
}

/*
 * Convert the account control bits returned by SAM into the Win32 user flags
 * documented for the NET_DISPLAY_* structures.
 */
static
DWORD
NetpAccountControlToFlags(
    _In_ ULONG AccountControl)
{
    DWORD Flags = UF_SCRIPT;

    if (AccountControl & USER_ACCOUNT_DISABLED)
        Flags |= UF_ACCOUNTDISABLE;

    if (AccountControl & USER_HOME_DIRECTORY_REQUIRED)
        Flags |= UF_HOMEDIR_REQUIRED;

    if (AccountControl & USER_PASSWORD_NOT_REQUIRED)
        Flags |= UF_PASSWD_NOTREQD;

    if (AccountControl & USER_ACCOUNT_AUTO_LOCKED)
        Flags |= UF_LOCKOUT;

    if (AccountControl & USER_DONT_EXPIRE_PASSWORD)
        Flags |= UF_DONT_EXPIRE_PASSWD;

    if (AccountControl & USER_TEMP_DUPLICATE_ACCOUNT)
        Flags |= UF_TEMP_DUPLICATE_ACCOUNT;
    else if (AccountControl & USER_NORMAL_ACCOUNT)
        Flags |= UF_NORMAL_ACCOUNT;
    else if (AccountControl & USER_INTERDOMAIN_TRUST_ACCOUNT)
        Flags |= UF_INTERDOMAIN_TRUST_ACCOUNT;
    else if (AccountControl & USER_WORKSTATION_TRUST_ACCOUNT)
        Flags |= UF_WORKSTATION_TRUST_ACCOUNT;
    else if (AccountControl & USER_SERVER_TRUST_ACCOUNT)
        Flags |= UF_SERVER_TRUST_ACCOUNT;

    return Flags;
}

/*
 * Connect to the SAM server and open the account domain that holds the
 * objects whose display information is being queried.
 */
static
NET_API_STATUS
NetpOpenDisplayDomain(
    _In_ LPCWSTR ServerName,
    _Out_ PSAM_HANDLE ServerHandle,
    _Out_ PSAM_HANDLE DomainHandle)
{
    UNICODE_STRING ServerNameString;
    PUNICODE_STRING ServerNamePointer = NULL;
    NTSTATUS Status;

    *ServerHandle = NULL;
    *DomainHandle = NULL;

    if ((ServerName != NULL) && (*ServerName != UNICODE_NULL))
    {
        RtlInitUnicodeString(&ServerNameString, ServerName);
        ServerNamePointer = &ServerNameString;
    }

    Status = SamConnect(ServerNamePointer,
                        ServerHandle,
                        SAM_SERVER_CONNECT | SAM_SERVER_LOOKUP_DOMAIN,
                        NULL);
    if (!NT_SUCCESS(Status))
        return NetpNtStatusToApiStatus(Status);

    Status = OpenAccountDomain(*ServerHandle,
                               ServerNamePointer,
                               DOMAIN_LIST_ACCOUNTS,
                               DomainHandle);
    if (!NT_SUCCESS(Status))
    {
        SamCloseHandle(*ServerHandle);
        *ServerHandle = NULL;
        return NetpNtStatusToApiStatus(Status);
    }

    return NERR_Success;
}

/* PUBLIC FUNCTIONS **********************************************************/

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetQueryDisplayInformation(
    _In_ LPCWSTR ServerName,
    _In_ DWORD Level,
    _In_ DWORD Index,
    _In_ DWORD EntriesRequested,
    _In_ DWORD PreferredMaximumLength,
    _Out_ LPDWORD ReturnedEntryCount,
    _Out_ PVOID *SortedBuffer)
{
    SAM_HANDLE ServerHandle = NULL;
    SAM_HANDLE DomainHandle = NULL;
    ULONG TotalAvailable = 0;
    ULONG TotalReturned = 0;
    ULONG EntryCount = 0;
    ULONG EntrySize;
    ULONG RequiredSize;
    ULONG i;
    PVOID SamBuffer = NULL;
    PNET_DISPLAY_USER UserEntry = NULL;
    PNET_DISPLAY_MACHINE MachineEntry = NULL;
    PNET_DISPLAY_GROUP GroupEntry = NULL;
    PCHAR StringData;
    NET_API_STATUS ApiStatus;
    NTSTATUS Status;

    TRACE("NetQueryDisplayInformation(%s %lu %lu %lu %lu %p %p)\n",
          debugstr_w(ServerName), Level, Index, EntriesRequested,
          PreferredMaximumLength, ReturnedEntryCount, SortedBuffer);

    if ((ReturnedEntryCount == NULL) || (SortedBuffer == NULL))
        return ERROR_INVALID_PARAMETER;

    *ReturnedEntryCount = 0;
    *SortedBuffer = NULL;

    if ((Level < 1) || (Level > 3))
        return ERROR_INVALID_LEVEL;

    /* Windows returns at most 100 entries per call */
    if ((EntriesRequested == 0) || (EntriesRequested > 100))
        EntriesRequested = 100;

    ApiStatus = NetpOpenDisplayDomain(ServerName,
                                      &ServerHandle,
                                      &DomainHandle);
    if (ApiStatus != NERR_Success)
        return ApiStatus;

    Status = SamQueryDisplayInformation(DomainHandle,
                                        NetpDisplayInformationClass(Level),
                                        Index,
                                        EntriesRequested,
                                        PreferredMaximumLength,
                                        &TotalAvailable,
                                        &TotalReturned,
                                        &EntryCount,
                                        &SamBuffer);
    if (!NT_SUCCESS(Status))
    {
        ApiStatus = NetpNtStatusToApiStatus(Status);
        goto done;
    }

    /* A successful call with no buffer means there are no entries */
    if (SamBuffer == NULL)
        EntryCount = 0;

    /* Copy the SAM records into a single, self-contained NetApi buffer */
    switch (Level)
    {
        case 1:
            EntrySize = sizeof(NET_DISPLAY_USER);
            break;

        case 2:
            EntrySize = sizeof(NET_DISPLAY_MACHINE);
            break;

        default:
            EntrySize = sizeof(NET_DISPLAY_GROUP);
            break;
    }

    RequiredSize = EntryCount * EntrySize;
    if (EntryCount != 0)
    {
        for (i = 0; i < EntryCount; i++)
        {
            if (Level == 1)
            {
                PDOMAIN_DISPLAY_USER User = &((PDOMAIN_DISPLAY_USER)SamBuffer)[i];

                if (User->LogonName.Buffer != NULL)
                    RequiredSize += User->LogonName.Length + sizeof(WCHAR);
                if (User->AdminComment.Buffer != NULL)
                    RequiredSize += User->AdminComment.Length + sizeof(WCHAR);
                if (User->FullName.Buffer != NULL)
                    RequiredSize += User->FullName.Length + sizeof(WCHAR);
            }
            else if (Level == 2)
            {
                PDOMAIN_DISPLAY_MACHINE Machine = &((PDOMAIN_DISPLAY_MACHINE)SamBuffer)[i];

                if (Machine->Machine.Buffer != NULL)
                    RequiredSize += Machine->Machine.Length + sizeof(WCHAR);
                if (Machine->Comment.Buffer != NULL)
                    RequiredSize += Machine->Comment.Length + sizeof(WCHAR);
            }
            else
            {
                PDOMAIN_DISPLAY_GROUP Group = &((PDOMAIN_DISPLAY_GROUP)SamBuffer)[i];

                if (Group->Group.Buffer != NULL)
                    RequiredSize += Group->Group.Length + sizeof(WCHAR);
                if (Group->Comment.Buffer != NULL)
                    RequiredSize += Group->Comment.Length + sizeof(WCHAR);
            }
        }

        if (NetApiBufferAllocate(RequiredSize, SortedBuffer) != NERR_Success)
        {
            ApiStatus = ERROR_NOT_ENOUGH_MEMORY;
            goto done;
        }

        StringData = (PCHAR)*SortedBuffer + EntryCount * EntrySize;

        /* Helper for copying a UNICODE_STRING into the string area */
#define COPY_DISPLAY_STRING(destination, source)                            \
        do                                                                  \
        {                                                                   \
            if ((source).Buffer != NULL)                                    \
            {                                                               \
                (destination) = (LPWSTR)StringData;                         \
                RtlCopyMemory(StringData,                                   \
                              (source).Buffer,                              \
                              (source).Length);                             \
                StringData[(source).Length / sizeof(WCHAR)] = UNICODE_NULL; \
                StringData += (source).Length + sizeof(WCHAR);              \
            }                                                               \
            else                                                            \
            {                                                               \
                (destination) = NULL;                                       \
            }                                                               \
        } while (0)

        for (i = 0; i < EntryCount; i++)
        {
            if (Level == 1)
            {
                PDOMAIN_DISPLAY_USER User = &((PDOMAIN_DISPLAY_USER)SamBuffer)[i];

                UserEntry = &((PNET_DISPLAY_USER)*SortedBuffer)[i];
                UserEntry->usri1_next_index = Index + i + 1;
                UserEntry->usri1_user_id = User->Rid;
                UserEntry->usri1_flags = NetpAccountControlToFlags(User->AccountControl);
                COPY_DISPLAY_STRING(UserEntry->usri1_name, User->LogonName);
                COPY_DISPLAY_STRING(UserEntry->usri1_comment, User->AdminComment);
                COPY_DISPLAY_STRING(UserEntry->usri1_full_name, User->FullName);
            }
            else if (Level == 2)
            {
                PDOMAIN_DISPLAY_MACHINE Machine = &((PDOMAIN_DISPLAY_MACHINE)SamBuffer)[i];

                MachineEntry = &((PNET_DISPLAY_MACHINE)*SortedBuffer)[i];
                MachineEntry->usri2_next_index = Index + i + 1;
                MachineEntry->usri2_user_id = Machine->Rid;
                MachineEntry->usri2_flags = NetpAccountControlToFlags(Machine->AccountControl);
                COPY_DISPLAY_STRING(MachineEntry->usri2_name, Machine->Machine);
                COPY_DISPLAY_STRING(MachineEntry->usri2_comment, Machine->Comment);
            }
            else
            {
                PDOMAIN_DISPLAY_GROUP Group = &((PDOMAIN_DISPLAY_GROUP)SamBuffer)[i];

                GroupEntry = &((PNET_DISPLAY_GROUP)*SortedBuffer)[i];
                GroupEntry->grpi3_next_index = Index + i + 1;
                GroupEntry->grpi3_group_id = Group->Rid;
                GroupEntry->grpi3_attributes = Group->Attributes;
                COPY_DISPLAY_STRING(GroupEntry->grpi3_name, Group->Group);
                COPY_DISPLAY_STRING(GroupEntry->grpi3_comment, Group->Comment);
            }
        }

#undef COPY_DISPLAY_STRING
    }

    *ReturnedEntryCount = EntryCount;

    /* Are there more entries behind this page? */
    if (TotalAvailable > Index + EntryCount)
        ApiStatus = ERROR_MORE_DATA;
    else
        ApiStatus = NERR_Success;

done:
    if (SamBuffer != NULL)
        SamFreeMemory(SamBuffer);

    if (DomainHandle != NULL)
        SamCloseHandle(DomainHandle);

    if (ServerHandle != NULL)
        SamCloseHandle(ServerHandle);

    return ApiStatus;
}

/*
 * @implemented
 */
NET_API_STATUS
WINAPI
NetGetDisplayInformationIndex(
    _In_ LPCWSTR ServerName,
    _In_ DWORD Level,
    _In_ LPCWSTR Prefix,
    _Out_ LPDWORD Index)
{
    SAM_HANDLE ServerHandle = NULL;
    SAM_HANDLE DomainHandle = NULL;
    UNICODE_STRING PrefixString;
    ULONG FoundIndex = 0;
    NET_API_STATUS ApiStatus;
    NTSTATUS Status;

    TRACE("NetGetDisplayInformationIndex(%s %lu %s %p)\n",
          debugstr_w(ServerName), Level, debugstr_w(Prefix), Index);

    if ((Prefix == NULL) || (Index == NULL))
        return ERROR_INVALID_PARAMETER;

    *Index = 0;

    if ((Level < 1) || (Level > 3))
        return ERROR_INVALID_LEVEL;

    ApiStatus = NetpOpenDisplayDomain(ServerName,
                                      &ServerHandle,
                                      &DomainHandle);
    if (ApiStatus != NERR_Success)
        return ApiStatus;

    RtlInitUnicodeString(&PrefixString, Prefix);

    Status = SamGetDisplayEnumerationIndex(DomainHandle,
                                           NetpDisplayInformationClass(Level),
                                           &PrefixString,
                                           &FoundIndex);
    if (NT_SUCCESS(Status))
        *Index = FoundIndex;

    SamCloseHandle(DomainHandle);
    SamCloseHandle(ServerHandle);

    return NetpNtStatusToApiStatus(Status);
}

/* EOF */
