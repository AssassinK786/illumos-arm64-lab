# Third-party source and license inventory

This file records third-party material referenced, vendored, copied, or adapted in this repository. A link to an upstream project is not permission to copy its code.

## Current inventory

| Component / source | Use in this repository | License status | Reuse rule |
|---|---|---|---|
| illumos-gate | Upstream target and API reference | Per-file licensing; illumos components commonly use CDDL-1.0 | Do not assume the whole repository has one license. Review each file and preserve its notices. |
| richlowe/arm64-gate | Bootstrap/build-environment reference | Verify at the exact source revision and per file before importing | Keep separately versioned; do not vendor wholesale. |
| Linux kernel / Linux device-tree sources | Hardware and behavior research; clean-room reference | Per-file; Linux kernel code is predominantly GPL-2.0-only, with exceptions and other licenses | Do not copy or adapt implementation code into Apache-2.0 project files or CDDL-bound illumos code. Record exact source and license for every reference. |
| OpenBSD | Permissive implementation/design reference where individual file licenses allow | Per-file; commonly ISC/BSD-style, but verify each file | Preserve copyright and license notices; verify before reuse. |
| Project Malum | Hardware-enablement research reference | Verify exact repository revision and each file | Research reference only; no assumed permission to copy code. |

## Required record for every third-party file

Add an entry before merging any third-party file, including generated or adapted material, with:

- component and file path;
- upstream repository URL;
- exact commit SHA or release;
- original SPDX identifier and copyright holder;
- whether the file is unmodified, modified, generated, or independently reimplemented;
- changes made and required notices;
- destination and compatibility review.

If the license or provenance cannot be established, do not merge the file.

## Policy

- The Apache-2.0 license in this repository applies only to original material whose contributors have the right to license it under Apache-2.0.
- Third-party files retain their original licenses. This repository-wide license does not relicense them.
- GPL, LGPL, and AGPL material is not accepted into the project's Apache-2.0 source tree by default. Any proposed exception requires explicit maintainer approval before contribution, a documented compatibility and distribution review, clear file-level separation, and preservation of all required notices and obligations.
- In particular, do not copy, translate, mechanically port, or adapt Linux GPL implementation code into a new file and label that file Apache-2.0. A new filename or rewritten syntax does not make a derivative work independent.
- Linux source may be studied as a technical reference. Implementations intended for this project must be independently developed from documented hardware specifications, public interface documentation, and behavior observations, with source provenance recorded. When in doubt, stop and request review.
- Device-tree files, bindings, register headers, firmware, generated files, and documentation must be assessed individually. Do not infer their license from the surrounding repository or from the hardware vendor.
- Files intended for contribution to illumos must separately satisfy the destination project's licensing and contribution requirements. Apache-2.0 is not a blanket license for illumos source contributions.
- This policy is an engineering gate, not a legal determination that every combination is compatible. Obtain legal review for disputed or mixed-license cases.

## Review checklist

- [ ] Exact upstream source and commit recorded.
- [ ] SPDX identifier and copyright notices verified from the actual file.
- [ ] No GPL/LGPL/AGPL implementation code has been copied or adapted into a newly named file without an approved exception.
- [ ] License compatibility reviewed for the intended destination and distribution.
- [ ] Required notices and source-offer / relinking / corresponding-source obligations, if any, are understood and met.
- [ ] Inventory updated and reviewer approval recorded.
