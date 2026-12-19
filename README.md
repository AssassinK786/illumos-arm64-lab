# illumos ARM64 Lab

Research and development workspace for bringing illumos to ARM64 platforms, initially focused on Raspberry Pi 5 (BCM2712 + RP1).

This repository is a project workspace. It is **not** a fork or mirror of the illumos source tree, and it does not replace upstream repositories.

## Upstream projects

- **ARM64 bootstrap and build environment:** [richlowe/arm64-gate](https://github.com/richlowe/arm64-gate)
- **illumos source:** [illumos/illumos-gate](https://github.com/illumos/illumos-gate). Record the exact branch and commit used for each integration.
- **Project Malum research reference:** [Cam396/ProjectMalum](https://github.com/Cam396/ProjectMalum)

Project Malum is a separate Apple-silicon/macOS-on-Raspberry-Pi research project. It is a source of hardware-enablement research leads, not an illumos code base or a drop-in driver source. Review provenance, per-file licensing, and attribution before reusing any code.

## Initial engineering focus

1. Record reproducible baselines for the ARM64 bootstrap and illumos source trees.
2. Audit ARMv8 device-tree/platform enumeration and existing Raspberry Pi 4 / BCM2711 support.
3. Determine the BCM2712 PCIe and RP1 integration requirements, including interrupt routing (MIP versus GICv3/ITS), DMA/IOMMU assumptions, and device-tree bindings.
4. Make small, reviewable changes with compile evidence and clearly stated hardware-validation status.

## License

Original project material is licensed under [Apache-2.0](LICENSE), unless a file or directory explicitly states otherwise. Third-party material retains its original license; see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). Apache-2.0 does not relicense upstream illumos, Linux, BSD, firmware, or device-tree material.

## Working rules

- Preserve upstream history; keep experiments and integration patches separate from upstream source repositories.
- Record source repository, branch, commit SHA, SPDX identifier, and license for every imported or adapted component.
- New or modified source files must declare an accurate SPDX license identifier. The automated policy blocks GPL, LGPL, and AGPL identifiers by default; exceptions require prior maintainer review.
- Do not copy, translate, mechanically port, or adapt GPL-licensed Linux implementation code into a newly named Apache-2.0 or CDDL file. A filename change does not make a derivative work independent. See [CONTRIBUTING.md](CONTRIBUTING.md) for the porting rules.
- Linux drivers may be studied as research references. Prefer independent implementations based on published hardware specifications and document the exact source revisions consulted.
- Never claim a build or hardware test passed unless the command and result are recorded.
- Preserve existing local patches and untracked user work. Do not reset, clean, or overwrite user data as a shortcut.
- Tie hardware assumptions, device-tree properties, register definitions, and interrupt mappings to authoritative source evidence.

## Planned layout

- `docs/` — architecture notes, source audits, decisions, and validation records.
- `research/` — external-platform and driver research, with citations and licensing notes.
- `patches/` — small, reviewable patch series intended for the upstream illumos tree.
- `scripts/` — reproducible helper scripts that do not replace upstream build tooling.

Keep the bootstrap and illumos source trees separately versioned and linked to their upstream origins. Do not vendor a large source snapshot here by default.

## Status

Workspace setup is in progress. Baseline source revisions and local working-tree state must be recorded before implementation changes are imported.
