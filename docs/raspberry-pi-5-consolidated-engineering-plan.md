# Raspberry Pi 5 illumos platform: consolidated engineering plan

**Status:** Active research and engineering plan  
**Public project:** `AssassinK786/illumos-pi5-arm64`  
**Private engineering workspace:** `AssassinK786/illumos-arm64-lab`  
**Target illumos source:** `richlowe/illumos-gate:arm64-gate`  
**Initial hardware target:** Raspberry Pi 5 (BCM2712 + RP1)

## Repository decision

Maintain two repositories with deliberately different responsibilities.

### Public: illumos-pi5-arm64
The polished, reviewable project intended for public collaboration:
- Reviewed architecture and hardware documentation.
- Reviewed patches and implementation proposals.
- Public CI, reproducible validation and build instructions.
- Source provenance, licensing notices and attribution.
- Progress reports that clearly distinguish research, compile tests, boots and hardware validation.
- Upstream contribution tracking.

### Private: illumos-arm64-lab
The engineering workspace:
- Exploratory research and source/API audits.
- Prototypes, experiments and unreviewed code.
- Internal debugging notes, raw logs and incomplete test results.
- Work-in-progress architecture decisions and build experiments.

### Promotion workflow

Private lab → technical review → provenance/licensing review → reproducible validation → public pull request.

Do not mirror or automatically publish the private repository. Promote only material that is technically reviewed, appropriately licensed, free of secrets/private data, and useful to public contributors. Keep both repositories; do not delete either as part of this workflow. Repository visibility changes are an explicit owner action and are not performed by this plan.

## What exists today

1. Project Malum research: PCIe1 external-root-complex behavior, PCIe2/RP1 endpoint, MSI-X-to-MIP0 routing, and XNU-specific dependencies. This is hardware research, not an illumos driver port.
2. Cross-OS portability audit: OpenBSD, FreeBSD, NetBSD and Linux sources, with per-file license/provenance cautions. It is incomplete; no candidate should be treated as legally cleared until dependency closure is reviewed.
3. BCM2712/RP1 DTS/PCIe topology audit pinned to Raspberry Pi downstream Linux commit `0ee8ea6879f3fb11df93ec906ccc37a7ef93fc1f`.
4. illumos interrupt-routing audit: existing generic FDT interrupt mapping, MSI-parent/MSI-map resolution, GICv2 and GICv2m support, and GICv3 MBI/ITS distinctions.
5. CI proof so far: platform metadata checks and a freestanding AArch64 cross-compile smoke test. These are not an illumos build, Pi 5 DTB validation, kernel boot, or hardware test.

## Architectural facts that drive the design

- Pi 5 uses a GIC-400/GICv2 configuration in the pinned board DTS. Do not select GICv3 merely because the source tree also has GICv3 and ITS drivers.
- BCM2712 describes multiple PCIe root complexes. Keep external PCIe/NVMe work separate from the firmware-established RP1 link.
- RP1 is a PCIe endpoint with its own child peripheral bus, address translation, DMA translation, local interrupt domain, and MSI-X behavior. Its child addresses are not CPU physical addresses.
- BCM2712 MIP is not GICv2m, GICv3 ITS, or GICv3 MBI. It needs a controller implementation matching its two-resource, doorbell, offset, and MSI-range semantics.
- illumos already has generic FDT interrupt-parent/interrupt-map and MSI-parent/MSI-map resolution. That does not automatically provide an RP1 controller driver or source-to-MSI-X translation.
- Existing GICv2 parent MSI range registration is base+count. Discontiguous MIP SPI intervals require safe multi-range handling; never reserve the min-to-max span across holes.
- The RP1 child nexus and BCM2712 MIP controller are separate responsibilities. The PCIe host controller is a further distinct responsibility.

## Work sequence

### Gate 0 — repository and source hygiene

- Keep the public/private split above.
- Record exact outer bootstrap repository and inner illumos source SHAs.
- Record `git status --short`, `git diff`, and untracked files before every source modification.
- Preserve existing user changes. Never reset or clean them to simplify a build.
- Use feature branches and PR review; no direct edits to `main`.

### Gate 1 — complete source/API audit (no hardware required)

- Trace `bi_pcierc_cnt` producer and consumer, FDT PCI host discovery, and the exact root-complex attach path.
- Trace `gicv2_register_msi_range()` / unregister, overlap handling, locking, and rollback. Decide whether multiple contiguous registrations are safe or an atomic range-set API is required.
- Trace illumos FDT parsing for `reg`, `ranges`, `dma-ranges`, `msi-ranges`, phandles, and parent address/interrupt cell widths.
- Trace PCI config-space, BAR allocation, bus numbering and firmware-owned link handling for an already-enumerated PCIe endpoint.
- Trace DDI MSI/MSI-X programming lifecycle and the RP1 local interrupt-domain contract.
- Inspect exact OpenBSD 7.8 release source/CVS revisions and complete helper/header dependency closure for any candidate BSD code.
- Review exact history and license provenance of Linux DTS files with absent SPDX headers or mixed include chains.
- Keep Linux GPL driver code clean-room-only. Do not copy it into CDDL illumos files.

### Gate 2 — offline validation (no Pi 5 required)

- Compile the pinned Raspberry Pi 5 DTB with the upstream DTC/Kbuild path.
- Add parser/unit tests for FDT property and phandle interpretation.
- Add pure logic tests for address-window bounds, DMA translation overflow, MSI-range parsing, overlap rejection, and vector allocation.
- Add fake-MMIO tests for MIP register sequencing and error rollback.
- Add static source checks for platform build registration and file provenance.
- Build affected illumos objects using the actual OmniOS/illumos ARM64 build environment. A Linux freestanding cross-compile is not a substitute.

### Gate 3 — first kernel implementation (after Gates 1 and 2)

Implement in separate, narrow PRs:
1. Pi 5 platform registration and early boot/FDT support.
2. BCM2712 PCIe host-controller detection and safe read-only diagnostics. Do not reset or reprogram PCIe2 until firmware ownership is understood.
3. BCM2712 MIP interrupt-controller driver using the illumos DDI lifecycle and correct parent GIC integration.
4. GICv2 support for discontiguous MIP SPI ranges, with atomic reservation and rollback if required.
5. RP1 PCI endpoint child nexus: BAR mapping, child bus-space translation, local two-cell interrupt parsing, MSI-X routing and DMA tag translation.
6. Peripheral drivers only after the bus, interrupt and DMA contracts are stable.

### Gate 4 — physical Pi 5 validation

Hardware is required for:
- Live firmware FDT capture and comparison with pinned DTS.
- PCIe link state, config-space and BAR readback on the board.
- MIP register behavior and actual MSI delivery to GIC.
- RP1 local interrupt trigger/acknowledgement behavior.
- DMA coherency, address translation and IOMMU isolation.
- Serial-console kernel boot and peripheral attach.

No source-only or QEMU result can be represented as proof of these silicon behaviors.

## CI policy

- Initial CI target is Raspberry Pi 5 only. Arduino UNO Q remains a planned future platform and must not appear in the initial CI matrix.
- Linux-hosted CI may run static/source checks, pinned DTB compilation, pure logic tests and generic cross-toolchain smoke tests.
- Full illumos ARM64 build requires a controlled OmniOS/OpenIndiana-compatible build environment based on the bootstrap project's actual requirements.
- A Pi 5 bootable image gate requires a real Pi 5 boot artifact/firmware/DTB assembly path; a generic AArch64 object is not a boot image.
- QEMU tests must state exactly which machine model and devices are emulated. Generic `virt` is not Raspberry Pi 5 emulation.
- Physical tests must run on an identified Pi 5 with serial logs and exact firmware/kernel/source provenance.

## Reference audit records

Private lab research includes:
- `research/project-malum-bcm2712-rp1-audit.md`
- `docs/illumos-fdt-interrupt-routing-and-ci.md`

Promote reviewed, appropriately licensed summaries and implementation work into `illumos-pi5-arm64` through explicit pull requests. Preserve source pins, license notices, open questions and non-claims; do not paste duplicate or conflicting summaries.

## Explicit non-claims

At this stage there is no demonstrated illumos kernel build for Pi 5, no Pi 5 kernel boot, no driver runtime test, and no physical hardware validation. The work is research and preparatory engineering until those gates are completed.
