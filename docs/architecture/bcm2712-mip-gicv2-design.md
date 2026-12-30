# BCM2712 MIP and GICv2 MSI design trace

SPDX-License-Identifier: Apache-2.0

## Scope and evidence pins

This note keeps two source snapshots separate:

- Generic DDI evidence: `illumos/illumos-gate`, commit [`0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8`](https://github.com/illumos/illumos-gate/commit/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8). Its tree has `usr/src/uts/common/os/ddi_intr.c` but no `usr/src/uts/armv8/` tree, so it cannot prove ARM64/GIC behavior.
- ARM64 development evidence: `richlowe/illumos-gate`, branch `arm64-gate`, pinned at [`611e85c569ef83fa5c835346804e363dbb21178a`](https://github.com/richlowe/illumos-gate/commit/611e85c569ef83fa5c835346804e363dbb21178a). This immutable tree contains the GICv2 and GICv2m sources examined below.

Source review only. No kernel build, emulator boot, or Pi 5 hardware validation was run.

## Generic DDI allocation (upstream snapshot)

In [ddi_intr.c](https://github.com/illumos/illumos-gate/blob/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8/usr/src/uts/common/os/ddi_intr.c), `ddi_intr_alloc()` validates type/count, requires power-of-two total MSI allocations, consults IRM and available counts, then dispatches `DDI_INTROP_ALLOC`. It subsequently asks for priority and capability. If either query fails after allocation, the common path dispatches `DDI_INTROP_FREE`. The specific nexus implements the allocation itself; this file does not define GIC MSI SPI reservation or MIP routing.

## ARM64 GICv2 parent behavior

In [gictwo.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gictwo.c):

- The GICv2 instance stores MSI ranges as linked `base,count` records protected by `gc_msi_lock`.
- `gicv2_register_msi_range()` allocates a record and appends it; it performs no overlap, duplicate, bounds, or inter-provider reservation check.
- `gicv2_unregister_msi_range()` removes the first exact base/count match and panics if none exists.
- The list is consulted by GICv2 `DDI_INTROP_GETTARGET` and `DDI_INTROP_SETTARGET`; matching SPIs return `DDI_ENOTSUP`. This protects MSI-owned SPIs from direct GIC target operations. It is not an allocator or ownership-conflict detector.
- Child operations pass through `gicv2m_parent_ops_t` wrappers. [gic_ops.h](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/sys/gic_ops.h) exposes register/unregister as void base/count calls, with no batch or failure result.

## Existing GICv2m allocation and lifecycle

In [gicv2m.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gicv2m.c):

- Attach obtains one SPI base/count from MSI_TYPER or override properties, rejects zero count and out-of-architectural-range values, computes the translated doorbell PA, creates a vmem arena and IRM pool, then registers that interval with its parent.
- The frame has one contiguous vmem arena. MSI requests use naturally aligned contiguous allocations and may fall back to smaller powers of two. MSI-X allocates individual SPIs.
- Allocation state is recorded per PCI device. FREE removes that device state and returns its allocation; the first per-handle FREE for a device releases the recorded allocation and subsequent calls find no state.
- ENABLE maps inum to SPI, configures edge-triggered delivery through parent ops, installs the handler, then publishes the doorbell address/data for PCI programming. MSI data is the allocated base SPI; MSI-X data is that vector's SPI.
- Parent registration is attach-time exclusion only; allocated vector state is managed by the child arena, not by the GIC parent list.
- Detach always fails in this snapshot, so successful detach does not call unregister.

### Allocation unwind observation

The MSI-X allocation loop records each successful `vmem_alloc()` in `ds_spi_array`. If a later allocation fails after at least one success, the function sets `ds_count = actual`, links the partial state, and returns success with fewer vectors. That matches non-strict partial allocation semantics. If the later generic DDI priority/capability query fails, common DDI calls FREE, and the child releases the recorded vectors. If the first MSI-X allocation fails, it frees the array and state immediately. There is no observed partial-vector leak in these paths.

For MSI, the child may return a smaller power-of-two count. The common DDI strict behavior then invokes FREE when the caller demanded an exact count. This is the required unwind for that case.

## PCI/MSI routing boundary

The reviewed pinned files establish behavior once operations reach GICv2m and describe the GICv2 parent ops interface. This review has not retrieved and verified the ARM64 Unix/PCI routing implementation that selects the MSI nexus for a PCI child or translates a requester ID. Therefore it does not claim support for any particular `msi-parent`, `msi-map`, bridge/RID derivation, or BCM2712 MIP binding. The next source-review task is to retrieve those routing files at this same ARM64 commit and record their call sites and FDT expectations.

## Mapping implications for BCM2712 MIP

Project-provided corrected mapping examples:

| MIP local index | MSI message data | Parent GIC SPI |
|---:|---:|---:|
| 0 | 8 | 255 |
| 7 | 15 | 262 |

This differs from the existing GICv2m model, where message data is the SPI number. A MIP controller needs an independent allocator and explicit local-index-to-parent-SPI translation. It cannot be treated as an ordinary v2m frame or assume that GIC parent registration reserves SPIs.

## Design decisions and follow-up

1. Define MIP-local vector allocation and message-data encoding independently from parent SPI numbering.
2. Define tuple parsing, supported parent/cell format, overflow, overlap, discontiguous segments, and exact mapping formula from authoritative binding/source evidence.
3. Establish ownership against every other MSI provider. Existing GICv2 registration does not do this.
4. Decide whether a parent API needs atomic batch registration with validation and rollback, or whether controller-local ownership is sufficient and safe.
5. Preserve DDI semantics: MSI contiguous and naturally aligned power-of-two block; MSI-X independent vectors; unwind partial allocations and per-device state.
6. Add model fixtures for single/multiple segments, overlap, overflow, malformed tuple, partial allocation failure, and attach unwind.
7. Trace exact ARM64 PCI/FDT routing call sites and document a separate pinned source path before implementation.

## Provenance

This note describes behavior observed in the two pinned illumos snapshots above. No upstream kernel code is reproduced; links identify source locations. MIP mapping values are project-provided design inputs, not validated against Pi 5 hardware in this note.
