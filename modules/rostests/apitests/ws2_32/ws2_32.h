/*
 * PROJECT:     ws2_32.dll API tests
 * LICENSE:     GPLv2 or any later version
 * FILE:        apitests/ws2_32/ws2_32.h
 * PURPOSE:     Main header file
 * COPYRIGHT:   Copyright 2008 Colin Finck <mail@colinfinck.de>
 */

#ifndef _WS2_32_APITESTS_H
#define _WS2_32_APITESTS_H

#include <ntstatus.h>
#include <stdio.h>

#define WIN32_NO_STATUS
#define _INC_WINDOWS
#define COM_NO_WINDOWS_H

#include <apitest.h>
#include <ws2tcpip.h>
#include <iphlpapi.h>
#include <ndk/rtlfuncs.h>
#include <ndk/mmfuncs.h>

/* Simple macro for executing a socket command and doing cleanup operations in case of a failure */
#define SCKTEST(_cmd_) \
    iResult = _cmd_; \
    ok(iResult != SOCKET_ERROR, "iResult = %d\n", iResult); \
    if(iResult == SOCKET_ERROR) \
    { \
        printf("Winsock error code is %u\n", WSAGetLastError()); \
        closesocket(sck); \
        WSACleanup(); \
        return 0; \
    }

/* helpers.c */
int CreateSocket(SOCKET* sck);
int ConnectToReactOSWebsite(SOCKET sck);
int GetRequestAndWait(SOCKET sck);

/*
 * Returns the first non-loopback IPv4 address of a local adapter as a string.
 *
 * These tests used to resolve gethostname() with gethostbyname() to find a
 * local address to bind to. The value of gethostname() is just the "Hostname"
 * value under Services\Tcpip\Parameters; it is not required to be a valid DNS
 * name or to be present in any host database (see the gethostbyname and
 * gethostname documentation on learn.microsoft.com). Any test that changed
 * that registry value could therefore make an unrelated bind test fail.
 * Querying the adapter table gives the address this machine actually owns.
 */
static __inline BOOL
GetLocalIpv4Address(PCHAR Buffer, SIZE_T BufferSize)
{
    PIP_ADAPTER_ADDRESSES Addresses = NULL, Adapter;
    IP_ADAPTER_UNICAST_ADDRESS *Unicast;
    ULONG Size = 0;
    DWORD Error;
    BOOL Found = FALSE;

    if (!Buffer || !BufferSize)
        return FALSE;
    Buffer[0] = ANSI_NULL;

    Error = GetAdaptersAddresses(AF_INET,
                                 GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST |
                                 GAA_FLAG_SKIP_DNS_SERVER | GAA_FLAG_SKIP_FRIENDLY_NAME,
                                 NULL, NULL, &Size);
    if (Error != ERROR_BUFFER_OVERFLOW)
        return FALSE;

    Addresses = HeapAlloc(GetProcessHeap(), 0, Size);
    if (!Addresses)
        return FALSE;

    Error = GetAdaptersAddresses(AF_INET,
                                 GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST |
                                 GAA_FLAG_SKIP_DNS_SERVER | GAA_FLAG_SKIP_FRIENDLY_NAME,
                                 NULL, Addresses, &Size);
    if (Error == NO_ERROR)
    {
        for (Adapter = Addresses; Adapter && !Found; Adapter = Adapter->Next)
        {
            for (Unicast = Adapter->FirstUnicastAddress; Unicast; Unicast = Unicast->Next)
            {
                SOCKADDR_IN *Address = (SOCKADDR_IN *)Unicast->Address.lpSockaddr;

                if (!Address || Address->sin_family != AF_INET)
                    continue;
                if (Address->sin_addr.S_un.S_addr == htonl(INADDR_LOOPBACK))
                    continue;

                strncpy(Buffer, inet_ntoa(Address->sin_addr), BufferSize - 1);
                Buffer[BufferSize - 1] = ANSI_NULL;
                Found = TRUE;
                break;
            }
        }
    }

    HeapFree(GetProcessHeap(), 0, Addresses);
    return Found;
}

/* ws2_32.c */
extern HANDLE g_hHeap;

#endif /* !_WS2_32_APITESTS_H */
