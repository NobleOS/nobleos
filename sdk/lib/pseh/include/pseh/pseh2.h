/*
	Copyright (c) 2008 KJK::Hyperion

	Permission is hereby granted, free of charge, to any person obtaining a
	copy of this software and associated documentation files (the "Software"),
	to deal in the Software without restriction, including without limitation
	the rights to use, copy, modify, merge, publish, distribute, sublicense,
	and/or sell copies of the Software, and to permit persons to whom the
	Software is furnished to do so, subject to the following conditions:

	The above copyright notice and this permission notice shall be included in
	all copies or substantial portions of the Software.

	THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
	IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
	FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
	AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
	LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
	FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
	DEALINGS IN THE SOFTWARE.
*/

#ifndef KJK_PSEH2_H_
#define KJK_PSEH2_H_

#define __USE_PSEH2__

#if defined(_USE_NATIVE_SEH) || defined(_MSC_VER)

#define _SEH2_TRY __try
#define _SEH2_FINALLY __finally
#define _SEH2_EXCEPT(...) __except(__VA_ARGS__)
#define _SEH2_END
#define _SEH2_GetExceptionInformation() (GetExceptionInformation())
#define _SEH2_GetExceptionCode() (GetExceptionCode())
#define _SEH2_AbnormalTermination() (AbnormalTermination())
#define _SEH2_YIELD(STMT_) STMT_
#define _SEH2_LEAVE __leave
#define _SEH2_VOLATILE

#define __endtry

#else

/*
 * Non-SEH fallback for host tools and host tests, which are built with the
 * native GCC or Clang on the build machine.  The scopes are emitted as plain
 * C so the code compiles; no exception is ever caught.
 */
#define _SEH2_Volatile0 0
#define _SEH2_VolatileExceptionCode 0

#define _SEH2_TRY                                   \
_Pragma("GCC diagnostic push")                      \
_Pragma("GCC diagnostic ignored \"-Wunused-label\"")\
{                                                   \
    __label__ __seh2_scope_end__;

#define _SEH2_FINALLY                               \
    __seh2_scope_end__:;                            \
    }                                               \
    if (1)                                          \
    {                                               \
        __label__ __seh2_scope_end__;

#define _SEH2_EXCEPT(...)                           \
    __seh2_scope_end__:;                            \
    }                                               \
    if (_SEH2_Volatile0 || (0 && (__VA_ARGS__)))    \
    {                                               \
        __label__ __seh2_scope_end__;

#define _SEH2_END                                   \
    __seh2_scope_end__:;                            \
    }                                               \
_Pragma("GCC diagnostic pop")

#define _SEH2_GetExceptionInformation() ((struct _EXCEPTION_POINTERS*)0)
#define _SEH2_GetExceptionCode() _SEH2_VolatileExceptionCode
#define _SEH2_AbnormalTermination() (0)
#define _SEH2_YIELD(STMT_) STMT_
#define _SEH2_LEAVE goto __seh2_scope_end__;
#define _SEH2_VOLATILE volatile

#ifndef __try // Conflict with GCC's x64 Linux STL, affects Clang on Linux x64 compilation as well
#define __try _SEH2_TRY
#define __except _SEH2_EXCEPT
#define __finally _SEH2_FINALLY
#define __endtry _SEH2_END
#define __leave _SEH2_LEAVE
#endif
#define _exception_code() 0
#define _exception_info() ((void*)0)

#endif

#endif /* !KJK_PSEH2_H_ */

/* EOF */
