# BCM2712 MIP and GICv2 MSI design trace

SPDX-License-Identifier: Apache-2.0

## Scope and evidence pins

- Generic DDI evidence: `illumos/illumos-gate`, commit [`0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8`](https://github.com/illumos/illumos-gate/commit/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8). This tree has `usr/src/uts/common/os/ddi_intr.c` and no `usr/src/uts/armv8/` tree.
- ARM64 development evidence: `richlowe/illumos-gate`, branch `arm64-gate`, commit [`611e85c569ef83fa5c835346804e363dbb21178a`](https://github.com/richlowe/illumos-gate/commit/611e85c569ef83fa5c835346804e363dbb21178a).

Source review only. No kernel build, emulator boot, or Pi 5 hardware validation was run.

## Generic DDI allocation

In [ddi_intr.c](https://github.com/illumos/illumos-gate/blob/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8/usr/src/uts/common/os/ddi_intr.c), `ddi_intr_alloc()` validates type/count, requires power-of-two total MSI allocations, consults IRM and available counts, dispatches `DDI_INTROP_ALLOC`, then asks for priority and capability. If either later query fails, common DDI calls `DDI_INTROP_FREE`. This does not define GIC SPI reservation or MIP routing.

## ARM64 GICv2 parent behavior

In [gictwo.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gictwo.c):

- MSI ranges are linked `base,count` records protected by `gc_msi_lock`.
- `gicv2_register_msi_range()` appends a record without overlap, duplicate, bounds, or inter-provider checks.
- `gicv2_unregister_msi_range()` removes the first exact match and panics if absent.
- `DDI_INTROP_GETTARGET/SETTARGET` reject a matching SPI with `DDI_ENOTSUP`. This list is an exclusion from direct target operations, not an allocator or ownership-conflict detector.
- [gic_ops.h](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/sys/gic_ops.h) exposes void base/count registration callbacks without batch or failure results.

## Existing GICv2m

In [gicv2m.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gicv2m.c):

- Attach gets one SPI range from MSI_TYPER or override properties, rejects zero count and out-of-range values, translates the doorbell PA, creates a vmem arena and IRM pool, then registers the interval with the parent.
- MSI uses aligned contiguous allocations and may fall back to smaller powers of two. MSI-X allocates individual SPIs.
- Allocation state is per PCI device. FREE releases that device's recorded vectors; subsequent per-handle frees find no state.
- ENABLE maps inum to SPI, configures edge delivery, installs the handler, and publishes doorbell address/data. MSI message data is the allocated base SPI; MSI-X data is the vector SPI.
- Detach always fails in this snapshot, so successful detach does not call unregister.
- Partial MSI-X allocation returns a partial success with recorded count; if later generic DDI setup fails, common DDI FREE releases those vectors. If the initial allocation fails, temporary state is freed. Smaller MSI fallback is freed when strict DDI allocation rejects it.

## PCI/FDT routing boundary

This review establishes GICv2m behavior after operations reach that nexus. It has not retrieved the ARM64 Unix/PCI routing implementation that selects the MSI nexus for a PCI child or translates requester IDs. No claim is made here about support for `msi-parent`, `msi-map`, bridge/RID derivation, or a BCM2712 MIP binding. Those exact branch call sites remain a required follow-up.

## BCM2712 MIP mapping inputs

The project-provided corrected examples are:

| MIP local index | MSI message data | Parent GIC SPI |
|---:|---:|---:|
| 0 | 8 | 255 |
| 7 | 15 | 262 |

This differs from GICv2m, where message data is the SPI number. MIP needs its own allocator and explicit local-index-to-parent-SPI mapping. Treating it as v2m or assuming the GIC parent list reserves SPIs is unsupported.

## Static review of PR #5 model

Reviewed files on PR #5 head `b6fc14cfdd5fedb6f4b7aa7df1cdc940fcc814560c607117ad7c0fefa65a7052`:

- `scripts/mip_range_model.py` separates local message-data index from parent INTID and applies `msi_offset` to both. Its examples align with the project-provided index 0 and 7 mappings.
- `parse_ranges()` checks unsigned 32-bit values, zero counts, edge-rising trigger, local/message arithmetic, parent arithmetic, and overlap for ranges with the same parent name.
- `allocate_msi()` requires positive power-of-two count, alignment, and a single segment. `allocate_msix()` assigns independently. `free()` requires an exact live allocation.
- `register_ranges_atomically()` models checked callbacks and reverse rollback. Its docstring correctly states that current GICv2 void callbacks cannot implement this contract.
- The model uses a string parent identity and tuple order for local-index assignment. That is a proposed test contract, not FDT phandle parsing or behavior established by the firmware/Linux driver.
- This was a source inspection only; the tests were not run in this review.

## Design decisions and next source work

1. Define MIP-local vector allocation and message-data encoding separately from parent SPI numbers.
2. Establish authoritative tuple ordering, parent cell format, phandle resolution, overflow, overlap, discontiguous segment, and mapping rules.
3. Determine cross-provider SPI ownership. Current GICv2 registration does not check it.
4. Decide whether the parent interface needs atomic batch registration and rollback, or whether another ownership mechanism is safe.
5. Preserve DDI MSI contiguous/aligned power-of-two behavior and MSI-X independent-vector behavior; unwind partial state.
6. Trace exact ARM64 PCI/FDT routing call sites at the pinned branch commit before proposing an implementation boundary.
7. Add model tests for any accepted mapping or allocator contract. Keep model/source checks separate from kernel build and board validation.

## Provenance

This note summarizes behavior observed in the two pinned illumos snapshots. No upstream kernel code is reproduced; links point to source. MIP mapping values are project-provided inputs and are not hardware-validated here.
