# BCM2712 MIP and GICv2 MSI design trace

SPDX-License-Identifier: Apache-2.0

## Scope and evidence pins

This note keeps two source snapshots separate:

- Generic DDI evidence: `illumos/illumos-gate`, commit [`0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8`](https://github.com/illumos/illumos-gate/commit/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8). Its tree has `usr/src/uts/common/os/ddi_intr.c` but no `usr/src/uts/armv8/` tree, so it cannot prove ARM64/GIC behavior.
- ARM64 development evidence: `richlowe/illumos-gate`, branch `arm64-gate`, pinned at [`611e85c569ef83fa5c835346804e363dbb21178a`](https://github.com/richlowe/illumos-gate/commit/611e85c569ef83fa5c835346804e363dbb21178a). This immutable tree contains the GICv2 and GICv2m sources examined below.

This is a source review only. No kernel build, emulator boot, or Pi 5 hardware validation was run.

## Generic DDI allocation (upstream snapshot)

In [ddi_intr.c](https://github.com/illumos/illumos-gate/blob/0ce3f56e88e97227d1fcb0e1ca44b92d2d320de8/usr/src/uts/common/os/ddi_intr.c), `ddi_intr_alloc()` validates type/count, requires power-of-two total MSI allocations, consults IRM and available counts, then dispatches `DDI_INTROP_ALLOC`. It subsequently asks for priority and capability. If either query fails after allocation, the common path dispatches `DDI_INTROP_FREE`. The specific nexus implements the allocation itself; this file does not define GIC MSI SPI reservation or MIP routing.

## ARM64 GICv2 parent behavior

In [gictwo.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gictwo.c):

- The GICv2 instance stores MSI ranges as a linked list of `base,count` records protected by `gc_msi_lock`.
- `gicv2_register_msi_range()` allocates a record and appends it; it performs no overlap, duplicate, bounds, or inter-provider reservation check.
- `gicv2_unregister_msi_range()` removes the first exact base/count match and panics if none exists.
- The list is consulted by GICv2 `DDI_INTROP_GETTARGET` and `DDI_INTROP_SETTARGET`; a matching SPI returns `DDI_ENOTSUP`. The list therefore protects MSI-owned SPIs from direct GIC target operations. It is not an allocator or an ownership-conflict detector.
- Child operations are passed through `gicv2m_parent_ops_t` wrappers. [gic_ops.h](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/sys/gic_ops.h) exposes register/unregister as void base/count calls, with no batch or failure result.

## Existing GICv2m allocation and lifecycle

In [gicv2m.c](https://github.com/richlowe/illumos-gate/blob/611e85c569ef83fa5c835346804e363dbb21178a/usr/src/uts/armv8/io/gicv2m.c):

- Attach obtains one SPI base/count from MSI_TYPER or override properties, rejects zero count and ranges outside architectural SPI limits, computes the translated doorbell PA, creates a vmem arena, creates an IRM pool, then registers that interval with the parent.
- The frame has one contiguous vmem arena. MSI requests use naturally aligned contiguous allocations and may fall back to smaller powers of two; MSI-X allocates individual SPIs. Both are local to this one frame.
- Allocation state is recorded per PCI device. FREE removes the device state and returns its allocation (the first free for that device performs the release; later frees are no-ops).
- ENABLE maps inum to SPI, configures edge-triggered delivery through parent ops, installs the handler, then publishes the doorbell address and data for PCI programming. MSI data is the allocated base SPI; MSI-X data is the allocated SPI.
- The child registration is attach-time exclusion only; allocated vector state is managed by the child arena, not by the GIC parent list.
- Detach currently always fails, so this implementation does not exercise the unregister callback in a successful detach path.

The parent API supports multiple independent range records structurally, but no atomic multi-range reservation exists, no overlap validation is performed, and no rollback can be reported through the void callbacks. Do not treat multiple registrations as proof of safe multi-segment ownership.

## DDI routing boundary

This branch's GICv2 `bus_intr_op` handles fixed interrupt operations and GICv2m has its own interrupt nexus operations. Exact PCI-to-MSI routing and any bridge/RID mapping must be traced through the branch's ARM64 Unix and PCI DDI implementation before claiming where a BCM2712 MIP nexus plugs in. Those routing files were not established in this review; this note does not claim that `msi-parent`, `msi-map`, or a MIP-specific FDT binding is already supported.

## Mapping implications for BCM2712 MIP

The user-provided corrected mapping example is:

| MIP local index | MSI message data | Parent GIC SPI |
|---:|---:|---:|
| 0 | 8 | 255 |
| 7 | 15 | 262 |

That mapping must remain distinct from the existing GICv2m model where the MSI data is the SPI number. A MIP controller needs its own allocator and explicit local-index-to-parent-SPI translation. It cannot be implemented by treating MIP as an ordinary v2m frame or by assuming GIC parent registration allocates/reserves SPIs.

## Design decisions and follow-up

1. Define MIP-local vector allocation and message-data encoding independently from parent SPI numbering.
2. Define tuple parsing, supported parent/cell format, overflow, overlap, discontiguous segments, and the exact SPI mapping formula from authoritative bindings/source.
3. Establish ownership against every other MSI provider. Existing GICv2 registration does not do this.
4. Decide whether a new parent API needs atomic batch registration with validation and rollback, or whether a controller-specific ownership mechanism is required.
5. Preserve DDI allocation semantics: MSI contiguous and naturally aligned power-of-two block; MSI-X independent vectors; unwind every partially allocated vector and per-device state.
6. Add host-side fixtures for single/multiple segments, overlap, overflow, malformed tuple, partial allocation failure, and attach unwind. Keep these source/model tests separate from hardware claims.
7. Trace exact ARM64 PCI/FDT routing call sites and document a separate pinned source path before implementation.

## Provenance

This note describes behavior observed in the two pinned illumos snapshots above. No upstream kernel code is reproduced here; links identify source locations for review. The MIP mapping values are project-provided design inputs, not validated against Pi 5 hardware in this note.
