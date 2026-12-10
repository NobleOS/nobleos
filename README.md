<div align="center">
  <img src="https://github.com/NobleOS/.github/blob/main/logo.png" alt="NobleOS Logo" width="190" style="border-radius: 1.15rem;"/>
  <br/>

  <img src="https://img.shields.io/badge/license-GPL_v3-darkblue.svg" alt="License"/>
  <img src="https://img.shields.io/badge/platform-amd64-darkslateblue.svg" alt="Platform"/>
</div>

NobleOS is an operating system compatible with Windows applications and drivers. It aims at a Windows 10-style NT base with a Windows 7 style look, for x86-64 machines with UEFI.

NobleOS is based on [ReactOS](https://reactos.org), and is built on decades of work by the ReactOS contributors. Wine-derived code comes from the [Wine project](https://www.winehq.org).

## How NobleOS is built

- Code is written by IASoft engineers working with Claude. Every change is reviewed, tested, and comes with evidence.
- [AI-Human-Map.md](AI-Human-Map.md) shows who wrote the code: ReactOS Contributors, Claude, or IASoft Engineers.
- [CODING_STYLE.md](CODING_STYLE.md) covers style and the rules for safe code.

## Building with the container

The pinned Linux toolchain (LLVM 23.1.7, clang-cl, LLD, CMake, Ninja, mingw-w64 binutils, QEMU and OVMF) is published as the image `ghcr.io/nobleos/toolchain`. `tools/container/build.sh` mounts the checkout at `/src` and runs the `amd64-clang-cl` preset:

```sh
bash tools/container/build.sh              # configure and build the bootcd target
bash tools/container/build.sh -j 4         # choose the number of parallel jobs
bash tools/container/build.sh -- <command> # run another command in the image
```

The container is capped at 10 GB of memory (`NOBLEOS_MEMORY`, `0` for no cap), so a build that runs out of memory is stopped without affecting the rest of the machine. Compiler output is cached in `~/.cache/nobleos-ccache` (`NOBLEOS_CCACHE_DIR`), shared by every checkout and worktree; commands run with `--` can pass `$NOBLEOS_CONFIGURE_ARGS` to their configure step to use it.

The image ships only the LLVM tools the build, tests and debugger use: `clang`
(and `clang-cl`), `lld-link` (and `ld.lld`), `llvm-lib`, `llvm-rc`, `llvm-mt`,
`lldb`, `llvm-symbolizer`, `clang-tidy`, `clang-format`, `llvm-profdata` and
`llvm-cov`, plus the clang headers and sanitizer/fuzzer runtimes. Other LLVM
binaries, including `clangd`, are not included.

To build with the same environment in VS Code, open the repository in a dev container. `.devcontainer/devcontainer.json` builds `tools/container/Dockerfile` and runs as the non-root `builder` user. To build the image locally instead:

```sh
docker build -f tools/container/Dockerfile -t ghcr.io/nobleos/toolchain:latest .
```

## Running the host tests

`tests/host` is a standalone CMake project for every test that runs on the
build host: the Python tool tests, the spec2def golden-output test, the RC
UTF-8 check, and C unit tests for the host builds of cmlib and inflib. It
builds the host tools and libraries from the tree, so their sources are not
listed twice.

```sh
cmake -S tests/host -B out/host-tests -G Ninja
cmake --build out/host-tests
ctest --test-dir out/host-tests --output-on-failure
```

Add `-DNOBLEOS_HOST_SANITIZE=ON` to build the host libraries and C tests with
`-fsanitize=address,undefined`. Add `-DNOBLEOS_HOST_FUZZ=ON` (with Clang) to
build the libFuzzer targets for the hive reader, the INF parser and the spec
parser; each runs 10,000 iterations under CTest. The CI job runs all of it in
the toolchain container:

```sh
bash tools/container/build.sh -j 8 -- bash -c '
  cmake -S tests/host -B out/host-tests -G Ninja \
    -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
    -DNOBLEOS_HOST_SANITIZE=ON -DNOBLEOS_HOST_FUZZ=ON &&
  cmake --build out/host-tests -j 8 &&
  ctest --test-dir out/host-tests --output-on-failure'
```

## CI

The build profile is selected with `-DNOBLEOS_PROFILE=core` (the default) or
`-DNOBLEOS_PROFILE=desktop`. `core` is a headless system that boots to a
`cmd.exe` shell; `desktop` is the graphical system.

Every pull request and every push to `main` runs `.github/workflows/build.yml`:

- **Build** builds the core `bootcd` target for Debug and Release in the
  pinned toolchain container, reusing a per-configuration ccache. A separate
  job builds the desktop Debug `bootcd` without booting it.
- **Boot** installs each Debug and Release core ISO to a disk in QEMU under
  TCG (KVM is not used on hosted runners), on BIOS and UEFI, and fails if the
  shell does not start after logon. The desktop detection is unchanged and is
  not part of this workflow.

The core ISOs are attached to the run as the `bootcd-Debug` and
`bootcd-Release` artifacts. Each boot job uploads its `serial.log`,
`marker.log` (the second serial port), `qemu-*.stderr.log` and `result.json`
as `boot-<config>-<firmware>`. All artifacts are kept for 7 days.

`.github/workflows/test.yml` is started by hand (from the Actions tab, or
`gh workflow run test.yml --ref <branch>`); it doesn't run on pull requests
until the suite is fast enough. It builds the Debug `testcd` CD and runs the
full regression suite in QEMU under TCG on BIOS. The gate compares the JUnit
report with `tools/testing/known-failures.txt` and fails if the run did not
reach its checkpoint or if a test that is not listed fails, crashes, times
out or produces no result. If the unattended setup does not start the tests,
the job retries it once. A listed test that starts passing is reported as a
warning; remove it from the file then. Add a new entry, under a `# reason:`
line, only for a failure that is understood.

`.github/workflows/host-tests.yml` runs the host tests above on every pull
request, with sanitizers and the short fuzzer runs enabled.

## Contributing and security

- Bug reports, test cases and documentation are welcome: see [CONTRIBUTING.md](https://github.com/NobleOS/.github/blob/main/CONTRIBUTING.md).
- Report vulnerabilities privately: see [SECURITY.md](https://github.com/NobleOS/.github/blob/main/SECURITY.md).

## Licence

NobleOS as a whole is free software, distributed under the GNU General Public License, version 3 or later ([COPYING](COPYING)). User-mode DLLs and SDK libraries are under the GNU Lesser General Public License, version 2.1 or later, so programs built for NobleOS are not bound by the GPL. The full licence texts are in [LICENSES/](LICENSES/).

The licence of each file is stated in its header, and existing notices are kept. Third-party components and their notices are recorded in their files and in [media/doc/3rd Party Files.txt](media/doc/3rd%20Party%20Files.txt). See the ReactOS [CREDITS](https://github.com/reactos/reactos/blob/master/CREDITS) for the people who wrote ReactOS.
