/*
 * COPYRIGHT:       See COPYING in the top level directory
 * PROJECT:         ReactOS system libraries
 * FILE:            dll/win32/kernel32/client/version.c
 * PURPOSE:         Version functions
 * PROGRAMMER:      Ariadne (ariadne@xs4all.nl)
                    Ged Murphy (gedmurphy@reactos.org)
 */

#include <k32.h>

#define NDEBUG
#include <debug.h>

/* GLOBALS ********************************************************************/

/*
 * Windows reports its real version through RtlGetVersion, but GetVersion,
 * GetVersionEx and VerifyVersionInfo only report the version the process
 * declares in the <supportedOS> elements of its application manifest. A
 * process without such elements is reported as Windows 8, no matter what
 * version the OS really is.
 */
typedef struct _SUPPORTED_OS_VERSION
{
    GUID Id;
    DWORD MajorVersion;
    DWORD MinorVersion;
    DWORD BuildNumber;
} SUPPORTED_OS_VERSION, *PSUPPORTED_OS_VERSION;

static const SUPPORTED_OS_VERSION SupportedOsVersions[] =
{
    /* Windows 10 */
    { { 0x8e0f7a12, 0xbfb3, 0x4fe8, { 0xb9, 0xa5, 0x48, 0xfd, 0x50, 0xa1, 0x5a, 0x9a } }, 10, 0, 19045 },
    /* Windows 8.1 */
    { { 0x1f676c76, 0x80e1, 0x4239, { 0x95, 0xbb, 0x83, 0xd0, 0xf6, 0xd0, 0xda, 0x78 } }, 6, 3, 9600 },
    /* Windows 8 */
    { { 0x4a2f28e3, 0x53b9, 0x4441, { 0xba, 0x9c, 0xd6, 0x9d, 0x4a, 0x4a, 0x6e, 0x38 } }, 6, 2, 9200 },
    /* Windows 7 */
    { { 0x35138b9a, 0x5d96, 0x4fbd, { 0x8e, 0x2d, 0xa2, 0x44, 0x02, 0x25, 0xf9, 0x3a } }, 6, 1, 7600 },
    /* Windows Vista */
    { { 0xe2011457, 0x1546, 0x43c5, { 0xa5, 0xfe, 0x00, 0x8d, 0xee, 0xe3, 0xd3, 0xf0 } }, 6, 0, 6000 }
};

/* Version returned by the compatibility-aware APIs, computed once per process */
static RTL_OSVERSIONINFOEXW CompatibleVersion;
static INIT_ONCE CompatibleVersionInitOnce = INIT_ONCE_STATIC_INIT;

/* PRIVATE FUNCTIONS **********************************************************/

static BOOL CALLBACK
BasepInitCompatibleVersion(IN PINIT_ONCE InitOnce,
                           IN PVOID Parameter,
                           OUT PVOID *Context)
{
    ACTIVATION_CONTEXT_COMPATIBILITY_INFORMATION *CompatInfo;
    PIMAGE_NT_HEADERS NtHeaders;
    SIZE_T Size = 0;
    ULONG i, j;
    NTSTATUS Status;

    /* Start with the real version of the system */
    CompatibleVersion.dwOSVersionInfoSize = sizeof(CompatibleVersion);
    RtlGetVersion((PRTL_OSVERSIONINFOW)&CompatibleVersion);

    /* Only versions from Windows 10 on are subject to the compatibility lie */
    if (CompatibleVersion.dwMajorVersion < 10)
        return TRUE;

    /*
     * Find the highest Windows version the process manifest declares support
     * for. The <supportedOS> elements are exposed as the process activation
     * context's compatibility information.
     */
    Status = RtlQueryInformationActivationContext(0,
                                                  NULL,
                                                  NULL,
                                                  CompatibilityInformationInActivationContext,
                                                  NULL,
                                                  0,
                                                  &Size);
    if (Status == STATUS_BUFFER_TOO_SMALL && Size != 0)
    {
        CompatInfo = RtlAllocateHeap(RtlGetProcessHeap(), 0, Size);
        if (CompatInfo)
        {
            Status = RtlQueryInformationActivationContext(0,
                                                          NULL,
                                                          NULL,
                                                          CompatibilityInformationInActivationContext,
                                                          CompatInfo,
                                                          Size,
                                                          &Size);
            if (NT_SUCCESS(Status))
            {
                for (i = 0; i < ARRAYSIZE(SupportedOsVersions); i++)
                {
                    for (j = 0; j < CompatInfo->ElementCount; j++)
                    {
                        if (CompatInfo->Elements[j].Type == ACTCTX_COMPATIBILITY_ELEMENT_TYPE_OS &&
                            IsEqualGUID(&CompatInfo->Elements[j].Id, &SupportedOsVersions[i].Id))
                        {
                            /* Windows 10 support means the real version is reported */
                            if (SupportedOsVersions[i].MajorVersion < 10)
                            {
                                CompatibleVersion.dwMajorVersion = SupportedOsVersions[i].MajorVersion;
                                CompatibleVersion.dwMinorVersion = SupportedOsVersions[i].MinorVersion;
                                CompatibleVersion.dwBuildNumber = SupportedOsVersions[i].BuildNumber;
                            }
                            RtlFreeHeap(RtlGetProcessHeap(), 0, CompatInfo);
                            return TRUE;
                        }
                    }
                }
            }

            RtlFreeHeap(RtlGetProcessHeap(), 0, CompatInfo);
        }
    }

    /*
     * No supportedOS element. Windows also looks at the OS version in the
     * image's PE optional header: a binary built for 6.3 or later is
     * reported as its own version instead of Windows 8.
     */
    NtHeaders = RtlImageNtHeader(NtCurrentPeb()->ImageBaseAddress);
    if (NtHeaders &&
        (NtHeaders->OptionalHeader.MajorOperatingSystemVersion > 6 ||
         (NtHeaders->OptionalHeader.MajorOperatingSystemVersion == 6 &&
          NtHeaders->OptionalHeader.MinorOperatingSystemVersion >= 3)))
    {
        /* A binary built for Windows 10 or later sees the real version */
        if (NtHeaders->OptionalHeader.MajorOperatingSystemVersion >= 10)
            return TRUE;

        CompatibleVersion.dwMajorVersion = 6;
        CompatibleVersion.dwMinorVersion = 3;
        CompatibleVersion.dwBuildNumber = 9600;
        return TRUE;
    }

    /* Otherwise Windows reports Windows 8 */
    CompatibleVersion.dwMajorVersion = 6;
    CompatibleVersion.dwMinorVersion = 2;
    CompatibleVersion.dwBuildNumber = 9200;

    return TRUE;
}

static PRTL_OSVERSIONINFOEXW
BasepGetCompatibleVersion(VOID)
{
    /* Compute the version the first time it is needed */
    InitOnceExecuteOnce(&CompatibleVersionInitOnce,
                        BasepInitCompatibleVersion,
                        NULL,
                        NULL);
    return &CompatibleVersion;
}

static BOOLEAN
BasepVerCompare(ULONG Left, ULONG Right, UCHAR Condition)
{
    switch (Condition)
    {
        case VER_EQUAL:
            return (Left == Right);
        case VER_GREATER:
            return (Left > Right);
        case VER_GREATER_EQUAL:
            return (Left >= Right);
        case VER_LESS:
            return (Left < Right);
        case VER_LESS_EQUAL:
            return (Left <= Right);
        default:
            break;
    }
    return FALSE;
}

static UCHAR
BasepVerGetCondition(ULONGLONG ConditionMask, ULONG TypeMask)
{
    UCHAR Condition = 0;

    if (TypeMask & VER_PRODUCT_TYPE)
        Condition |= ConditionMask >> (7 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_SUITENAME)
        Condition |= ConditionMask >> (6 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_PLATFORMID)
        Condition |= ConditionMask >> (3 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_BUILDNUMBER)
        Condition |= ConditionMask >> (2 * VER_NUM_BITS_PER_CONDITION_MASK);
    /*
     * Choose the comparison operator over the lexicographical order of the
     * four version fields (major, minor, service pack major, service pack
     * minor); the 'else if' instructions must stay in this order.
     */
    else if (TypeMask & VER_MAJORVERSION)
        Condition |= ConditionMask >> (1 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_MINORVERSION)
        Condition |= ConditionMask >> (0 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_SERVICEPACKMAJOR)
        Condition |= ConditionMask >> (5 * VER_NUM_BITS_PER_CONDITION_MASK);
    else if (TypeMask & VER_SERVICEPACKMINOR)
        Condition |= ConditionMask >> (4 * VER_NUM_BITS_PER_CONDITION_MASK);

    Condition &= VER_CONDITION_MASK;

    return Condition;
}

/*
 * The RTL version of this function compares against the real version of the
 * system. VerifyVersionInfo must compare against the version the process
 * manifest allows us to report instead, so the checks are repeated here.
 */
static NTSTATUS
BasepVerifyVersionInfo(IN PRTL_OSVERSIONINFOEXW VersionInfo,
                       IN ULONG TypeMask,
                       IN ULONGLONG ConditionMask)
{
    RTL_OSVERSIONINFOEXW Version = *BasepGetCompatibleVersion();
    BOOLEAN Comparison, DoNextCheck;
    UCHAR Condition;

    if (!TypeMask || !ConditionMask)
        return STATUS_INVALID_PARAMETER;

    if (TypeMask & VER_PRODUCT_TYPE)
    {
        Comparison = BasepVerCompare(Version.wProductType,
                                     VersionInfo->wProductType,
                                     BasepVerGetCondition(ConditionMask, VER_PRODUCT_TYPE));
        if (!Comparison)
            return STATUS_REVISION_MISMATCH;
    }

    if (TypeMask & VER_SUITENAME)
    {
        switch (BasepVerGetCondition(ConditionMask, VER_SUITENAME))
        {
            case VER_AND:
                if ((VersionInfo->wSuiteMask & Version.wSuiteMask) != VersionInfo->wSuiteMask)
                    return STATUS_REVISION_MISMATCH;
                break;

            case VER_OR:
                if (!(VersionInfo->wSuiteMask & Version.wSuiteMask) && VersionInfo->wSuiteMask)
                    return STATUS_REVISION_MISMATCH;
                break;

            default:
                return STATUS_INVALID_PARAMETER;
        }
    }

    if (TypeMask & VER_PLATFORMID)
    {
        Comparison = BasepVerCompare(Version.dwPlatformId,
                                     VersionInfo->dwPlatformId,
                                     BasepVerGetCondition(ConditionMask, VER_PLATFORMID));
        if (!Comparison)
            return STATUS_REVISION_MISMATCH;
    }

    if (TypeMask & VER_BUILDNUMBER)
    {
        Comparison = BasepVerCompare(Version.dwBuildNumber,
                                     VersionInfo->dwBuildNumber,
                                     BasepVerGetCondition(ConditionMask, VER_BUILDNUMBER));
        if (!Comparison)
            return STATUS_REVISION_MISMATCH;
    }

    DoNextCheck = TRUE;
    Condition = VER_EQUAL;

    if (TypeMask & VER_MAJORVERSION)
    {
        Condition = BasepVerGetCondition(ConditionMask, VER_MAJORVERSION);
        DoNextCheck = (VersionInfo->dwMajorVersion == Version.dwMajorVersion);
        Comparison = BasepVerCompare(Version.dwMajorVersion,
                                     VersionInfo->dwMajorVersion,
                                     Condition);

        if (!Comparison && !DoNextCheck)
            return STATUS_REVISION_MISMATCH;
    }

    if (DoNextCheck)
    {
        if (TypeMask & VER_MINORVERSION)
        {
            if (Condition == VER_EQUAL)
                Condition = BasepVerGetCondition(ConditionMask, VER_MINORVERSION);

            DoNextCheck = (VersionInfo->dwMinorVersion == Version.dwMinorVersion);
            Comparison = BasepVerCompare(Version.dwMinorVersion,
                                         VersionInfo->dwMinorVersion,
                                         Condition);

            if (!Comparison && !DoNextCheck)
                return STATUS_REVISION_MISMATCH;
        }

        if (DoNextCheck && (TypeMask & VER_SERVICEPACKMAJOR))
        {
            if (Condition == VER_EQUAL)
                Condition = BasepVerGetCondition(ConditionMask, VER_SERVICEPACKMAJOR);

            DoNextCheck = (VersionInfo->wServicePackMajor == Version.wServicePackMajor);
            Comparison = BasepVerCompare(Version.wServicePackMajor,
                                         VersionInfo->wServicePackMajor,
                                         Condition);

            if (!Comparison && !DoNextCheck)
                return STATUS_REVISION_MISMATCH;

            if (DoNextCheck && (TypeMask & VER_SERVICEPACKMINOR))
            {
                if (Condition == VER_EQUAL)
                    Condition = BasepVerGetCondition(ConditionMask, VER_SERVICEPACKMINOR);

                Comparison = BasepVerCompare(Version.wServicePackMinor,
                                             VersionInfo->wServicePackMinor,
                                             Condition);

                if (!Comparison)
                    return STATUS_REVISION_MISMATCH;
            }
        }
    }

    return STATUS_SUCCESS;
}

/* FUNCTIONS ******************************************************************/

/*
 * @implemented
 */
DWORD
WINAPI
GetVersion(VOID)
{
    RTL_OSVERSIONINFOEXW Version = *BasepGetCompatibleVersion();

    return MAKELONG(MAKEWORD(Version.dwMajorVersion, Version.dwMinorVersion),
                    (Version.dwPlatformId ^ 2) << 14) |
           (LOWORD(Version.dwBuildNumber) << 16);
}

/*
 * @implemented
 */
BOOL
WINAPI
GetVersionExW(IN LPOSVERSIONINFOW lpVersionInformation)
{
    RTL_OSVERSIONINFOEXW Version;
    LPOSVERSIONINFOEXW lpVersionInformationEx;

    if ((lpVersionInformation->dwOSVersionInfoSize != sizeof(OSVERSIONINFOW)) &&
        (lpVersionInformation->dwOSVersionInfoSize != sizeof(OSVERSIONINFOEXW)))
    {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return FALSE;
    }

    /* Get the version the process manifest allows us to report */
    Version = *BasepGetCompatibleVersion();

    lpVersionInformation->dwMajorVersion = Version.dwMajorVersion;
    lpVersionInformation->dwMinorVersion = Version.dwMinorVersion;
    lpVersionInformation->dwBuildNumber = Version.dwBuildNumber;
    lpVersionInformation->dwPlatformId = Version.dwPlatformId;
    wcscpy(lpVersionInformation->szCSDVersion, Version.szCSDVersion);

    if (lpVersionInformation->dwOSVersionInfoSize == sizeof(OSVERSIONINFOEXW))
    {
        lpVersionInformationEx = (PVOID)lpVersionInformation;
        lpVersionInformationEx->wServicePackMajor = Version.wServicePackMajor;
        lpVersionInformationEx->wServicePackMinor = Version.wServicePackMinor;
        lpVersionInformationEx->wSuiteMask = Version.wSuiteMask;
        lpVersionInformationEx->wProductType = Version.wProductType;
        lpVersionInformationEx->wReserved = 0;
    }

    return TRUE;
}

/*
 * @implemented
 */
BOOL
WINAPI
GetVersionExA(IN LPOSVERSIONINFOA lpVersionInformation)
{
    OSVERSIONINFOEXW VersionInformation;
    LPOSVERSIONINFOEXA lpVersionInformationEx;
    UNICODE_STRING CsdVersionW;
    NTSTATUS Status;
    ANSI_STRING CsdVersionA;

    if ((lpVersionInformation->dwOSVersionInfoSize != sizeof(OSVERSIONINFOA)) &&
        (lpVersionInformation->dwOSVersionInfoSize != sizeof(OSVERSIONINFOEXA)))
    {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return FALSE;
    }

    VersionInformation.dwOSVersionInfoSize = sizeof(OSVERSIONINFOEXW);

    if (!GetVersionExW((LPOSVERSIONINFOW)&VersionInformation)) return FALSE;

    /* Copy back fields that match both supported structures */
    lpVersionInformation->dwMajorVersion = VersionInformation.dwMajorVersion;
    lpVersionInformation->dwMinorVersion = VersionInformation.dwMinorVersion;
    lpVersionInformation->dwBuildNumber = VersionInformation.dwBuildNumber;
    lpVersionInformation->dwPlatformId = VersionInformation.dwPlatformId;

    if (lpVersionInformation->dwOSVersionInfoSize == sizeof(OSVERSIONINFOEXA))
    {
        lpVersionInformationEx = (PVOID)lpVersionInformation;
        lpVersionInformationEx->wServicePackMajor = VersionInformation.wServicePackMajor;
        lpVersionInformationEx->wServicePackMinor = VersionInformation.wServicePackMinor;
        lpVersionInformationEx->wSuiteMask = VersionInformation.wSuiteMask;
        lpVersionInformationEx->wProductType = VersionInformation.wProductType;
        lpVersionInformationEx->wReserved = VersionInformation.wReserved;
    }

    /* Convert the CSD string */
    RtlInitEmptyAnsiString(&CsdVersionA,
                           lpVersionInformation->szCSDVersion,
                           sizeof(lpVersionInformation->szCSDVersion));
    RtlInitUnicodeString(&CsdVersionW, VersionInformation.szCSDVersion);
    Status = RtlUnicodeStringToAnsiString(&CsdVersionA, &CsdVersionW, FALSE);
    return (NT_SUCCESS(Status));
}

/*
 * @implemented
 */
BOOL
WINAPI
VerifyVersionInfoW(IN LPOSVERSIONINFOEXW lpVersionInformation,
                   IN DWORD dwTypeMask,
                   IN DWORDLONG dwlConditionMask)
{
    NTSTATUS Status;

    Status = BasepVerifyVersionInfo((PRTL_OSVERSIONINFOEXW)lpVersionInformation,
                                    dwTypeMask,
                                    dwlConditionMask);
    switch (Status)
    {
        case STATUS_INVALID_PARAMETER:
            SetLastError(ERROR_BAD_ARGUMENTS);
            return FALSE;

        case STATUS_REVISION_MISMATCH:
            if (lpVersionInformation)
            {
                DPRINT1("VerifyVersionInfo -- Version mismatch(%d.%d.%d:%d)\n",
                        (dwTypeMask & VER_MAJORVERSION) ? lpVersionInformation->dwMajorVersion : -1,
                        (dwTypeMask & VER_MINORVERSION) ? lpVersionInformation->dwMinorVersion : -1,
                        (dwTypeMask & VER_BUILDNUMBER) ? lpVersionInformation->dwBuildNumber : -1,
                        (dwTypeMask & VER_PLATFORMID) ? lpVersionInformation->dwPlatformId : -1);
            }
            else
            {
                DPRINT1("VerifyVersionInfo -- Version mismatch(NULL)\n");
            }
            SetLastError(ERROR_OLD_WIN_VERSION);
            return FALSE;

        default:
            /* BasepVerifyVersionInfo shouldn't report any other failure code! */
            ASSERT(NT_SUCCESS(Status));
            return TRUE;
    }
}
