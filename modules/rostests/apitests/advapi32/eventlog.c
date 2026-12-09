/*
 * PROJECT:         ReactOS api tests
 * LICENSE:         GPLv2+ - See COPYING in the top level directory
 * PURPOSE:         Supplemental tests for Winetests' Event Logging functions
 * PROGRAMMER:      Hermes Belusca-Maito
 */

#include "precomp.h"

/*
 * ReadEventLog returns ERROR_INSUFFICIENT_BUFFER with the required size when
 * the buffer is too small for the next record. A sequential backwards read
 * must then continue from where the previous read stopped and, once the
 * oldest record has been returned, report ERROR_HANDLE_EOF instead of
 * starting over at the newest record.
 */
static VOID
TestReadEventLogBackwards(VOID)
{
    static const char Data[] = "test";
    HANDLE hEventLog;
    BYTE SmallBuffer[sizeof(EVENTLOGRECORD)];
    BYTE *Buffer;
    DWORD BufferSize, Needed, Read, Count, i;
    DWORD LastRecordNumber = 0;
    BOOL Ret;

    hEventLog = OpenEventLogW(NULL, L"Application");
    ok(hEventLog != NULL, "OpenEventLogW(NULL, L\"Application\") failed with error %lu\n", GetLastError());
    if (!hEventLog)
        return;

    ok(ClearEventLogW(hEventLog, NULL), "ClearEventLogW failed with error %lu\n", GetLastError());

    for (i = 0; i < 4; i++)
    {
        Ret = ReportEventW(hEventLog, EVENTLOG_INFORMATION_TYPE, 1, 1,
                           NULL, 0, sizeof(Data), NULL, (PVOID)Data);
        ok(Ret, "ReportEventW(%lu) failed with error %lu\n", i, GetLastError());
    }

    Count = 0;
    ok(GetNumberOfEventLogRecords(hEventLog, &Count),
       "GetNumberOfEventLogRecords failed with error %lu\n", GetLastError());
    if (!Count)
    {
        skip("Could not add records to the Application log\n");
        ClearEventLogW(hEventLog, NULL);
        CloseEventLog(hEventLog);
        return;
    }

    /* A buffer that is too small for the record must report the needed size. */
    Read = Needed = 0;
    SetLastError(0xdeadbeef);
    Ret = ReadEventLogW(hEventLog,
                        EVENTLOG_SEQUENTIAL_READ | EVENTLOG_BACKWARDS_READ,
                        0, SmallBuffer, sizeof(SmallBuffer), &Read, &Needed);
    ok(!Ret, "ReadEventLogW with a too small buffer succeeded\n");
    ok(GetLastError() == ERROR_INSUFFICIENT_BUFFER,
       "Expected ERROR_INSUFFICIENT_BUFFER, got %lu\n", GetLastError());
    ok(Needed > sizeof(SmallBuffer),
       "Expected a needed size larger than %lu, got %lu\n",
       (DWORD)sizeof(SmallBuffer), Needed);
    ok(Read == 0, "Expected no bytes read, got %lu\n", Read);

    if (Needed < sizeof(EVENTLOGRECORD))
        Needed = sizeof(EVENTLOGRECORD);
    BufferSize = Needed;
    Buffer = HeapAlloc(GetProcessHeap(), 0, BufferSize);
    ok(Buffer != NULL, "Failed to allocate %lu bytes\n", BufferSize);
    if (!Buffer)
    {
        CloseEventLog(hEventLog);
        return;
    }

    /* Retrying with the reported size must return the record. */
    Read = Needed = 0;
    SetLastError(0xdeadbeef);
    Ret = ReadEventLogW(hEventLog,
                        EVENTLOG_SEQUENTIAL_READ | EVENTLOG_BACKWARDS_READ,
                        0, Buffer, BufferSize, &Read, &Needed);
    ok(Ret, "ReadEventLogW with the reported size failed with error %lu\n", GetLastError());
    if (!Ret)
    {
        HeapFree(GetProcessHeap(), 0, Buffer);
        CloseEventLog(hEventLog);
        return;
    }
    ok(Read >= sizeof(EVENTLOGRECORD), "Expected at least %lu bytes read, got %lu\n",
       (DWORD)sizeof(EVENTLOGRECORD), Read);
    ok(Needed == 0, "Expected 0 bytes needed, got %lu\n", Needed);

    /*
     * Keep reading backwards until the service reports the end of the log.
     * The record numbers must strictly decrease: a wrap-around shows up as a
     * jump back to the newest record.
     */
    i = 1;
    for (;;)
    {
        EVENTLOGRECORD *Record;

        Read = Needed = 0;
        SetLastError(0xdeadbeef);
        Ret = ReadEventLogW(hEventLog,
                            EVENTLOG_SEQUENTIAL_READ | EVENTLOG_BACKWARDS_READ,
                            0, Buffer, BufferSize, &Read, &Needed);
        if (!Ret)
        {
            if (GetLastError() == ERROR_INSUFFICIENT_BUFFER)
            {
                BYTE *NewBuffer;

                if (Needed < sizeof(EVENTLOGRECORD))
                    Needed = sizeof(EVENTLOGRECORD);
                NewBuffer = HeapReAlloc(GetProcessHeap(), 0, Buffer, Needed);
                ok(NewBuffer != NULL, "Failed to grow the buffer to %lu bytes\n", Needed);
                if (!NewBuffer)
                    break;
                Buffer = NewBuffer;
                BufferSize = Needed;
                continue;
            }
            break;
        }

        i++;
        ok(Read >= sizeof(EVENTLOGRECORD), "Expected at least %lu bytes read, got %lu\n",
           (DWORD)sizeof(EVENTLOGRECORD), Read);
        if (Read < sizeof(EVENTLOGRECORD))
            break;

        Record = (EVENTLOGRECORD *)Buffer;
        if (LastRecordNumber)
        {
            ok(Record->RecordNumber < LastRecordNumber,
               "Record numbers are not decreasing: %lu after %lu\n",
               Record->RecordNumber, LastRecordNumber);
            if (Record->RecordNumber >= LastRecordNumber)
                break;
        }
        LastRecordNumber = Record->RecordNumber;

        if (i > Count + 8)
        {
            ok(0, "Read %lu records from a log of %lu; the read wrapped around\n",
               i, Count);
            break;
        }
    }

    ok(!Ret && GetLastError() == ERROR_HANDLE_EOF,
       "Expected ERROR_HANDLE_EOF at the end of the log, got %lu\n", GetLastError());

    HeapFree(GetProcessHeap(), 0, Buffer);
    ClearEventLogW(hEventLog, NULL);
    CloseEventLog(hEventLog);
}

START_TEST(eventlog_supp)
{
    static struct
    {
        /* Input */
        ULONG MaxDataSize;

        /* Output for Windows <= 2k3 | Windows Vista+ (or "old" ReactOS) */
        struct
        {
            BOOL  Success;
            DWORD LastError;
        } Result[2];
    } Tests[] =
    {
        /*
         * Tests for the different RPC boundaries on Windows.
         * See also the "ReportEvent" API on MSDN, section "Return value", at:
         * https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-reporteventa
         * for more details.
         */
        { 0xF000, { {TRUE, ERROR_SUCCESS}, {TRUE , ERROR_SUCCESS} } },
        { 0xF001, { {TRUE, ERROR_SUCCESS}, {FALSE, RPC_S_INVALID_BOUND} } },

        { 0x3FF66, { {TRUE, ERROR_SUCCESS}, {FALSE, RPC_S_INVALID_BOUND} } },
        { 0x3FF67, { {TRUE, ERROR_SUCCESS}, {FALSE, RPC_S_INVALID_BOUND} } },
        { 0x3FF68, { {TRUE, ERROR_SUCCESS}, {FALSE, RPC_S_INVALID_BOUND} } },

        /* Show that the maximum data size for an event can be as big as 0x3FFFF */
        { 0x3FFFE, { {TRUE, ERROR_SUCCESS /* or FALSE, ERROR_INVALID_PARAMETER on Win2k3 */}, {FALSE, RPC_S_INVALID_BOUND} } },
        { 0x3FFFF, { {TRUE, ERROR_SUCCESS /* or FALSE, ERROR_INVALID_PARAMETER on Win2k3 */}, {FALSE, RPC_S_INVALID_BOUND} } },
        { 0x40000, { {FALSE, RPC_X_BAD_STUB_DATA}, {FALSE, RPC_S_INVALID_BOUND} } },
    };

    UINT i;
    BOOL Success;
    DWORD LastError;
    HANDLE hEventLog;
    PVOID Data;

    TestReadEventLogBackwards();

    /* We use the "Application" log for the different tests! */
    hEventLog = OpenEventLogW(NULL, L"Application");
    ok(hEventLog != NULL, "OpenEventLogW(NULL, L\"Application\") failed with error %lu\n", GetLastError());
    if (!hEventLog)
        return;

    for (i = 0; i < ARRAYSIZE(Tests); ++i)
    {
        Data = HeapAlloc(GetProcessHeap(), 0, Tests[i].MaxDataSize);
        ok(Data != NULL, "Failed to allocate memory for data of size %lu\n", Tests[i].MaxDataSize);
        if (Data)
        {
            RtlFillMemory(Data, Tests[i].MaxDataSize, 0xCA);

            ClearEventLog(hEventLog, NULL);

            SetLastError(ERROR_SUCCESS);
            Success = ReportEventW(hEventLog, EVENTLOG_INFORMATION_TYPE, 1, 1, NULL, 0, Tests[i].MaxDataSize, NULL, Data);
            LastError = GetLastError();
            /* Small adjustment */
            if (LastError == ERROR_ENVVAR_NOT_FOUND)
                LastError = ERROR_SUCCESS;

            ok( ( (Success == Tests[i].Result[0].Success) && (LastError == Tests[i].Result[0].LastError) ) ||
                broken( (Success == FALSE) && (LastError == ERROR_INVALID_PARAMETER) /* For Win2k3, see above */) // ||
                // broken( (Success == Tests[i].Result[1].Success) && (LastError == Tests[i].Result[1].LastError) /* For Vista+ */)
                ,
               "ReportEventW(%u) returned 0x%x with last error %lu, expected %s with last error %lu\n",
               i, Success, LastError, (Tests[i].Result[0].Success ? "TRUE" : "FALSE"), Tests[i].Result[0].LastError);

            HeapFree(GetProcessHeap(), 0, Data);
        }
    }

    ClearEventLog(hEventLog, NULL);

    CloseEventLog(hEventLog);
}
