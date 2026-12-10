//
// __report_gsfailure.c
//
//      Copyright (c) 2024 Timo Kreuzer
//
// Implementation of __report_gsfailure.
//
// SPDX-License-Identifier: MIT
//

#include <intrin.h>
#include <ntrtl.h>

__declspec(noreturn) void __cdecl __report_gsfailure(_In_ uintptr_t _StackCookie)
{
    __fastfail(FAST_FAIL_STACK_COOKIE_CHECK_FAILURE);
}
