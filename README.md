# NobleOS

NobleOS is an operating system compatible with Windows applications and drivers. It aims at a Windows 10-style NT base with a Windows 7 look, for x86-64 machines with UEFI.

NobleOS is a fork of [ReactOS](https://reactos.org), and is built on decades of work by the ReactOS contributors. Wine-derived code comes from the [Wine project](https://www.winehq.org).

**Status:** early. This repository is being cleaned up and moved to a clang-cl build on Linux. It isn't usable yet.

## How NobleOS is built

- Code is written by IASoft engineers working with Claude, Anthropic's AI model. Every change is reviewed, tested, and comes with evidence.
- [AI-Human-Map.md](AI-Human-Map.md) shows who wrote the code: ReactOS Contributors, Claude, or IASoft Engineers.
- [CODING_STYLE.md](CODING_STYLE.md) covers style and the rules for safe code.

## Contributing and security

- Bug reports, test cases and documentation are welcome: see [CONTRIBUTING.md](https://github.com/NobleOS/.github/blob/main/CONTRIBUTING.md).
- Report vulnerabilities privately: see [SECURITY.md](https://github.com/NobleOS/.github/blob/main/SECURITY.md).

## Licence

NobleOS is free software. Most of it is licensed under the GNU General Public License, version 2 or later ([COPYING](COPYING)). Wine-derived code is under the GNU Lesser General Public License, version 2.1 or later ([COPYING.LIB](COPYING.LIB)). Some parts use other licences, recorded in their files and in [media/doc/3rd Party Files.txt](media/doc/3rd%20Party%20Files.txt). See [CREDITS](CREDITS) for the people who wrote ReactOS.
