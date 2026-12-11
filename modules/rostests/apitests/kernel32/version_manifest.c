/*
 * PROJECT:     NobleOS api tests
 * LICENSE:     LGPL-2.1-or-later (https://spdx.org/licenses/LGPL-2.1-or-later)
 * PURPOSE:     Checks the OS version reported to an application whose manifest
 *              declares Windows 10 support
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 *
 * This binary carries an embedded application manifest with the Windows 10
 * supportedOS GUID (see version10.manifest). It is started by the kernel32
 * Version test and exits with 0 when every check passes.
 */

#include <windows.h>
#include <versionhelpers.h>
#include <stdio.h>

#define REAL_MAJOR      10
#define REAL_MINOR      0
#define REAL_BUILD      19045
#define COMPAT_MAJOR    6
#define COMPAT_MINOR    2
#define COMPAT_BUILD    9200

typedef LONG (NTAPI *PRTL_GET_VERSION)(PVOID);

static int Failures;

#define CHECK(Condition, ...)           \
    do                                  \
    {                                   \
        if (!(Condition))               \
        {                               \
            printf("FAIL: " __VA_ARGS__); \
            printf("\n");               \
            Failures++;                 \
        }                               \
    } while (0)

static BOOL
CheckVersion(DWORD Major, DWORD Minor, DWORD Build)
{
    OSVERSIONINFOEXW Version;
    DWORDLONG ConditionMask = 0;

    ZeroMemory(&Version, sizeof(Version));
    Version.dwOSVersionInfoSize = sizeof(Version);
    Version.dwMajorVersion = Major;
    Version.dwMinorVersion = Minor;
    Version.dwBuildNumber = Build;

    ConditionMask = VerSetConditionMask(ConditionMask, VER_MAJORVERSION, VER_EQUAL);
    ConditionMask = VerSetConditionMask(ConditionMask, VER_MINORVERSION, VER_EQUAL);
    ConditionMask = VerSetConditionMask(ConditionMask, VER_BUILDNUMBER, VER_EQUAL);

    return VerifyVersionInfoW(&Version,
                              VER_MAJORVERSION | VER_MINORVERSION | VER_BUILDNUMBER,
                              ConditionMask);
}

int
main(void)
{
    OSVERSIONINFOEXW RtlVersion;
    OSVERSIONINFOEXW VersionEx;
    PRTL_GET_VERSION pRtlGetVersion;
    LONG Status;

    pRtlGetVersion = (PRTL_GET_VERSION)GetProcAddress(GetModuleHandleW(L"ntdll.dll"),
                                                      "RtlGetVersion");
    CHECK(pRtlGetVersion != NULL, "RtlGetVersion not found");

    /* The real version is unchanged by the manifest */
    ZeroMemory(&RtlVersion, sizeof(RtlVersion));
    RtlVersion.dwOSVersionInfoSize = sizeof(RtlVersion);
    if (pRtlGetVersion)
    {
        Status = pRtlGetVersion(&RtlVersion);
        CHECK(Status == 0, "RtlGetVersion returned 0x%lx", Status);
        CHECK(RtlVersion.dwMajorVersion == REAL_MAJOR &&
              RtlVersion.dwMinorVersion == REAL_MINOR &&
              RtlVersion.dwBuildNumber == REAL_BUILD,
              "RtlGetVersion returned %lu.%lu.%lu",
              RtlVersion.dwMajorVersion, RtlVersion.dwMinorVersion,
              RtlVersion.dwBuildNumber);
        CHECK(RtlVersion.szCSDVersion[0] == 0, "RtlGetVersion CSD version is not empty");
        CHECK(RtlVersion.wServicePackMajor == 0 &&
              RtlVersion.wServicePackMinor == 0,
              "RtlGetVersion service pack is %u.%u",
              RtlVersion.wServicePackMajor, RtlVersion.wServicePackMinor);
    }

    /* The manifest allows the compatibility-aware APIs to report Windows 10 */
    ZeroMemory(&VersionEx, sizeof(VersionEx));
    VersionEx.dwOSVersionInfoSize = sizeof(VersionEx);
    CHECK(GetVersionExW((LPOSVERSIONINFOW)&VersionEx), "GetVersionExW failed");
    CHECK(VersionEx.dwMajorVersion == REAL_MAJOR &&
          VersionEx.dwMinorVersion == REAL_MINOR &&
          VersionEx.dwBuildNumber == REAL_BUILD,
          "GetVersionExW returned %lu.%lu.%lu",
          VersionEx.dwMajorVersion, VersionEx.dwMinorVersion,
          VersionEx.dwBuildNumber);
    CHECK(VersionEx.dwPlatformId == VER_PLATFORM_WIN32_NT,
          "GetVersionExW platform is %lu", VersionEx.dwPlatformId);
    CHECK(VersionEx.szCSDVersion[0] == 0, "GetVersionExW CSD version is not empty");
    CHECK(VersionEx.wServicePackMajor == 0 && VersionEx.wServicePackMinor == 0,
          "GetVersionExW service pack is %u.%u",
          VersionEx.wServicePackMajor, VersionEx.wServicePackMinor);

    CHECK(GetVersion() == MAKELONG(MAKEWORD(REAL_MAJOR, REAL_MINOR), REAL_BUILD),
          "GetVersion returned 0x%08lx", GetVersion());

    CHECK(CheckVersion(REAL_MAJOR, REAL_MINOR, REAL_BUILD),
          "VerifyVersionInfo rejected %u.%u.%lu",
          REAL_MAJOR, REAL_MINOR, REAL_BUILD);
    CHECK(!CheckVersion(COMPAT_MAJOR, COMPAT_MINOR, COMPAT_BUILD),
          "VerifyVersionInfo accepted %u.%u.%lu",
          COMPAT_MAJOR, COMPAT_MINOR, COMPAT_BUILD);
    CHECK(GetLastError() == ERROR_OLD_WIN_VERSION,
          "VerifyVersionInfo set error %lu", GetLastError());

    CHECK(IsWindows10OrGreater(), "IsWindows10OrGreater returned FALSE");
    CHECK(IsWindows8OrGreater(), "IsWindows8OrGreater returned FALSE");

    return Failures ? 1 : 0;
}
