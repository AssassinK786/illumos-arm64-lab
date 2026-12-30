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

## ARM64 PCI/FDT MSI routing — traced on branch tip

The earlier statement that the ARM64 MSI routing implementation had not been retrieved is superseded by this trace. The current `richlowe/illumos-gate:arm64-gate` tip is `611e85c569ef83fa5c835346804e363dbb21178a` (2026-12-29). Relevant source blobs at that revision:

- `usr/src/uts/armv8/os/ddi_impl.c`: blob `e94031bf3cbe5c279fd194b008cd17a8fd10dad6`.
- `usr/src/uts/aarch64/io/pci/pci_common.c`: blob `9b2947e275791d9879971ba6a12a2968d2884c77`.
- `usr/src/uts/aarch64/io/pciex/pcierc/pcierc.c`: blob `325b71366cbb0960bf02545a205878e41c813cf2`.

### Supported-types discovery

- `pcierc_intr_ops()` delegates to `pci_common_intr_ops()` (`pcierc.c:787-794`).
- `pci_intr_supported_types()` in `pci_common.c:242-350` checks the endpoint's PCI MSI/MSI-X capability structures, asks the platform path for capabilities, then calls `i_ddi_msi_supported_types()` when the endpoint advertises MSI or MSI-X. The final result is the intersection of device capabilities and platform/controller support.
- The separate `i_ddi_msi_supported_types()` helper is necessary because SUPPORTED_TYPES starts with `ih_type == DDI_INTR_TYPE_UNKNOWN`; it calls `map_msi()` directly, then dispatches SUPPORTED_TYPES to the resolved MSI controller.
- A controller therefore needs a reachable device-tree node with `msi-controller` and a functioning `bus_intr_op` implementation returning MSI/MSI-X support.

### MSI controller selection and requester ID

In `ddi_impl.c`:

- `map_msi()` (around line 1468) checks the current node for `msi-map` first, then `msi-parent`. If neither exists, it holds and returns the parent node, allowing `i_ddi_intr_ops()` to walk one nexus hop at a time. A resolved controller is attached through `i_ddi_attach_node_hierarchy()`.
- `i_ddi_resolve_msi_parent()` (around line 1293) treats `msi-parent` as one phandle to an MSI controller and uses the PCI Requester ID as DeviceID (identity mapping).
- `i_ddi_resolve_msi_map()` (around line 1359) parses four-cell tuples `<rid_base phandle devid_base length>`; optional `msi-map-mask` defaults to `0xffff`. It matches the masked requester ID, resolves the phandle, verifies `msi-controller`, and computes `DeviceID = devid_base + (masked_rid - rid_base)`.
- `i_ddi_get_msi_rid()` (around line 1204) walks ancestors for `illumos,rid-derivation`. For a conventional bridge it derives the RID from the bridge BDF; for a PCIe-to-PCI secondary bridge it derives devfn 0 from the start of `bus-range`; otherwise it derives the RID from the endpoint's `reg` property. This is relevant if the RP1 endpoint sits behind a bridge that aliases requester IDs.

### Typed allocation and delivery path

- For MSI/MSI-X operations, `i_ddi_intr_ops()` calls `map_msi()` on each hop and passes the operation to the selected controller's `bus_intr_op` via `process_intr_ops()`. The controller therefore receives ALLOC, FREE, ENABLE, DISABLE and related operations with the original requesting device (`rdip`).
- `pci_intr_alloc_msi()` and `pci_intr_alloc_msix()` hand allocation to the controller through this route. `pci_intr_free()` routes FREE back to the controller and tears down PCI configuration/MSI-X state on the last free.
- `pci_intr_enable_msi()` and `pci_intr_enable_msix()` enable the controller first so it can populate `ip_msi_addr` and `ip_msi_data`, then program the PCI MSI capability/table. If PCI programming or MSI enable-mode setup fails, the path disables the controller and unwinds PCI programming. This ordering must be preserved by a MIP implementation.

### What this proves — and what it does not

The ARM64 branch has generic routing support for both `msi-parent` and `msi-map`, including bridge-aware requester-ID derivation. The previous issue comments saying these call sites had not been retrieved are stale and should be superseded by this evidence.

This does **not** prove that the Raspberry Pi 5 firmware/FDT actually supplies the required property at the correct node, that its phandle resolves to a future MIP driver, or that the RP1 requester ID and MIP DeviceID binding are correct. Those are board-specific integration checks. It also does not establish that the existing GICv2 range list provides exclusive SPI ownership.

### Source-review hazards to test before relying on the generic mapping

The current `msi-map` loop validates tuple-array length and controller phandles, but the inspected implementation computes `rid_base + length` and `devid_base + offset` in 32-bit arithmetic without an explicit overflow check. It also selects the first matching tuple and does not visibly reject overlapping tuples. Treat these as generic parser-hardening review items, not as proof of an exploitable defect. The bridge `bus-range` path also assumes a non-empty, valid bus number before shifting it into a RID. A MIP integration test should cover malformed/overflowing mappings and bridge-derived RIDs independently of hardware.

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
6. Validate the actual Pi 5 FDT placement and contents of `msi-parent`/`msi-map`, resolve the RP1 requester ID (including bridge aliases), and confirm the MIP controller phandle is attachable.
7. Add host-side tests for requester-ID and `msi-map` tuple parsing, including overflow, overlapping tuples, masks, phandle failure, and bridge derivation. Keep model/source checks separate from kernel build and board validation.

## Provenance

This note summarizes behavior observed in the two pinned illumos snapshots. No upstream kernel code is reproduced; links point to source. MIP mapping values are project-provided inputs and are not hardware-validated here.


## Follow-up status — 2026-12-30

The ARM64 PCI/FDT route is no longer an unknown subsystem: the source path is present and traced above. The next implementation gate is now narrower and board-specific: inspect the Pi 5 DTB as actually passed to illumos, determine where the RP1 endpoint sits in the enumerated nexus tree, establish its effective RID after any bridge aliasing, and verify that the relevant node's `msi-map` or `msi-parent` resolves to the proposed MIP nexus. No kernel code should be written until those values and the MIP binding are evidenced.
