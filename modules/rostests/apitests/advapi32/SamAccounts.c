/*
 * PROJECT:     NobleOS api tests
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Tests for the default SAM accounts, aliases and LSA privileges
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */

#include "precomp.h"
#include <wchar.h>
#include <ntsecapi.h>
#include <ntsam.h>
#include <sddl.h>

#define BUILTIN_DOMAIN_SID L"S-1-5-32"
#define INTERACTIVE_SID    L"S-1-5-4"
#define AUTHENTICATED_SID  L"S-1-5-11"

static PSID
AppendRidToSid(PSID DomainSid, ULONG Rid)
{
    UCHAR SubAuthorityCount;
    ULONG Length;
    PSID Sid;

    SubAuthorityCount = *RtlSubAuthorityCountSid(DomainSid);
    Length = RtlLengthSid(DomainSid) + sizeof(ULONG);

    Sid = HeapAlloc(GetProcessHeap(), 0, Length);
    if (Sid == NULL)
        return NULL;

    RtlCopyMemory(Sid, DomainSid, RtlLengthSid(DomainSid));
    *RtlSubAuthorityCountSid(Sid) = SubAuthorityCount + 1;
    *RtlSubAuthoritySid(Sid, SubAuthorityCount) = Rid;

    return Sid;
}

static PSID
StringToSid(LPCWSTR String)
{
    PSID Sid;

    if (!ConvertStringSidToSidW(String, &Sid))
    {
        ok(0, "ConvertStringSidToSidW(%ls) failed with error %lu\n",
           String, GetLastError());
        return NULL;
    }

    return Sid;
}

static BOOLEAN
SidArrayContains(PSID *Members, ULONG Count, PSID Sid)
{
    ULONG i;

    for (i = 0; i < Count; i++)
    {
        if (RtlEqualSid(Members[i], Sid))
            return TRUE;
    }

    return FALSE;
}

static VOID
FreeMembers(PSID *Members, ULONG Count)
{
    ULONG i;

    for (i = 0; i < Count; i++)
        SamFreeMemory(Members[i]);

    SamFreeMemory(Members);
}

static BOOLEAN
HasAccountRight(PLSA_UNICODE_STRING Rights, ULONG Count, LPCWSTR Right)
{
    ULONG i;
    ULONG Length = (ULONG)(wcslen(Right) * sizeof(WCHAR));

    for (i = 0; i < Count; i++)
    {
        if (Rights[i].Length == Length &&
            !wcsncmp(Rights[i].Buffer, Right, Length / sizeof(WCHAR)))
        {
            return TRUE;
        }
    }

    return FALSE;
}

static VOID
CheckAccountRights(LSA_HANDLE PolicyHandle,
                   PSID AccountSid,
                   LPCWSTR AccountName,
                   const LPCWSTR *ExpectedRights,
                   ULONG ExpectedCount)
{
    PLSA_UNICODE_STRING Rights = NULL;
    ULONG Count = 0;
    ULONG i;
    NTSTATUS Status;

    Status = LsaEnumerateAccountRights(PolicyHandle,
                                       AccountSid,
                                       &Rights,
                                       &Count);
    ok(Status == STATUS_SUCCESS,
       "LsaEnumerateAccountRights(%ls) failed with status 0x%08lx\n",
       AccountName, Status);
    if (!NT_SUCCESS(Status))
        return;

    for (i = 0; i < ExpectedCount; i++)
    {
        ok(HasAccountRight(Rights, Count, ExpectedRights[i]),
           "%ls does not have the right %ls\n",
           AccountName, ExpectedRights[i]);
    }

    if (Rights != NULL)
        LsaFreeMemory(Rights);
}

static VOID
CheckUser(SAM_HANDLE DomainHandle,
          ULONG UserId,
          LPCWSTR ExpectedName,
          BOOLEAN CheckDisabled)
{
    SAM_HANDLE UserHandle = NULL;
    PUSER_GENERAL_INFORMATION GeneralInfo = NULL;
    PUSER_CONTROL_INFORMATION ControlInfo = NULL;
    ULONG NameLength;
    NTSTATUS Status;

    Status = SamOpenUser(DomainHandle,
                         USER_READ_GENERAL | USER_READ_ACCOUNT,
                         UserId,
                         &UserHandle);
    ok(Status == STATUS_SUCCESS,
       "SamOpenUser(RID %lu) failed with status 0x%08lx\n", UserId, Status);
    if (!NT_SUCCESS(Status))
        return;

    Status = SamQueryInformationUser(UserHandle,
                                     UserGeneralInformation,
                                     (PVOID *)&GeneralInfo);
    ok(Status == STATUS_SUCCESS,
       "SamQueryInformationUser(UserGeneralInformation) failed with status 0x%08lx\n",
       Status);
    if (NT_SUCCESS(Status))
    {
        NameLength = (ULONG)(wcslen(ExpectedName) * sizeof(WCHAR));
        ok(GeneralInfo->UserName.Length == NameLength &&
           !wcsncmp(GeneralInfo->UserName.Buffer, ExpectedName,
                    NameLength / sizeof(WCHAR)),
           "RID %lu is named '%wZ', expected '%ls'\n",
           UserId, &GeneralInfo->UserName, ExpectedName);

        SamFreeMemory(GeneralInfo);
    }

    if (CheckDisabled)
    {
        Status = SamQueryInformationUser(UserHandle,
                                         UserControlInformation,
                                         (PVOID *)&ControlInfo);
        ok(Status == STATUS_SUCCESS,
           "SamQueryInformationUser(UserControlInformation) failed with status 0x%08lx\n",
           Status);
        if (NT_SUCCESS(Status))
        {
            ok(ControlInfo->UserAccountControl & USER_ACCOUNT_DISABLED,
               "RID %lu is not disabled (UserAccountControl 0x%08lx)\n",
               UserId, ControlInfo->UserAccountControl);

            SamFreeMemory(ControlInfo);
        }
    }

    SamCloseHandle(UserHandle);
}

static VOID
CheckDomain(SAM_HANDLE ServerHandle,
            PSID DomainSid,
            LPCWSTR ExpectedName)
{
    SAM_HANDLE DomainHandle = NULL;
    PDOMAIN_GENERAL_INFORMATION Info = NULL;
    ULONG NameLength;
    NTSTATUS Status;

    Status = SamOpenDomain(ServerHandle,
                           DOMAIN_READ | DOMAIN_LOOKUP,
                           DomainSid,
                           &DomainHandle);
    ok(Status == STATUS_SUCCESS,
       "SamOpenDomain(%ls) failed with status 0x%08lx\n",
       ExpectedName, Status);
    if (!NT_SUCCESS(Status))
        return;

    Status = SamQueryInformationDomain(DomainHandle,
                                       DomainGeneralInformation,
                                       (PVOID *)&Info);
    ok(Status == STATUS_SUCCESS,
       "SamQueryInformationDomain(DomainGeneralInformation) failed with status 0x%08lx\n",
       Status);
    if (NT_SUCCESS(Status))
    {
        NameLength = (ULONG)(wcslen(ExpectedName) * sizeof(WCHAR));
        ok(Info->DomainName.Length == NameLength &&
           !wcsncmp(Info->DomainName.Buffer, ExpectedName,
                    NameLength / sizeof(WCHAR)),
           "Domain name is '%wZ', expected '%ls'\n",
           &Info->DomainName, ExpectedName);

        SamFreeMemory(Info);
    }

    SamCloseHandle(DomainHandle);
}

START_TEST(SamAccounts)
{
    SAM_HANDLE ServerHandle = NULL;
    SAM_HANDLE BuiltinDomain = NULL;
    SAM_HANDLE AccountDomain = NULL;
    SAM_HANDLE AliasHandle = NULL;
    PSID *Members = NULL;
    ULONG MemberCount = 0;
    PSID BuiltinSid = NULL;
    PSID InteractiveSid = NULL;
    PSID AuthenticatedSid = NULL;
    PSID AdminSid = NULL;
    PSID AdminGroupSid = NULL;
    PSID GuestSid = NULL;
    PSID LocalServiceSid = NULL;
    PSID NetworkServiceSid = NULL;
    PSID ServiceSid = NULL;
    PPOLICY_ACCOUNT_DOMAIN_INFO AccountDomainInfo = NULL;
    LSA_OBJECT_ATTRIBUTES ObjectAttributes;
    LSA_HANDLE PolicyHandle = NULL;
    WCHAR ComputerName[256];
    DWORD ComputerNameLength = sizeof(ComputerName);
    HKEY ComputerNameKey;
    DWORD Type;
    NTSTATUS Status;
    LONG Error;
    const LPCWSTR AdminRights[] =
    {
        L"SeDebugPrivilege",
        L"SeBackupPrivilege",
        L"SeRestorePrivilege",
        L"SeTakeOwnershipPrivilege",
        L"SeInteractiveLogonRight",
        L"SeNetworkLogonRight"
    };
    const LPCWSTR ServiceRights[] =
    {
        L"SeAssignPrimaryTokenPrivilege",
        L"SeAuditPrivilege",
        L"SeIncreaseQuotaPrivilege"
    };
    const LPCWSTR ServiceAccountRights[] =
    {
        L"SeCreateGlobalPrivilege",
        L"SeImpersonatePrivilege"
    };

    Status = SamConnect(NULL,
                        &ServerHandle,
                        SAM_SERVER_CONNECT | SAM_SERVER_LOOKUP_DOMAIN,
                        NULL);
    ok(Status == STATUS_SUCCESS,
       "SamConnect failed with status 0x%08lx\n", Status);
    if (!NT_SUCCESS(Status))
        return;

    /* Open the LSA policy and read the account domain */
    ZeroMemory(&ObjectAttributes, sizeof(ObjectAttributes));
    ObjectAttributes.Length = sizeof(ObjectAttributes);
    Status = LsaOpenPolicy(NULL,
                           &ObjectAttributes,
                           POLICY_VIEW_LOCAL_INFORMATION | POLICY_LOOKUP_NAMES,
                           &PolicyHandle);
    ok(Status == STATUS_SUCCESS,
       "LsaOpenPolicy failed with status 0x%08lx\n", Status);
    if (NT_SUCCESS(Status))
    {
        Status = LsaQueryInformationPolicy(PolicyHandle,
                                           PolicyAccountDomainInformation,
                                           (PVOID *)&AccountDomainInfo);
        ok(Status == STATUS_SUCCESS,
           "LsaQueryInformationPolicy(PolicyAccountDomainInformation) failed with status 0x%08lx\n",
           Status);
    }
    else
    {
        Status = STATUS_UNSUCCESSFUL;
    }

    if (!NT_SUCCESS(Status) || AccountDomainInfo == NULL)
    {
        if (PolicyHandle != NULL)
            LsaClose(PolicyHandle);
        SamCloseHandle(ServerHandle);
        return;
    }

    /* The account domain must exist in the SAM */
    Status = SamOpenDomain(ServerHandle,
                           DOMAIN_READ | DOMAIN_LOOKUP,
                           AccountDomainInfo->DomainSid,
                           &AccountDomain);
    ok(Status == STATUS_SUCCESS,
       "SamOpenDomain(account domain) failed with status 0x%08lx\n", Status);

    /* The builtin domain must exist in the SAM */
    BuiltinSid = StringToSid(BUILTIN_DOMAIN_SID);
    if (BuiltinSid != NULL)
    {
        Status = SamOpenDomain(ServerHandle,
                               DOMAIN_READ | DOMAIN_LOOKUP,
                               BuiltinSid,
                               &BuiltinDomain);
        ok(Status == STATUS_SUCCESS,
           "SamOpenDomain(\\BUILTIN) failed with status 0x%08lx\n", Status);
    }

    if (BuiltinDomain != NULL)
    {
        /* The builtin domain name */
        CheckDomain(ServerHandle, BuiltinSid, L"Builtin");
    }

    /* Administrator (RID 500) and Guest (RID 501, disabled) */
    AdminSid = AppendRidToSid(AccountDomainInfo->DomainSid, DOMAIN_USER_RID_ADMIN);
    GuestSid = AppendRidToSid(AccountDomainInfo->DomainSid, DOMAIN_USER_RID_GUEST);
    if (AccountDomain != NULL)
    {
        CheckUser(AccountDomain, DOMAIN_USER_RID_ADMIN, L"Administrator", FALSE);
        CheckUser(AccountDomain, DOMAIN_USER_RID_GUEST, L"Guest", TRUE);
    }

    /* Administrators contains Administrator, Guests contains Guest */
    if (BuiltinDomain != NULL)
    {
        Status = SamOpenAlias(BuiltinDomain,
                              ALIAS_READ,
                              DOMAIN_ALIAS_RID_ADMINS,
                              &AliasHandle);
        ok(Status == STATUS_SUCCESS,
           "SamOpenAlias(Administrators) failed with status 0x%08lx\n", Status);
        if (NT_SUCCESS(Status))
        {
            Status = SamGetMembersInAlias(AliasHandle, &Members, &MemberCount);
            ok(Status == STATUS_SUCCESS,
               "SamGetMembersInAlias(Administrators) failed with status 0x%08lx\n",
               Status);
            if (NT_SUCCESS(Status))
            {
                ok(AdminSid != NULL && SidArrayContains(Members, MemberCount, AdminSid),
                   "Administrators does not contain Administrator\n");
                FreeMembers(Members, MemberCount);
                Members = NULL;
                MemberCount = 0;
            }

            SamCloseHandle(AliasHandle);
            AliasHandle = NULL;
        }

        Status = SamOpenAlias(BuiltinDomain,
                              ALIAS_READ,
                              DOMAIN_ALIAS_RID_GUESTS,
                              &AliasHandle);
        ok(Status == STATUS_SUCCESS,
           "SamOpenAlias(Guests) failed with status 0x%08lx\n", Status);
        if (NT_SUCCESS(Status))
        {
            Status = SamGetMembersInAlias(AliasHandle, &Members, &MemberCount);
            ok(Status == STATUS_SUCCESS,
               "SamGetMembersInAlias(Guests) failed with status 0x%08lx\n",
               Status);
            if (NT_SUCCESS(Status))
            {
                ok(GuestSid != NULL && SidArrayContains(Members, MemberCount, GuestSid),
                   "Guests does not contain Guest\n");
                FreeMembers(Members, MemberCount);
                Members = NULL;
                MemberCount = 0;
            }

            SamCloseHandle(AliasHandle);
            AliasHandle = NULL;
        }

        /* Users contains Interactive and Authenticated Users */
        Status = SamOpenAlias(BuiltinDomain,
                              ALIAS_READ,
                              DOMAIN_ALIAS_RID_USERS,
                              &AliasHandle);
        ok(Status == STATUS_SUCCESS,
           "SamOpenAlias(Users) failed with status 0x%08lx\n", Status);
        if (NT_SUCCESS(Status))
        {
            Status = SamGetMembersInAlias(AliasHandle, &Members, &MemberCount);
            ok(Status == STATUS_SUCCESS,
               "SamGetMembersInAlias(Users) failed with status 0x%08lx\n",
               Status);
            if (NT_SUCCESS(Status))
            {
                InteractiveSid = StringToSid(INTERACTIVE_SID);
                AuthenticatedSid = StringToSid(AUTHENTICATED_SID);
                ok(InteractiveSid != NULL &&
                   SidArrayContains(Members, MemberCount, InteractiveSid),
                   "Users does not contain Interactive\n");
                ok(AuthenticatedSid != NULL &&
                   SidArrayContains(Members, MemberCount, AuthenticatedSid),
                   "Users does not contain Authenticated Users\n");
                FreeMembers(Members, MemberCount);
                Members = NULL;
                MemberCount = 0;
            }

            SamCloseHandle(AliasHandle);
            AliasHandle = NULL;
        }
    }

    /* The LSA account objects and their rights */
    AdminGroupSid = StringToSid(L"S-1-5-32-544");
    if (AdminGroupSid != NULL)
    {
        CheckAccountRights(PolicyHandle, AdminGroupSid, L"Administrators",
                           AdminRights, ARRAYSIZE(AdminRights));
    }

    LocalServiceSid = StringToSid(L"S-1-5-19");
    NetworkServiceSid = StringToSid(L"S-1-5-20");
    ServiceSid = StringToSid(L"S-1-5-6");
    if (LocalServiceSid != NULL)
    {
        CheckAccountRights(PolicyHandle, LocalServiceSid, L"Local Service",
                           ServiceRights, ARRAYSIZE(ServiceRights));
    }
    if (NetworkServiceSid != NULL)
    {
        CheckAccountRights(PolicyHandle, NetworkServiceSid, L"Network Service",
                           ServiceRights, ARRAYSIZE(ServiceRights));
    }
    if (ServiceSid != NULL)
    {
        CheckAccountRights(PolicyHandle, ServiceSid, L"Service",
                           ServiceAccountRights, ARRAYSIZE(ServiceAccountRights));
    }

    /* The account domain name must equal the computer name */
    Error = RegOpenKeyExW(HKEY_LOCAL_MACHINE,
                          L"SYSTEM\\CurrentControlSet\\Control\\ComputerName\\ComputerName",
                          0,
                          KEY_QUERY_VALUE,
                          &ComputerNameKey);
    ok(Error == ERROR_SUCCESS,
       "RegOpenKeyExW(ComputerName) failed with error %ld\n", Error);
    if (Error == ERROR_SUCCESS)
    {
        Error = RegQueryValueExW(ComputerNameKey,
                                 L"ComputerName",
                                 NULL,
                                 &Type,
                                 (LPBYTE)ComputerName,
                                 &ComputerNameLength);
        RegCloseKey(ComputerNameKey);
        ok(Error == ERROR_SUCCESS && Type == REG_SZ,
           "RegQueryValueExW(ComputerName) failed with error %ld, type %lu\n",
           Error, Type);
        if (Error == ERROR_SUCCESS && Type == REG_SZ)
        {
            /* Drop the terminating null character, if it is present */
            if (ComputerNameLength >= sizeof(WCHAR) &&
                ComputerName[ComputerNameLength / sizeof(WCHAR) - 1] == UNICODE_NULL)
            {
                ComputerNameLength -= sizeof(WCHAR);
            }

            ok(AccountDomainInfo->DomainName.Length == ComputerNameLength &&
               !wcsncmp(AccountDomainInfo->DomainName.Buffer,
                        ComputerName,
                        ComputerNameLength / sizeof(WCHAR)),
               "Account domain name is '%wZ', expected the computer name '%ls'\n",
               &AccountDomainInfo->DomainName, ComputerName);
        }
    }

    /* Clean up */
    if (GuestSid != NULL)
        HeapFree(GetProcessHeap(), 0, GuestSid);
    if (AdminSid != NULL)
        HeapFree(GetProcessHeap(), 0, AdminSid);
    if (AdminGroupSid != NULL)
        LocalFree(AdminGroupSid);
    if (BuiltinSid != NULL)
        LocalFree(BuiltinSid);
    if (InteractiveSid != NULL)
        LocalFree(InteractiveSid);
    if (AuthenticatedSid != NULL)
        LocalFree(AuthenticatedSid);
    if (LocalServiceSid != NULL)
        LocalFree(LocalServiceSid);
    if (NetworkServiceSid != NULL)
        LocalFree(NetworkServiceSid);
    if (ServiceSid != NULL)
        LocalFree(ServiceSid);
    if (AccountDomain != NULL)
        SamCloseHandle(AccountDomain);
    if (BuiltinDomain != NULL)
        SamCloseHandle(BuiltinDomain);
    if (PolicyHandle != NULL)
        LsaClose(PolicyHandle);
    if (AccountDomainInfo != NULL)
        LsaFreeMemory(AccountDomainInfo);
    SamCloseHandle(ServerHandle);
}
