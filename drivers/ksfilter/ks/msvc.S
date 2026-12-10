
#if defined(_M_ARM64)

#else

#include <asm.inc>

.code

#ifdef _USE_ML
MACRO(DEFINE_ALIAS, alias, orig)
EXTERN &orig:PROC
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

EXTERN IIndirectedUnknown_fnRelease:PROC
#ifdef _USE_ML
PUBLIC ?NonDelegatedRelease@CBaseUnknown@@UAGKXZ
?NonDelegatedRelease@CBaseUnknown@@UAGKXZ:
#else
PUBLIC "?NonDelegatedRelease@CBaseUnknown@@UAGKXZ"
"?NonDelegatedRelease@CBaseUnknown@@UAGKXZ":
#endif
    jmp IIndirectedUnknown_fnRelease

DEFINE_ALIAS ??0CBaseUnknown@@QAE@ABU_GUID@@PAUIUnknown@@@Z, CBaseUnknown_ConstructorWithGUID
DEFINE_ALIAS ??0CBaseUnknown@@QAE@PAUIUnknown@@@Z, CBaseUnknown_Constructor
DEFINE_ALIAS ??1CBaseUnknown@@UAE@XZ, CBaseUnknown_DefaultDestructor
DEFINE_ALIAS ??_FCBaseUnknown@@QAEXXZ, CBaseUnknown_Destructor
DEFINE_ALIAS ?IndirectedAddRef@CBaseUnknown@@UAGKXZ, IIndirectedUnknown_fnAddRef
DEFINE_ALIAS ?IndirectedQueryInterface@CBaseUnknown@@UAGJABU_GUID@@PAPAX@Z, IIndirectedUnknown_fnQueryInterface
DEFINE_ALIAS ?IndirectedRelease@CBaseUnknown@@UAGKXZ, IIndirectedUnknown_fnRelease
DEFINE_ALIAS ?NonDelegatedAddRef@CBaseUnknown@@UAGKXZ, INonDelegatedUnknown_fnAddRef
DEFINE_ALIAS ?NonDelegatedQueryInterface@CBaseUnknown@@UAGJABU_GUID@@PAPAX@Z, INonDelegatedUnknown_fnQueryInterface
#endif

    END
