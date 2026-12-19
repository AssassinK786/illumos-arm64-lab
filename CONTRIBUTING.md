# Contributing

Contributions are welcome. This repository is a research and development workspace, not a replacement for the upstream illumos or Linux projects.

## Before submitting

1. Explain the problem, target platform, and intended destination of the change.
2. Identify upstream references with repository URL, branch or release, and exact commit SHA.
3. Include build/test evidence and distinguish source-level checks, cross-compilation, emulation, and physical hardware validation.
4. Preserve existing copyright and license notices.
5. Do not submit code unless you have the right to contribute it under the applicable terms.

## Licensing of original contributions

Original project code, scripts, and documentation are licensed under Apache-2.0 unless a file or directory says otherwise. New source files should include an accurate SPDX header, for example:

```text
SPDX-License-Identifier: Apache-2.0
```

Use the appropriate comment syntax for the file type. Do not add this identifier to third-party code or code whose provenance is uncertain.

## GPL / LGPL / AGPL guardrail

New or modified implementation files declaring GPL, LGPL, or AGPL licensing are blocked by the default automated policy. This includes versioned SPDX identifiers such as GPL-2.0-only, GPL-2.0-or-later, LGPL-2.1-only, LGPL-3.0-only, and AGPL-3.0-only.

This is a project acceptance rule, not a claim that those licenses are invalid or that all combinations are legally incompatible. An exception must be approved by maintainers before the contribution is submitted and must include:

- the exact source file, upstream URL, commit, and license;
- why the component must be included and why an independent implementation is not suitable;
- the intended distribution and linking model;
- all applicable source-disclosure, relinking, notice, and other obligations;
- a clear directory/file boundary so the component is not accidentally incorporated into Apache-2.0 or CDDL code.

Do not evade this rule by changing filenames, removing SPDX headers, or rewriting copied Linux code. Linux kernel source is predominantly GPL-2.0-only, but every source file and binding must be checked individually.

## Linux porting and clean-room implementation

Linux drivers and device-tree sources may be inspected for hardware research. Do not copy, translate, mechanically port, or adapt Linux implementation code into a new file and then mark it Apache-2.0 or CDDL. A new file is not automatically an independent implementation.

For porting work:

- Prefer public hardware manuals, published register specifications, firmware interfaces, and device-tree binding documentation.
- Record the Linux file and exact commit consulted as a research reference, including its SPDX identifier.
- Write an independent implementation from the documented interface and observed behavior; do not use the Linux implementation as a code template.
- Keep research notes factual and identify which details came from GPL-licensed source.
- If implementation similarity or provenance is uncertain, stop and request maintainer review before opening a pull request.

## Destination-specific rules

Code proposed for upstream illumos must meet illumos's licensing and contribution requirements independently of this repository's Apache-2.0 default. Do not assume that a file licensed Apache-2.0 can simply be copied into the illumos source tree. Review the destination file, directory, and project policy first.

## Third-party material

Update [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for every third-party file that is imported, vendored, generated from, or adapted. Preserve all required upstream notices. If provenance or licensing is unknown, do not merge.

## Tests and evidence

State exactly what was run and what passed. Do not describe a compile smoke test as a full kernel build, or QEMU/emulator testing as physical Raspberry Pi 5 validation.
