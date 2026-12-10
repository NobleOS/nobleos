# NobleOS coding style

NobleOS has three kinds of code, and each keeps its own style:

| Code | Style | Where |
|---|---|---|
| C and NT code: the kernel, HAL, drivers, ntdll, native and Win32 components written by ReactOS or NobleOS | **NT style** (this document) | everywhere, unless one of the rows below applies |
| New C++ components in upper user mode (services, conhost, shell, apps) | **Auxid style** ([Auxid](https://github.com/auxid-org/Auxid)'s `.clang-format` and `.clang-tidy`) | directories that carry Auxid's config files |
| Wine and other third-party code | **its upstream style**, never reformatted | Wine-synced modules (`media/doc/WINESYNC.txt`), and directories listed as third-party |

The NT style below builds on the [ReactOS coding style](https://github.com/reactos/reactos/blob/master/CODING_STYLE.md), which most existing code follows.

## Tools decide formatting

Formatting is whatever `clang-format` produces with the repository's `.clang-format`. Don't argue with it by hand, and don't add `// clang-format off` without a reason in the comment.

- CI checks formatting **on changed lines only** (`clang-format-diff`). About one line in five of existing ReactOS code differs from the profile; that code is formatted when it's next changed, or by a separate mechanical commit.
- Never reformat a whole file in the same commit as a code change. A formatting-only commit is mechanical: it carries a `Mechanical:` trailer with the exact command, and is listed in `.git-blame-ignore-revs`.

What the profile does:
- 4 spaces, no tabs, at most 100 columns.
- Braces on their own lines (Allman). `case` labels are indented.
- The return type and calling convention go on one line, the function name on the next:

  ```c
  NTSTATUS NTAPI
  NtCreateAlpcPort(_Out_ PHANDLE PortHandle,
                   _In_opt_ POBJECT_ATTRIBUTES ObjectAttributes,
                   _In_opt_ PALPC_PORT_ATTRIBUTES PortAttributes)
  {
      return STATUS_NOT_IMPLEMENTED;
  }
  ```

- A short `if` without `else` may stay on one line: `if (!Object) return FALSE;`
- `#include` order is never changed by the tool, because NT headers depend on it.

## Static analysis and lint checks

CI runs two kinds of check on every pull request. Both fail on any finding, and
both leave Wine and third-party code alone.

**clang-tidy on changed lines.** `.clang-tidy` holds the check list and sets
`WarningsAsErrors: '*'`. The job lints only the C and C++ lines a pull request
changes, so untouched code does not have to be cleaned up first. A check that
only fires on a deliberate NT idiom is disabled in `.clang-tidy` with a comment
and an example.

To reproduce the job locally you need a configured and built Debug tree with a
compile database:

```sh
cmake --preset amd64-clang-cl -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build --preset amd64-clang-cl-debug --target testcd -j "$(nproc)"
```

Then run the same helper CI uses, from inside the pinned toolchain container
(the compile database names the tree as `/src`):

```sh
# The uncommitted change:
docker run --rm -v "$PWD:/src" -w /src ghcr.io/nobleos/toolchain:latest \
    tools/testing/run-clang-tidy.py

# The commits on a branch since it left main:
docker run --rm -v "$PWD:/src" -w /src ghcr.io/nobleos/toolchain:latest \
    tools/testing/run-clang-tidy.py --base origin/main
```

The helper writes a Debug-only compile database under `out/clang-tidy/` and
feeds the changed lines to `clang-tidy-diff`, or to an equivalent `-line-filter`
run when the toolchain image does not ship the script. A finding is printed as
`file:line: error: message [check]` (the error level comes from
`WarningsAsErrors`) and the command exits non-zero.

A false positive is silenced on the same line with the check name and a reason,
never with a bare `NOLINT`:

```c
Flags &= ~FLAG; // NOLINT(bugprone-signed-bitwise): FLAG is an unsigned mask
```

If a whole check is noisy on NT code, disable it in `.clang-tidy` with a
comment that names an example, instead of adding `NOLINT` at every use.

**Lint tests.** `tests/host` registers three CTest entries that read the tree:

- `lint.x86`: no `_M_IX86`, `_X86_`, `__i386__` or `ARCH STREQUAL "i386"`
  outside the public SDK/DDK headers, `boot/freeldr`, Wine-synced and
  third-party code. Files that still had a reference on `origin/main` when the
  check was written are listed in `tests/host/lint/x86_allowlist.txt`; do not
  add to it, the x86 removal shrinks it.
- `lint.reactos`: no new `__REACTOS__` checks. `tests/host/lint/reactos_baseline.txt`
  records the existing count per file; a new file or a higher count fails.
- `lint.headers`: every `.c`, `.cpp` and `.h` file added after the
  `upstream-fork-point` tag starts with the NobleOS file header described under
  [Files](#files). This needs the tag, so a clone must have the full history
  (`git fetch --tags`).

Run them with the rest of the host tests (`ctest --test-dir out/host-tests`),
or alone:

```sh
ctest --test-dir out/host-tests -R '^lint\.' --output-on-failure
```

Each failure names the file and line. `check_lint.py x86 --update` and
`check_lint.py reactos --update` rewrite the allowlist or baseline from the
current tree; use them only to record a reviewed change (for x86, the removal
landing; for `__REACTOS__`, a deliberate new use).

## Files

Every new file starts with this header:

```c
/*
 * PROJECT:     NobleOS Kernel
 * LICENSE:     GPL-3.0-or-later (https://spdx.org/licenses/GPL-3.0-or-later)
 * PURPOSE:     Advanced Local Procedure Call ports
 * COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
 */
```

- `LICENSE` is an SPDX identifier. New kernel, driver and program files use `GPL-3.0-or-later`. New user-mode DLL and SDK library files use `LGPL-2.1-or-later`, so programs built for NobleOS are not bound by the GPL. Code that must match the file or module it goes into keeps that module's licence (for example LGPL in Wine-derived modules, or MIT for the ConDrv ABI headers taken from `microsoft/terminal`).
- **Never change or remove an existing copyright line.** Add `Copyright <year> IASoft (PVT) LTD` below the existing lines when NobleOS changes a file substantially.
- Headers use `#pragma once`.
- Never edit a generated file. Edit its source (for example `sdk/include/xdk` for `wdm.h` and `ntddk.h`) and regenerate.

## Naming

- PascalCase for functions, variables, parameters and fields: `FirstEntry`, `IopDeleteIoCompletion`. No underscores as separators and no lowerCamelCase.
- UPPER_CASE for macros, and for NT types and structures (`LIST_ENTRY`, `PALPC_PORT`).
- Kernel functions use their component prefix. An internal function adds `p`, or `i` in `Mm`: `Ob` (public) and `Obp` (internal), `Mm` and `Mi`, `Io` and `Iop`.
- Booleans read as a question: `IsValid`, `DidSendData`.
- Don't abbreviate beyond the usual NT forms (`Irp`, `Mdl`, `Pte`).

## Types and values

- Use NT types: `ULONG`, `SIZE_T`, `NTSTATUS`, `BOOLEAN`, `UINT64`. Use `LARGE_INTEGER` only where an API requires it.
- `NULL` for null pointers (`nullptr` in C++). `TRUE`/`FALSE` for NT booleans. `UNICODE_NULL` and `ANSI_NULL` for string terminators.
- Functions that can fail return `NTSTATUS` (Win32 code: follow the API's own convention). Check every returned status.
- Annotate new exported and internal functions with SAL (`_In_`, `_Out_`, `_Inout_opt_`, `_In_reads_bytes_(Length)`). The old `IN`/`OUT` macros stay in existing code until it's touched.
- Don't name a calling convention unless the function needs one (exports, callbacks, system calls).

## Writing safe code

These rules apply to all new and changed C code. The CI lint tests and `.clang-tidy` enforce the ones they can.

**Input from user mode, the network, files and devices is hostile.**
- In a system call, probe user buffers (`ProbeForRead`/`ProbeForWrite`) inside `__try`/`__except` when `PreviousMode` is `UserMode`.
- Copy user data into a kernel buffer **once**, then validate and use only the copy. Never read the same user memory twice.
- Validate every length, offset and count before using it, and before any arithmetic on it.

**Sizes and arithmetic**
- Compute sizes with the overflow-checked helpers in `ntintsafe.h` (`RtlSizeTAdd`, `RtlULongMult`, ...). Never `Count * sizeof(X)` on an untrusted `Count`.
- No variable-length arrays and no `alloca` in the kernel.

**Strings and memory**
- No `strcpy`, `strcat`, `sprintf`, `wcscpy`, `wcscat`, `swprintf` or `gets`. Use `ntstrsafe.h` in kernel mode and `strsafe.h` in user mode.
- Allocate pool with `ExAllocatePoolZero`, unless the buffer is written in full straight away (then `ExAllocatePoolUninitialized`, with a comment). Always use a pool tag.
- Every allocation has one clear owner and one free path. Clear pointers after freeing them when the variable lives on.

**Errors and invariants**
- `ASSERT` is for invariants inside NobleOS, never for checking input: it compiles out in release builds.
- Bug checks are for corruption the kernel can't recover from. Bad input from user mode fails with a status code.
- Use native SEH (`__try`/`__except`/`__finally`). The `_SEH2_*` macros remain only in old code until a scripted commit replaces them.

**Security-relevant changes** (system calls, IOCTLs, parsers, object security, the loader) need a test for the failure path as well as the success path, and, for parsers, a fuzzer.

## Comments

- Comment **why**, not what. A comment that repeats the code is noise.
- One-line `//` or `/* */` comments. Don't waste lines on empty `//` above and below.
- Document behaviour that matches an undocumented Windows quirk, and say how it was verified (for example: "Windows 11 24H2 returns STATUS_NOT_FOUND here; see apitest ntdll:NtAlpc").
- No commented-out code. Git keeps the history.

## C++ (Auxid style)

New C++ components follow Auxid's rules and use its config files:
- 2 spaces, snake_case functions and variables, PascalCase types, `m_` for private members.
- No exceptions and no RTTI. Errors are returned as `Result` values.
- Auxid's banned list applies (for example `std::function`, `std::shared_ptr`, `<iostream>`, `dynamic_cast`).

C++ is used only in upper user mode: not in the kernel, drivers or native processes.

## Wine and third-party code

Don't reformat it or rename anything in it. Changes to Wine code are commits on the Wine fork's `nobleos` branch, in Wine's own style, each explaining why NobleOS needs it. Changes to other third-party code are kept as small as possible and recorded in the directory's README.
