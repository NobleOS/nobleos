/**
 * This file has no copyright assigned and is placed in the Public Domain.
 * This file is part of the w64 mingw-runtime package.
 * No warranty is given; refer to the file DISCLAIMER within this package.
 */
#ifndef _INC_SETJMPEX
#define _INC_SETJMPEX

#ifndef _WIN32
#error Only Win32 target is supported!
#endif

#if (defined(_X86_) && !defined(__x86_64))
  __declspec(noreturn) __MINGW_NOTHROW void __cdecl _longjmpex(jmp_buf _Buf,int _Value);
#define setjmp _setjmp
#define longjmp _longjmpex
#else
#ifdef setjmp
#undef setjmp
#endif
#define setjmp _setjmpex
#endif

#include <setjmp.h>

#if defined(__clang__) && !(defined(_X86_) && !defined(__x86_64))
/* clang-cl maps setjmp to _setjmpex, but this header did not declare it and
 * clang's MSVC-compatible builtin takes only the jump buffer. Matches the
 * declaration in the ReactOS msvcrt <setjmp.h>. */
int __cdecl _setjmpex(jmp_buf _Buf);
#endif
#endif
