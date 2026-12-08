
#include <asm.inc>

.code64
.align 4

#ifdef _USE_ML
MACRO(DEFINE_ALIAS, alias, orig)
EXTERN &orig : PROC
ALIAS <&alias> = <&orig>
ENDM
#elif defined(__clang__)
MACRO(DEFINE_ALIAS, alias, orig)
.weak "\alias"
.set "\alias", "\orig"
ENDM
#else
MACRO(DEFINE_ALIAS, alias, orig)
.weakref \alias, \orig
ENDM
#endif

// These are the same
DEFINE_ALIAS __CxxFrameHandler3, __CxxFrameHandler

END
