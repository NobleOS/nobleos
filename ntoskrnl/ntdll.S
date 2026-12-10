
#include <syscalls.inc>

/* This file only has the NT5 syscalls */
#define SYSFUNCS_NT5_ONLY


.code

#define SVC_(name, argcount) STUB_U name, argcount

#include <sysfuncs.h>

END
