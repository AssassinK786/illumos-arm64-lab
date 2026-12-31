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

## Pi 5 DTS and MIP topology — source trace completed

Pinned Raspberry Pi Linux source revision: raspberrypi/linux@81aa0c6139463dd22ed1c9b1c7a70016fc2412b1. Relevant source blobs:

- arch/arm64/boot/dts/broadcom/bcm2712.dtsi: f27f999f89bc0a617854da3fe1b4d01fc5cbe1ed.
- arch/arm64/boot/dts/broadcom/bcm2712-rpi-5-b.dts: 14527eef9bee7437ea92f96ec5050b8d09d93b97.
- arch/arm64/boot/dts/broadcom/rp1.dtsi: d07573cb7dc07a92fb00672c2d831191c8744439.
- drivers/irqchip/irq-bcm2712-mip.c: e1634aac32ccae62ca0dce5f81072484ea8d97f8.
- drivers/misc/rp1/rp1_pci.c: 847feb2cbb681280d00aa4d2450d92693a7df7dd.

### Root-complex and controller association

The generic BCM2712 DTS defines three PCIe root complexes and two MIP controllers. For the Raspberry Pi 5 Model B board file:

- PCIe2 is enabled (status = "okay") and is the RP1 link.
- rp1_target: &pcie2 and the included rp1.dtsi place the RP1 child bus under PCIe2.
- PCIe2 declares msi-controller and msi-parent = <&mip0>.
- MIP0 is the MSI message receiver for PCIe2/RP1. It is not the GIC itself.
- The RP1 child node declares interrupt-controller, #interrupt-cells = <2>, and interrupt-parent = <&rp1>. This is the downstream RP1 peripheral interrupt namespace, not the PCI MSI controller.

Therefore the board-source route is PCIe2/RP1 endpoint → PCIe2's msi-parent → MIP0 → GICv2 parent SPI range. The msi-parent property is on the PCIe2 root-complex node, not on each RP1 peripheral child. This is the exact placement the illumos per-hop map_msi() walk must reach.

### MIP0 versus MIP1 — do not mix their ranges

The BCM2712 DTS gives these separate configurations:

| Controller | PCIe association | GIC SPI base | msi-offset | Count | Message data | Parent GIC SPI numbers |
|---|---|---:|---:|---:|---|---|
| MIP0 | PCIe2 / RP1 | 128 | 0 | 64 | 0–63 | 128–191 |
| MIP1 | PCIe1 | 247 | 8 | 8 | 8–15 | 255–262 |

The Linux MIP driver computes hwirq = bitmap_index + msi_offset, uses hwirq as the MSI message data, and forms the parent GIC interrupt specifier from msi_base + hwirq. Thus the offset applies to both message data and the parent GIC SPI number.

**Terminology correction:** the values 128–191 and 255–262 above are the GIC SPI numbers in the firmware interrupt specifier. They are not architected GIC INTIDs. For a GICv2 SPI, the architected INTID is SPI number + 32: MIP0 corresponds to INTIDs 160–223; MIP1 to INTIDs 287–294. The earlier model field name parent_intid was therefore misleading and has been renamed to parent_spi.

The previous project examples index 0 → message data 8 / parent SPI 255 and index 7 → message data 15 / parent SPI 262 describe **MIP1**, not the RP1 route. RP1 is on PCIe2 and selects **MIP0**. For the Pi 5 RP1 path, local index 0 maps to message data 0 and parent SPI 128 (architected INTID 160); local index 63 maps to message data 63 and parent SPI 191 (architected INTID 223).

### Register and DMA aperture facts in the DTS

MIP0 has a register window at 0x1000130000 (size 0xc0) and an MSI message aperture at 0xfffffff000 (size 0x1000). PCIe2's dma-ranges includes the 4-KiB mapping for that MIP0 aperture. MIP1 is at 0x1000131000 and has its own 4-KiB message aperture mapping in PCIe1's dma-ranges. These are source-described mappings; they are not proof that an illumos bootloader preserves the same live FDT or that the corresponding physical resources are safely mapped by illumos.

### RP1's second interrupt layer

The Linux RP1 PCI driver allocates exactly 61 MSI-X vectors, creates an interrupt domain for the RP1 node, translates each two-cell RP1 source specifier to an MSI-X vector, and controls RP1 IACK/enable state for level and edge sources. This is distinct from MIP0's job of receiving PCI MSI writes and delivering GIC SPIs. An illumos implementation likely needs both layers represented in its nexus/interrupt architecture; adding only a MIP bus_intr_op controller does not automatically provide the RP1 child-bus interrupt-controller translation.

The Linux sources are behavior/topology references only. No Linux implementation code is imported into illumos.

### Live-DTB limitation

This trace is against the pinned upstream Raspberry Pi DTS sources, not a DTB dumped from the user's Pi 5 or from the illumos boot handoff. Firmware overlays, EEPROM/bootloader version, board revision, and boot configuration can change the effective tree. The next hardware-side gate remains capturing the exact FDT passed to illumos and checking the resolved phandles, enabled status, PCIe enumeration path, RP1 BDF/RID, and BAR assignments.

## Static review of PR #5 model

Reviewed files on PR #5 head `b6fc14cfdd5fedb6f4b7aa7df1cdc940fcc814560c607117ad7c0fefa65a7052`:

- `scripts/mip_range_model.py` separates local message-data index from parent GIC SPI number and applies `msi_offset` to both. Field names now distinguish the GIC SPI number from the architected GIC INTID (SPI + 32).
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
6. Capture the live Pi 5 FDT passed to illumos and verify the source-traced PCIe2 → MIP0 → GICv2 route, RP1 BDF/RID, phandle resolution, BARs, and enabled status.
7. Add host-side tests for requester-ID and `msi-map` tuple parsing, including overflow, overlapping tuples, masks, phandle failure, and bridge derivation. Keep model/source checks separate from kernel build and board validation.

## Provenance

This note summarizes behavior observed in the two pinned illumos snapshots. No upstream kernel code is reproduced; links point to source. MIP mapping values are project-provided inputs and are not hardware-validated here.


## Follow-up status — 2026-12-30

The generic ARM64 PCI/FDT route and the upstream Pi 5 DTS topology are now source-traced. The source-described RP1 path is PCIe2 → MIP0 → GICv2, not PCIe1 → MIP1. The remaining proof is the live FDT actually passed to illumos and the resulting illumos device-tree/nexus representation, plus the RP1 endpoint's enumerated BDF/RID and BAR assignments. No kernel code should be written until those are evidenced.

## Follow-up source audit — RP1 child interrupt nexus and BAR1

Pinned reference remains raspberrypi/linux@81aa0c6139463dd22ed1c9b1c7a70016fc2412b1.

### RP1's two-cell interrupt contract

The pinned `rp1.dtsi` declares the RP1 child bus as an interrupt controller with `#interrupt-cells = <2>` and `interrupt-parent = <&rp1>`. Its peripheral nodes encode each interrupt as `<RP1 source, trigger type>`; examples use level-high for UART and I2C sources. This is not a GIC interrupt specifier and must not be passed directly to the GICv2 parent.

The RP1 PCI driver:
- Creates a linear interrupt domain of 61 entries (`RP1_INT_END = 61`).
- Allocates exactly 61 MSI-X vectors from the RP1 PCI function; it rejects a short allocation.
- Uses `irq_domain_xlate_twocell()` to decode the two-cell child specifier, then maps the source index to a PCI MSI-X vector with `pci_irq_vector()`.
- Installs a chained handler on each PCI MSI-X vector. The handler masks the hardware IRQ number to six bits, dispatches the matching RP1 domain mapping, and issues IACK after level-triggered sources.
- Supports level-high and rising-edge trigger modes. Level mode enables IACK; edge mode clears IACK enable.
- Enables/disables each RP1 source through the RP1 MSI-X configuration registers, separately from PCI MSI-X vector masking.

This establishes a two-stage contract: RP1 source specifier → RP1 child interrupt nexus/domain → PCI MSI-X vector → PCIe2 MIP0 message → GICv2 SPI. A future illumos implementation needs an RP1 child nexus/interrupt translation layer in addition to the MIP PCI MSI controller. The 61 source IDs are not 61 GIC SPIs directly allocated by the RP1 child node.

### RP1 BAR1 register aperture

The driver maps PCI BAR1 and accesses the MSI-X configuration bank at:
- APBS base: `0x108000`
- SET bank: `0x800`
- CLR bank: `0xc00`
- Per-vector configuration offset: `0x8 + 4 * vector`

For the highest implemented source index 60, the highest accessed register starts at `0x108cf8` (four bytes wide), so BAR1 must cover at least the half-open range `[0, 0x108cfc)`; a conservative minimum resource length is `0x108d00`. The source driver currently checks only that BAR1 length is greater than `0x10000` before mapping it. This is a source-review hazard: that threshold does not itself prove the later APBS/MSI-X offsets fit. Confirm actual BAR1 size from live PCI enumeration and check the resource bound before using these offsets in illumos. This is a static source observation, not a claim of observed hardware failure.

### FDT/nexus representation status

The illumos ARM64 branch source already has generic `msi-parent` / `msi-map` resolution in `ddi_impl.c`, and PCIe root-complex MSI operations route to the resolved controller's `bus_intr_op`. The current evidence does not yet establish a generic illumos child-interrupt-domain facility equivalent to Linux's `irq_domain_add_linear()` and two-cell `.xlate` callback for the RP1 node. Nor does it establish that the live boot FDT retains the RP1 node, its two-cell properties, or the same phandle relationships. Treat child nexus creation and live FDT parsing as open integration gates; do not infer them from Linux's runtime overlay behavior.

### Integration model requirements

A useful host-side integration model must preserve all four distinct namespaces:
1. RP1 child source ID: 0–60, with trigger type in the second cell.
2. RP1 MSI-X vector: allocated PCI vector corresponding to the source ID.
3. MIP0 message data: 0–63 (the current RP1 driver allocates 61 vectors).
4. GICv2 parent SPI number: 128–191; architected INTID is SPI + 32.

The model should reject child source IDs outside 0–60, preserve level/edge behavior, and make clear that vector identity/ordering follows the PCI MSI-X allocation contract rather than assuming a direct GIC SPI number. Tests should cover all 61 source IDs, invalid IDs 61–63, source trigger decoding, vector allocation failure/partial cleanup, and BAR1 aperture bounds. The upstream driver requires exactly 61 MSI-X vectors and unwinds on insufficient allocation; an illumos implementation should not silently expose a partially populated child interrupt domain.

## Follow-up source audit — EFI FDT handoff, MSI routing, and BAR mapping

Reference illumos source revision: `richlowe/illumos-gate:arm64-gate`. The following source observations are pinned to the current branch snapshot; they do not prove the exact boot behavior of a Pi 5 until the resulting kernel/bootloader pair is exercised.

### 1. EFI loader FDT handoff

In `usr/src/boot/efi/loader/arch/arm64/exec.c`:
- The loader requires either ACPI 2.0 or an FDT table.
- If ACPI 2.0 is present, it deliberately presents ACPI only; when both ACPI and FDT exist, it warns that only ACPI will be presented.
- If ACPI is absent, it obtains the FDT pointer through `efi_get_fdtp()`, stores that pointer in module metadata `MODINFOMD_DTBP`, then calls `bi_load()`.
- After `bi_load()`, it flushes the data cache over the FDT buffer using `fdtutil_fdt_size()`. The source comment calls this a writable FDT copy passed to the kernel via bootinfo.

Important boundary: this file proves the loader-side pointer acquisition and metadata registration, but does not alone prove which kernel entry code consumes `MODINFOMD_DTBP`, whether every platform uses the FDT path rather than ACPI, or the exact post-firmware FDT contents. Those remain explicit verification items. The Pi 5 boot path must establish that ACPI is absent/ignored as expected and that the RP1/PCIe/MIP nodes and phandles survive into the kernel-visible tree.

### 2. MSI parent resolution and routing

In `usr/src/uts/armv8/os/ddi_impl.c`:
- `i_ddi_resolve_msi_parent()` reads a single `msi-parent` phandle, resolves it to a device node, requires the target to have `msi-controller`, and uses the requesting PCI device's RID as the MSI DeviceID (identity mapping).
- `i_ddi_resolve_msi_map()` parses four-cell tuples `<rid_base phandle devid_base length>`, applies optional `msi-map-mask` (default `0xffff`), resolves the selected controller, and calculates the translated DeviceID.
- `map_msi()` checks `msi-map` before `msi-parent`; absent either, it walks to the parent nexus. It attaches the resolved MSI controller hierarchy before returning it.
- `i_ddi_intr_ops()` routes MSI/MSI-X operations through `map_msi()` and `process_intr_ops()`. Fixed interrupts use the separate `map_interrupt()` path.

For the pinned Pi 5 topology, the expected MIP0 resolution point is the PCIe2 root-complex node carrying `msi-parent = <&mip0>`. This is a conditional mapping conclusion: it depends on the live FDT retaining that property and the PCI RID extraction matching the controller's expected DeviceID semantics.

Hardening item: the current `msi-map` loop tests `masked_rid < rid_base + length` using 32-bit values and does not visibly reject overlapping tuples. Before relying on this generic parser for a production MIP integration, add overflow-safe range checks and deterministic overlap/duplicate handling, or document why the platform input makes those cases impossible. Do not silently treat this source observation as a demonstrated exploitable defect.

### 3. PCI BAR mapping boundary

In `usr/src/uts/aarch64/io/pciex/pcierc/pcierc.c`, `pcierc_bus_map()` is the root-complex bus mapping entry point. In the PCI common code, the MSI-X setup path separately initializes and tears down the MSI-X table state (`pci_msix_init()` / `pci_msix_fini()`); the RP1 function driver still needs its own BAR1 mapping for RP1 APBS MSI-X source configuration registers.

Therefore the RP1 BAR1 aperture must be validated against the PCI resource length after PCI resource assignment and before register access. A successful generic PCI BAR mapping does not establish that the RP1-specific APBS offsets are within the assigned resource. The source-side minimum remains `0x108d00` bytes for the highest accessed vector-60 register, subject to checking the exact register access width and actual live BAR size.

### 4. Child nexus and FDT status

The generic illumos interrupt implementation has a fixed-interrupt `interrupt-parent` / `interrupt-map` route and a separate MSI `msi-parent` / `msi-map` route. The inspected code does not demonstrate a Linux-style dynamically created child interrupt domain with an RP1-specific two-cell `.xlate` equivalent. This does not prove that no implementation path can be built using existing nexus interfaces; it means the design must explicitly specify how RP1 source IDs and trigger cells become illumos interrupt handles and how those handles reach the corresponding PCI MSI-X vector.

### 5. Revised verification gates

Before kernel implementation:
- Trace the kernel-side consumer of `MODINFOMD_DTBP` and the exact ARM64 bootinfo-to-devinfo construction path.
- Capture/dump the live Pi 5 FDT and verify PCIe2 `msi-parent`, MIP0 controller properties, RP1 node, `#interrupt-cells = <2>`, and phandle consistency.
- Trace `pcierc_bus_map()` and PCI resource assignment to establish how BAR1 length and register offsets are validated.
- Specify an illumos RP1 child nexus interface, including source-ID bounds, trigger translation, MSI-X vector allocation, masking, IACK, and teardown.
- Add model tests for malformed FDT tuples, RID overflow/overlap, BAR bounds, and rollback after partial child-domain setup.

No MIP or RP1 kernel driver implementation is justified until these gates are resolved.

### 6. PCIe root-complex BAR mapping checks (expanded trace)

The ARM64 `pcierc_bus_map()` implementation in `usr/src/uts/aarch64/io/pciex/pcierc/pcierc.c`:
- Resolves a `DDI_MT_RNUMBER` request from the child's `reg` property and validates that the requested register number exists.
- Obtains the PCI register specification through `pci_common_get_reg_prop()`.
- Derives the resource length from the 64-bit PCI size fields.
- Rejects requests where `offset >= resource_length`, `len > resource_length`, or `offset + len` exceeds the resource (including overflow detection).
- Converts the PCI register specification to a generic `regspec`, applies the parent range translation, and calls `ddi_map()`.

This means the root-complex mapping layer has a real bounds check for the specific requested offset/length. It does not automatically protect a driver that maps the entire BAR and later performs unchecked pointer arithmetic. An RP1 nexus/driver should either request a mapping span that covers the APBS register bank and let `pcierc_bus_map()` validate it, or explicitly validate the mapped resource length before touching `0x108000 + 0xc00 + MSIX_CFG(60)`. Do not treat the Linux driver's `> 0x10000` check as a suitable illumos validation rule.



## Follow-up source audit — fixed interrupt translation and RP1 child-domain boundary

Reference source: `richlowe/illumos-gate:arm64-gate`. Source files and blob revisions inspected:
- `usr/src/uts/armv8/os/ddi_impl.c` — `e94031bf3cbe5c279fd194b008cd17a8fd10dad6`
- `usr/src/uts/armv8/os/startup.c` — `cfe727a208ffc0918e65fbb4aff9d6fcf4dda8f8`
- `usr/src/uts/armv8/os/platmod.c` — `82445c82c72d3cf896590c9dd4c7512fa9034296`
- `usr/src/uts/aarch64/io/pciex/pcierc/pcierc.c` — `325b71366cbb0960bf02545a205878e41c813cf2`

### 1. Existing generic fixed-interrupt mapping

The earlier statement that generic illumos interrupt-map support was not demonstrated is now superseded. `ddi_impl.c` contains a generic fixed-interrupt mapping path:
- `i_ddi_interrupt_domain()` resolves the interrupt domain using the device's `interrupt-parent` first, then walks parent nodes and their `interrupt-parent` properties until it finds `#interrupt-cells`.
- `i_ddi_get_interrupt()` obtains the interrupt specifier width from that resolved domain and copies the selected specifier into the interrupt handle.
- `map_interrupt()` initializes the child unit-interrupt descriptor on the first pass, follows `interrupt-parent`, and on recursive passes applies `interrupt-map` at intervening nexus nodes.
- `map_interrupt_map()` reads `interrupt-map`, applies an optional mask, compares the child unit-address/interrupt tuple, then replaces the descriptor with the mapped parent address/interrupt cells and continues toward the controller.

The implementation is not restricted to a one-cell child specifier: the descriptor width is obtained from `#interrupt-cells`. Therefore two-cell syntax is representable in the generic fixed-interrupt path, subject to the correctness and completeness of the devinfo properties and mapping table.

### 2. Why this does not by itself implement RP1 MSI-X

RP1's Linux binding is not merely a static fixed-interrupt map. Its child interrupt controller translates a source ID plus trigger type into an allocated PCI MSI-X vector, then performs source enable/disable and level-source IACK operations in RP1 registers. The illumos `interrupt-map` path performs table-based fixed-interrupt translation; it does not allocate a PCI MSI-X vector or implement RP1 source masking/IACK semantics.

Consequently, generic `interrupt-map` support is useful evidence for the FDT/fixed-interrupt plumbing, but it does not remove the need for an RP1 child nexus/controller implementation (or an equivalent explicit interface) that owns source-ID validation, trigger decoding, vector association, source enable/disable, IACK, and teardown. Keep the RP1 source namespace separate from PCI MSI-X vector and MIP message-data namespaces.

### 3. Parser and malformed-table concerns

The inspected `map_interrupt_map()` implementation:
- Requires `interrupt-map` and expects `#interrupt-cells` in DEBUG builds.
- Accepts an absent `interrupt-map-mask` as an all-zero mask, following its stated convention.
- Computes each row stride from the child descriptor width, parent `#address-cells`, and parent `#interrupt-cells`.
- Resolves the parent phandle and compares the masked child tuple.

The loop shown does not visibly perform a complete preflight validation of every row's remaining cell count before reading parent fields or advancing by the derived stride. The mask length is guarded with `VERIFY`, not a recoverable malformed-FDT error path. Treat malformed-table robustness as a source-review item for tests and hardening; this is not evidence of a demonstrated runtime exploit. Any RP1 implementation should validate property lengths, phandles, cell counts, source IDs, and trigger values before publishing an interrupt domain.

### 4. Kernel-side FDT handoff remains unproven

The EFI loader audit established that the loader stores the FDT pointer in `MODINFOMD_DTBP` when using the FDT path. The follow-up inspection of ARM64 `startup.c` and `machdep.c` did not find a direct `MODINFOMD_DTBP` consumer in those files. ARM64 `startup.c` uses bootops for early system configuration, while `platmod.c` later calls `prom_fdt_get_clock_by_index()` and resolves returned phandles through `e_ddi_nodeid_to_dip()`; this proves the platform code expects a populated devinfo/FDT-backed node model, but not how the kernel constructs it from the loader metadata.

Repository code search did not return a branch-specific result for `MODINFOMD_DTBP` or `prom_fdt`, so no claim is made that the metadata is ignored or consumed. The next source task is to identify the exact boot entry/bootops implementation and FDT-to-devinfo population code on `arm64-gate`, then trace the metadata pointer through that path. This remains a hard integration gate.

### 5. PCI resource and RP1 mapping contract

The root-complex `pcierc_bus_map()` path validates a specific mapping request against the PCI resource size, including offset/length and overflow checks. That check is only as strong as the requested mapping span. The RP1 driver must request a BAR1 mapping that covers the full APBS/MSI-X source configuration aperture or separately validate the assigned BAR resource length before computing register addresses. The required minimum span remains `0x108d00` bytes based on the vector-60 register extent calculated above.

### 6. Updated engineering conclusion

- Generic fixed-interrupt mapping supports variable `#interrupt-cells` and table-based `interrupt-map` translation.
- That path is not an MSI-X allocator and cannot alone implement RP1's dynamic child-source-to-vector mapping or source-level control.
- An RP1 child nexus/controller remains required unless a demonstrably equivalent existing interface is found.
- The loader-to-kernel FDT metadata consumer and devinfo population path are still unresolved.
- Do not begin kernel MIP/RP1 implementation until the live Pi 5 FDT path and RP1 child-domain contract are both established.


## Follow-up source audit — ARM64 kernel FDT ingestion and early boot properties

Reference: `richlowe/illumos-gate:arm64-gate`.

### 1. Loader-to-kernel FDT handoff now traced one layer further

The loader-side `MODINFOMD_DTBP` metadata is not the only relevant kernel path. ARM64 kernel startup receives an `xboot_info` structure with a `bi_fdt` field. In `usr/src/uts/armv8/os/fakebop.c` (blob `42b3c6ab6693e9dbafb6bfad9bf84e43dc8d4253`):
- `bop_init(struct xboot_info *xbp)` stores `xbp` in the global `xbootp`, then calls `prom_init("kernel", (void *)xbp->bi_fdt)`.
- `bop_relocate()` checks the FDT header, obtains `fdt_totalsize()`, allocates a kernel virtual buffer, copies/opens the blob with `fdt_open_into()`, and calls `prom_init("kernel", vaddr)`.
- Thus the kernel has an explicit FDT pointer path through `xboot_info.bi_fdt`; the source evidence does not support treating `MODINFOMD_DTBP` itself as the final kernel consumer. The remaining link is the loader/boot-services code that populates `xboot_info.bi_fdt` from the module metadata.

### 2. Early FDT property import is limited

In the same file, `build_firmware_properties_fdt()` iterates properties only under the FDT `/chosen` node and imports them into the early boot-property store. This is not a recursive import of all device-tree nodes. `build_firmware_properties()` invokes this helper when `bi_fdt` is nonzero and the FDT header validates.

This distinction matters: copying `/chosen` properties into bootops is not the same operation as constructing the complete devinfo tree. It does not prove that RP1, PCIe2, MIP0, `interrupt-parent`, `#interrupt-cells`, or `msi-parent` are present as devinfo properties.

### 3. Relocation behavior

The relocation path uses `fdt_open_into()` with extra page-sized capacity and then calls `prom_init()` on the relocated kernel-virtual FDT. The code panics if the FDT header is invalid or relocation fails. The relocation source comment says the FDT should not need further editing, but allocates extra space. This establishes the early FDT relocation operation; it does not alone establish later devinfo-node creation or lifetime/ownership after `prom_init()`.

### 4. What remains unproven

The following links still need source-level proof:
- Exact loader/boot-services code that fills `xboot_info.bi_fdt` from the EFI loader's FDT module metadata.
- Implementation of `prom_init()` and the FDT-backed PROM node/property interface.
- The code that creates `dev_info_t` nodes from FDT nodes and preserves numeric properties/phandles.
- Whether the live Pi 5 boot path selects FDT rather than ACPI and retains the required RP1/MIP properties.

The available `platmod.c` evidence that calls `prom_fdt_get_clock_by_index()` and resolves the returned node through `e_ddi_nodeid_to_dip()` confirms later use of FDT-associated node identifiers, but it does not close the devinfo-construction gap.

### 5. Updated conclusion and next gate

The kernel FDT path is now partially traced: `xboot_info.bi_fdt` → `bop_init()` / `bop_relocate()` → `prom_init()`; `/chosen` properties are separately copied into boot properties. The complete FDT-to-devinfo construction and property-preservation path remains open. Do not infer that the full device tree is imported merely because `/chosen` boot properties are imported. Next inspect the implementation of `prom_init()`, the FDT PROM operations, and the devinfo population path, then validate the Pi 5 live FDT.


## Follow-up source audit — FDT PROM emulation and node/property identity

Reference: `richlowe/illumos-gate:arm64-gate`.

Source files:
- `usr/src/uts/armv8/promif/prom_emul_fdt.c`, blob `a6cd773963c2d49f8e7765789f71e193585d89d6`
- `usr/src/uts/armv8/dboot/dboot_conf_fdt.c`, blob `eb177fa2b72aec3f988f40984b4ceb03c1fe6a95`
- `usr/src/uts/armv8/Makefile.files`, blob `9e4b55fff5e604a002b0407ffe37276b8db9e766`

### 1. FDT PROM backend identified

The ARMv8 build lists `prom_emul_fdt.o` in `CORE_OBJS_FDT`. Its source is under `usr/src/uts/armv8/promif/prom_emul_fdt.c`, not the initially guessed `armv8/os` directory.

`promif_init(pgmname, cookie)` resets the static FDT pointer and retains the cookie only if `fdt_check_header()` succeeds. `prom_get_fdtp()` returns that retained pointer. This closes the previously open `prom_init()` implementation question at the platform backend boundary: the PROM FDT implementation receives the cookie and uses it as the backing tree.

### 2. PROM node identity is phandle-based

The FDT PROM emulation represents a `pnode_t` as the FDT node's `phandle`:
- `promif_finddevice()` resolves a path with `fdt_path_offset()`, then calls `get_phandle()`.
- `promif_childnode()` and `promif_nextnode()` traverse FDT subnodes and return their phandles.
- Parent lookup resolves the node by phandle and returns the parent's phandle.
- `get_phandle()` uses `VERIFY` to require a present, exactly four-byte `phandle` property.

This creates a concrete live-FDT integration requirement: every node reached by the PROM traversal APIs must have a valid `phandle` property. The generic Devicetree specification does not require every node to carry a phandle. Therefore inspect the actual Pi 5 FDT and determine whether the tree passed to illumos has phandles on all nodes traversed by the PROM layer. Do not assume that labels in source DTS guarantee phandles on unreferenced nodes in the compiled DTB. This is a compatibility risk to verify, not a confirmed Pi 5 failure.

### 3. Property values are exposed as raw FDT bytes

`promif_getproplen()` reports the FDT property byte length. `promif_getprop()` copies the property's bytes directly from the FDT into the caller's buffer; it does not generically convert 32-bit cells to host endianness. Consumers interpreting numeric cells must perform the appropriate endian conversion. The PROM layer synthesizes `name` and `unit-address` pseudo-properties from node names when those properties are absent.

This is relevant to RP1: `interrupt-parent`, `#interrupt-cells`, `interrupts`, `msi-parent`, and `reg` can be read from the backing FDT as raw properties, but their exact representation and later DDI conversion still need verification.

### 4. Tree walking is explicit and recursive

`prom_fdt_walk()` recursively walks from `promif_rootnode()` using `promif_childnode()` and `promif_nextnode()`. The traversal is based on phandle lookup for each node. This establishes a generic FDT-backed PROM tree walk, but does not by itself prove that every node is automatically materialized as a `dev_info_t` node. The consumer(s) of `prom_fdt_walk()` and the `e_ddi_nodeid_to_dip()` population path still need to be traced.

### 5. Early dboot FDT parsing is not general devinfo construction

`usr/src/uts/armv8/dboot/dboot_conf_fdt.c` obtains and validates `bi->bi_fdt`, then parses specific CPU/topology/PSCI-related properties for early CPU configuration. The inspected path is targeted parsing, not a general-purpose import of all device nodes into DDI. This reinforces the distinction between early boot's direct FDT reads, PROM emulation, and later devinfo construction.

### 6. Revised FDT integration gates

1. Inspect the exact Pi 5 DTB passed to the kernel and enumerate nodes missing `phandle`; check whether any are reachable through PROM traversal.
2. Trace all callers of `prom_fdt_walk()` and the code that maps PROM node IDs to `dev_info_t` nodes.
3. Verify that raw FDT property bytes are converted to the expected DDI property types and cell endianness without truncation.
4. Confirm that the RP1 node and its two-cell interrupt specifiers, MIP0 controller, PCIe2 `msi-parent`, and all referenced phandles are available through the final kernel PROM/devinfo path.
5. Only then finalize the RP1 nexus attachment and child interrupt translation design.

The kernel FDT path is now substantially narrowed: `xboot_info.bi_fdt` → `bop_init()/bop_relocate()` → `prom_init()/promif_init()` → FDT-backed PROM node/property operations. The remaining gap is not whether a FDT-backed PROM interface exists; it is how its nodes are materialized/associated with DDI devinfo and whether the live Pi 5 blob satisfies the phandle assumptions.


## Follow-up source audit — PROM traversal versus persistent devinfo mapping

Reference: `richlowe/illumos-gate:arm64-gate`.

Source files inspected:
- `usr/src/uts/armv8/promif/prom_emul_fdt.c`, blob `a6cd773963c2d49f8e7765789f71e193585d89d6`
- `usr/src/uts/common/os/devcfg.c`, blob `2621995ceaf7f40c7bf1f1a60f430c4f4a8c288e`
- `usr/src/uts/armv8/os/platmod.c`, blob `82445c82c72d3cf896590c9dd4c7512fa9034296`

### 1. Recursive PROM walk has a stricter phandle requirement than individual lookups

The exact `prom_fdt_walk()` implementation calls `promif_walk_dev(promif_rootnode(), ...)`. The recursive helper invokes the callback for the current node, obtains its first child with `promif_childnode()`, recursively visits it, and advances siblings with `promif_nextnode()`. Both child and sibling operations call `get_phandle()` on the returned FDT node.

Therefore a complete successful walk requires valid four-byte `phandle` properties not merely on nodes referenced by other properties, but on the root and every node traversed as a child or sibling. `get_phandle()` uses kernel `VERIFY` assertions for presence and exact length; it is not a graceful skip for a phandle-less node. This makes the live-DTB phandle audit a hard compatibility gate. It remains unverified whether the actual Pi 5 DTB passed to illumos satisfies it.

### 2. PROM walk and devinfo association are separate mechanisms

The inspected PROM backend's `prom_fdt_walk()` only invokes a supplied callback over PROM node IDs. It does not itself allocate or attach `dev_info_t` objects, nor does it call `e_ddi_nodeid_to_dip()`.

In `usr/src/uts/common/os/devcfg.c`, `e_ddi_nodeid_to_dip()` searches the persistent-node map (`devimap->dno_head`) for an existing `nodeid`, holds the associated dip, and returns it. The lookup routine is not a constructor: if no mapping already exists, it returns NULL. The inspected excerpt therefore establishes the lookup contract, not the producer that populates this map.

### 3. Existing ARM64 platform code depends on the association already existing

`usr/src/uts/armv8/os/platmod.c` uses `prom_fdt_get_clock_by_index()` or `prom_fdt_get_clock_by_name()` to resolve a clock phandle, then calls `e_ddi_nodeid_to_dip()` for the returned node. If no persistent devinfo mapping exists, the clock lookup fails. If the mapped dip is a fixed-clock node, the code reads its `clock-frequency` through DDI property APIs.

This is concrete evidence that ARM64 platform code expects PROM/FDT phandle IDs to be associated with devinfo nodes. It still does not identify the map-population path or prove that every FDT node becomes a dip.

### 4. Search boundary and unresolved producer

The inspected source file contains the recursive walk definition but no internal caller. Repository code search for `prom_fdt_walk` and `e_ddi_nodeid_to_dip` did not return branch-specific matches; that search indexes the repository default branch, not the `arm64-gate` branch. Accordingly, absence of a caller in search results is not proof that no caller exists.

The remaining task is to identify the `devimap` insertion/registration path and its boot-time caller on `arm64-gate`, then determine whether it walks the FDT, imports nodes from another firmware interface, or relies on a platform-specific population sequence. Until that producer is located, do not claim a complete FDT-to-devinfo pipeline.

### 5. Integration consequences for RP1/MIP

- A phandle-less node anywhere in the recursive PROM walk can trip a `VERIFY`; validate the complete live Pi 5 tree, including root.
- A successful PROM traversal alone does not guarantee a corresponding `dev_info_t`.
- Generic DDI MSI and fixed-interrupt parsing can only consume the properties that are actually present on the relevant devinfo nodes.
- RP1 child interrupt implementation remains blocked on proving the devinfo population path and the availability/representation of RP1's two-cell interrupt properties, in addition to implementing dynamic MSI-X vector allocation and source control.

No driver implementation or hardware-readiness claim follows from this source audit.

## Follow-up source audit — persistent devimap entry creation

Further inspection of `usr/src/uts/common/os/devcfg.c` (blob `2621995ceaf7f40c7bf1f1a60f430c4f4a8c288e`) narrows the previous open question.

- `i_ddi_alloc_node()` allocates a devinfo node. For a persistent PROM node, it records the supplied `nodeid`, marks the node class as `DDI_NC_PROM`, and sets `DDI_PERSISTENT`. It also reserves a `devi_nodeid` map element.
- `i_ddi_add_devimap()` is the map producer: for a persistent dip it stores `ddi_get_nodeid(dip)` and the dip pointer in the persistent-node map under `dno_lock`.
- `e_ddi_nodeid_to_dip()` is the corresponding lookup. It does not create missing entries.
- This is a devinfo-node lifecycle/map-registration mechanism, not evidence that `prom_fdt_walk()` automatically creates a dip for each FDT node. The supplied node ID and the caller that creates each persistent dip still determine which firmware nodes become represented.

This narrows the implementation question from “where is the map populated?” to “which boot-time/platform code calls `i_ddi_alloc_node()` for FDT-backed nodes, with what node IDs, and when does it call `i_ddi_add_devimap()`?” The full FDT-to-devinfo population path remains open until those callers are traced. The source evidence does not justify assuming every RP1/PCIe/MIP node is represented in DDI.

## Follow-up source audit — persistent-node allocation and registration lifecycle

Reference: `richlowe/illumos-gate:arm64-gate`.

Source: `usr/src/uts/common/os/devcfg.c`, blob `2621995ceaf7f40c7bf1f1a60f430c4f4a8c288e`.

### 1. Persistent PROM node IDs are supplied by the caller

`i_ddi_alloc_node()` does not discover an FDT node or derive a phandle from an FDT offset. The caller supplies `nodeid`. For ordinary node IDs (the default case), the function calls `impl_ddi_take_nodeid(nodeid)`, stores that exact ID as `devi_nodeid`, classifies the dip as `DDI_NC_PROM`, and marks it persistent. The special SID and pseudo-node IDs take separate allocation paths.

This is an important constraint: an FDT-backed dip only gets the desired PROM identity if its creator explicitly passes the corresponding FDT PROM node ID.

### 2. The map entry is added when the dip is linked

`i_ddi_add_devimap()` inserts the dip's current `ddi_get_nodeid()` into the persistent-node map. The inspected `link_node()` path invokes it after the dip is linked into its parent's devinfo child list. Thus allocation/reservation and map publication are separate lifecycle stages.

### 3. Generic allocation APIs do not establish FDT enumeration

The inspected common DDI entry points include:
- `ddi_add_child()`, which calls `i_ddi_alloc_node()` with the node ID supplied by its caller, then configures the node.
- `ndi_devi_alloc()` and `ndi_devi_alloc_sleep()`, which likewise pass the caller-supplied node ID to `i_ddi_alloc_node()`.

These APIs provide generic node allocation. Their existence does not show that the ARM64 boot sequence enumerates the complete FDT or creates a dip for each FDT node. The exact platform caller(s) and their node-ID source remain to be located.

### 4. Property storage is not automatically populated by node allocation

The inspected `i_ddi_alloc_node()` duplicates an optional `sys_prop` list when one is supplied. It does not, in the shown allocation path, enumerate the backing FDT node's properties. The generic DDI property lookup APIs are used by ARM64 platform code (for example, `platmod.c` reads `compatible` and `clock-frequency`), but the exact bridge that makes FDT properties visible on each dip is not yet established.

Do not infer that a valid PROM node ID alone guarantees that `msi-parent`, `interrupt-parent`, `#interrupt-cells`, or `reg` are available through DDI property lookup.

### 5. Updated integration gate

The source trace now establishes the lifecycle contract:
caller-supplied PROM node ID → `i_ddi_alloc_node()` reserves/stores the ID → dip is linked → `i_ddi_add_devimap()` publishes the mapping → `e_ddi_nodeid_to_dip()` can resolve it.

Still unproven:
- Which ARM64 boot/platform caller supplies FDT phandles to these APIs.
- Whether all relevant FDT nodes are instantiated as persistent dips.
- Whether the properties needed by PCIe/MIP/RP1 are imported or served through a PROM-backed DDI property path.
- Whether `prom_fdt_walk()` is called by any relevant boot-time path on this branch.

These gaps must be resolved before claiming that generic MSI or fixed-interrupt DDI code can consume the Pi 5 RP1/MIP properties.


## Follow-up source audit — ARM64 DDI startup and PROM property access

Reference: `richlowe/illumos-gate:arm64-gate`.

Sources inspected:
- `usr/src/uts/armv8/os/startup.c`, blob `cfe727a208ffc0918e65fbb4aff9d6fcf4dda8f8`
- `usr/src/uts/armv8/os/ddi_impl.c`, blob `e94031bf3cbe5c279fd194b008cd17a8fd10dad6`
- `usr/src/uts/common/os/devcfg.c`, blob `2621995ceaf7f40c7bf1f1a60f430c4f4a8c288e`

### 1. Kernel startup enters DDI setup after early initialization

ARM64 `startup.c` states that it creates the kernel device tree by creating rootnex and then invoking bus-specific probe code. It calls `setup_ddi()`. This establishes the high-level boot sequence, but the rootnex constructor is not in that startup excerpt.

### 2. ARM64 platform DDI setup is not a general FDT-to-devinfo walk

The ARM64 implementation's `impl_setup_ddi()`:
- Creates and binds a synthetic `ramdisk` child under `ddi_root_node()`.
- Reads boot properties for ramdisk bounds.
- Calls `get_boot_properties()` and `get_console_font()`.
- Optionally creates the UEFI framebuffer node.
- Finally invokes `impl_bus_initialprobe()`.

The inspected function does not call `prom_fdt_walk()` or enumerate every FDT node into devinfo. `impl_bus_initialprobe()` runs registered bus-probe callbacks; it does not itself define how those callbacks enumerate firmware nodes. This narrows the search to rootnex setup and the registered bus-probe implementations.

### 3. A direct PROM property-reading helper exists

In ARM64 `ddi_impl.c`, `getlongprop_buf()` calls `prom_getproplen(nodeid, name)`, bounds-checks the returned size against the supplied buffer, and then calls `prom_getprop(nodeid, name, buf)`. It adds a terminating NUL for the `name` property when required.

This is a concrete PROM-backed property access path for callers that already possess a PROM node ID. It does not, by itself, show that generic `ddi_prop_lookup_common()` falls back to PROM or that properties are copied onto every devinfo node.

### 4. Persistent devinfo mapping is still caller-driven

The common `devcfg.c` allocation and map code remains as previously traced: a caller supplies the node ID to `i_ddi_alloc_node()`; a persistent dip is published through `i_ddi_add_devimap()` when linked; `e_ddi_nodeid_to_dip()` only resolves existing entries. The new startup trace does not identify a general FDT enumerator or prove that PCIe2, MIP0, or RP1 are instantiated as persistent dips.

### 5. Consequence for MIP/RP1 integration

There are now two distinct mechanisms evidenced in the ARM64 code:
- Direct PROM property reads by code that already has a `pnode_t`.
- DDI property lookup on a `dev_info_t`, which requires a dip and its property state.

Do not conflate them. Generic PCI MSI routing operates on devinfo nodes and DDI properties; the presence of a working FDT-backed PROM API is not sufficient to prove that the PCIe2 `msi-parent` or RP1 child interrupt properties are visible to that path.

### Remaining source work

The next audit must identify the actual `setup_ddi()` / rootnex creation implementation and the bus-probe callbacks registered on ARM64, then trace their firmware-node enumeration and property population. The generic DDI property implementation and its PROM fallback (if any) must also be located on this branch. No complete FDT-to-devinfo pipeline is claimed, and no kernel or hardware validation was performed.


## Follow-up source audit — root nexus, FDT devinfo enumeration, and PROM-backed DDI properties

Reference: `richlowe/illumos-gate:arm64-gate`.

Sources inspected:
- `usr/src/uts/common/os/autoconf.c`, blob `b96aa4ab021f511d24e1ed0269ae0285aed28017`
- `usr/src/uts/common/os/sunddi.c`, blob `24fbc477ddadb0d38b00c30a793bc459456551c8`
- `usr/src/uts/armv8/os/ddi_impl.c`, blob `e94031bf3cbe5c279fd194b008cd17a8fd10dad6`
- `usr/src/uts/armv8/io/rootnex.c`, blob `ac3be4fe7886f944aad712b00ce2a502449627d0`
- `usr/src/uts/aarch64/io/pciex/pcierc/pcierc.c`, blob `325b71366cbb0960bf02545a205878e41c813cf2`
- `usr/src/uts/aarch64/io/pciex/pcierc/pci_boot.c`, blob `3f6778d374c0026fbea898e7d4a2e5cca81290be`

### 1. Root devinfo and rootnex creation path identified

`setup_ddi()` in `autoconf.c` initializes node IDs, creates the root class, and calls `create_devinfo_tree()`. That function allocates `top_devinfo`, holds it, registers its persistent node ID, binds it to the `rootnex` major, and performs initial firmware-tree enumeration. Later `i_ddi_init_root()` initializes and attaches the rootnex driver to this already-created root dip.

The ARMv8 rootnex driver installs `ddi_bus_prop_op` in its `bus_ops` table and implements the root nexus interrupt operation entry point. Rootnex attach initializes its state and adds static root properties.

### 2. FDT-backed firmware nodes are explicitly materialized as devinfo children

In `create_devinfo_tree()`, the `__aarch64__` branch checks for the boot property `acpi-root-tab`. If present, it selects the software-defined SID root path. Otherwise, it starts from `prom_nextnode(0)`, i.e. the PROM/FDT-backed path.

The recursive `di_dfs()` helper calls `get_neighbors()`. That helper uses `prom_childnode()` and `prom_nextnode()`, reads each node's `name` with `prom_getproplen()` / `prom_getprop()`, checks node status, and calls `ddi_add_child(parent, name, nodeid, -1)`. The original PROM node ID is passed to DDI allocation. This closes the earlier producer question: FDT PROM node IDs are supplied to persistent devinfo allocation by the firmware-tree enumeration path, rather than being inferred by `i_ddi_alloc_node()`.

Consequently, on the FDT boot path, firmware-described PCIe root-complex nodes can be represented as PROM-backed devinfo nodes, subject to the node's status/name checks and successful enumeration. This is source-path evidence; it is not yet proof that a particular live Pi 5 DTB contains the expected node identities and properties.

### 3. Generic DDI property lookup does use PROM-backed properties

The earlier property-path gap is now closed at the generic DDI layer. In `sunddi.c`:
- `ddi_prop_search_common()` selects the parent's `bus_prop_op`; when the parent is not attached or the child is not initialized, it uses `ddi_bus_prop_op` as the proxy.
- It invokes that operation for PROM-backed child nodes.
- `ddi_bus_prop_op()` calls `impl_ddi_bus_prop_op()`.
- `impl_ddi_bus_prop_op()` checks `ndi_dev_is_prom_node(ch_dip)`, then reads the property using `prom_getproplen()` and `prom_getprop()` for `DDI_DEV_T_ANY` / `DDI_DEV_T_NONE`, unless `DDI_PROP_NOTPROM` is set.
- The returned PROM bytes are passed to `impl_fix_props()`. On this ARM64 branch, `impl_fix_props()` is currently an empty stub; integer-array decoding is performed by the generic DDI property decoder through `ddi_prop_fm_decode_ints()`.

Thus a PROM-backed PCIe2 devinfo node can expose its firmware properties through normal DDI property lookup. This is the relevant mechanism for `msi-parent`, `reg`, `ranges`, and other numeric/string properties, assuming the live FDT has the properties and the caller uses a compatible DDI decoder.

### 4. PCIe root-complex enumeration is a later, separate stage

The ARM64 PCIe root-complex driver's `pcierc_bus_config()` handles `BUS_CONFIG_ALL`, `BUS_CONFIG_ONE`, and `BUS_CONFIG_DRIVER`. On its first qualifying request it calls `pci_enumerate(pdip)`, then finalizes PCIe fabric initialization. `pci_enumerate()` in `pci_boot.c` builds the PCI bus/resource tree and enumerates devices from PCI configuration space.

This separates two levels:
- Firmware enumeration creates the PCIe root-complex devinfo node and preserves its PROM node ID/properties.
- PCI configuration-space enumeration creates the downstream PCI endpoint/bridge devinfo nodes.

The RP1 endpoint therefore should not be assumed to be a direct FDT child dip; it is discovered by the PCIe root-complex enumeration stage.

### 5. Consequence for the MIP property path

The source chain is now established at the generic framework level:

FDT node → FDT PROM `pnode_t` → `get_neighbors()` → `ddi_add_child()` → PROM-backed persistent devinfo dip → parent `bus_prop_op` / `ddi_bus_prop_op()` → `prom_getprop()` → DDI property decoder.

The PCIe2 root-complex dip is therefore expected to expose its `msi-parent = <&mip0>` property to the generic MSI resolver on the FDT path, provided the live DTB retains the property and referenced phandle. The MIP0 node must also be represented as a PROM-backed dip for the phandle-to-node resolution path. The exact live Pi 5 FDT, complete phandle coverage, and runtime node identities remain unverified.

The PCIe endpoint is separately enumerated from configuration space; its requester ID and the exact MIP0 association still require live enumeration evidence. The RP1 child interrupt domain remains a separate implementation requirement and is not supplied by generic PROM property lookup.

### Remaining verification

1. Validate the complete live FDT phandle set against the FDT PROM backend's strict phandle lookup assumptions.
2. Confirm the live PCIe2, MIP0, and RP1 node properties and status values.
3. Trace the PCIe root-complex node's exact parent/nexus attachment and ensure no platform-specific property operation bypasses the generic PROM path.
4. Verify RP1's enumerated BDF/RID and the effective `msi-parent` resolution at runtime.
5. Keep the RP1 child two-cell interrupt translation design separate from the PCIe MSI/MIP controller path.

This is a substantial source-level closure of the FDT-to-devinfo/property gap, not a claim of successful Pi 5 boot or working MIP interrupts.

## MSI parent resolution and GICv2 range ownership audit

Source audit pinned to `richlowe/illumos-gate:arm64-gate`:

- `usr/src/uts/armv8/os/ddi_impl.c` (blob `e94031bf3cbe5c279fd194b008cd17a8fd10dad6`): the simple `msi-parent` path reads one phandle from the bridge dip, resolves it through `e_ddi_nodeid_to_dip()`, verifies the target has `msi-controller`, extracts the requesting endpoint's PCI RID, and stores that RID as the MSI DeviceID. There is no RID translation in this simple path. The resolved controller hierarchy is attached before interrupt operations are dispatched. A missing devinfo mapping or missing `msi-controller` property is a hard resolution failure.
- `map_msi()` checks `msi-map` first, then `msi-parent`, then falls back to the parent nexus walk. For the Pi 5 PCIe2 node described by Linux's `msi-parent = <&mip0>`, the expected path is the simple `msi-parent` branch, provided the live FDT and devinfo tree expose both nodes and the MIP node has `msi-controller`.
- `usr/src/uts/armv8/io/gictwo.c` (blob `28454340826198e3994c851e21018e714545341e`): GICv2's MSI-range registry is a mutex-protected linked list. Registration allocates and appends a base/count pair without checking overlap, duplicate registration, INTID bounds, or ownership. Unregistration removes the first exact base/count match; a missing match panics. `gicv2_is_msi_spi()` treats an INTID as MSI-owned when it falls in any registered half-open interval.
- GICv2 `GETTARGET` and `SETTARGET` reject SPIs in registered MSI ranges with `DDI_ENOTSUP`. This protects registered MSI SPIs from CPU retargeting, but it is not an allocation-conflict check and does not prevent overlapping range registrations.
- `usr/src/uts/aarch64/io/pci/pci_common.c` (blob `9b2947e275791d9879971ba6a12a2968d2884c77`): MSI/MSI-X enable first calls the controller's `DDI_INTROP_ENABLE` to obtain message address/data. It then programs PCI MSI state. If PCI configuration or mode enable fails, it masks/unconfigures PCI state as applicable and calls controller `DDI_INTROP_DISABLE`. A MIP implementation must therefore make controller enable/disable idempotent enough to support this rollback path and release any allocated vector/message state on disable.

### Consequences for the MIP implementation

1. MIP attach must validate its GIC parent mapping and register only a validated, non-overlapping parent SPI interval. The existing GICv2 registration API cannot report failure and does not enforce exclusivity, so MIP-side validation alone is insufficient if other child drivers can register ranges concurrently; the GIC API likely needs a checked registration contract or a centralized ownership policy.
2. MIP controller interrupt allocation must map the endpoint RID (DeviceID) and MSI message data to a valid MIP slot. The simple `msi-parent` path supplies the unmodified RID; it does not provide a Linux-style `msi-map` translation.
3. The controller must preserve allocation state across ENABLE/DISABLE rollback. Do not assume PCI config programming succeeds after controller ENABLE.
4. GICv2's target exclusion is only effective after range registration. It does not establish that a range is unique or within the implemented SPI domain.
5. The source-level path is now traced, but the live Pi 5 FDT, actual RP1 RID, MIP attach order, and runtime interrupt delivery remain unverified. No hardware or kernel-build validation is claimed.

## Follow-up design audit — parent range API, INTID units, and controller lifecycle

Additional sources inspected on `richlowe/illumos-gate:arm64-gate`:

- `usr/src/uts/armv8/sys/gic_ops.h`, blob `fa51c093559bdb090bc2e9c44cbc6411cc75eb02`
- `usr/src/uts/armv8/io/gicv2m.c`, blob `eeb21fb75ad03d796654e71a8b942c2e11b00f6d`
- `usr/src/uts/armv8/io/gictwo.c`, blob `28454340826198e3994c851e21018e714545341e`
- `usr/src/uts/armv8/io/gicthree.c`, blob `5eef095b24c837d9947e75d417d2123f9d2e5e75`

### 1. The range-registration weakness is in the shared parent interface, not only GICv2

`gicv2m_parent_ops_t` declares `gpo_register_msi_range()` and `gpo_unregister_msi_range()` as `void` callbacks. Both GICv2 and GICv3 provide this same interface. The GICv2 implementation and GICv3 implementation both append a base/count record under a mutex without checking overlaps or range validity; both unregister by exact match and panic when no match exists. GICv3 also uses this registry for MBI-owned SPI exclusion. Therefore changing the callback to return an error is an interface-wide change: update the header, both GIC providers/wrappers, and every consumer (including GICv2m), not just the new MIP driver.

Recommended contract: `int gpo_register_msi_range(ctx, base_intid, count)`, returning success only after validating nonzero count, overflow-safe end calculation, architectural SPI bounds, and no overlap with any registered interval. Keep unregister exact-match semantics but return an error rather than panic for an absent range unless the caller has an invariant that makes absence fatal. The validation and insertion must occur under the same registry lock.

### 2. The parent registry uses architected GIC INTIDs, not SPI-relative numbers

The GICv2 and GICv3 target-exclusion checks compare the requested `intid` directly against the registered `mr_base` / `mr_count` interval. The GICv2 parser supplies architected interrupt IDs to these operations. Therefore callers must register architected INTIDs.

For the Pi 5 MIP ranges:
- MIP0 DT/GIC SPI base 128 corresponds to architected INTID base 160; register `[160, 224)` (64 entries).
- MIP1 DT/GIC SPI base 247 with MSI offset 8 maps to parent SPI base 255, hence architected INTID base 287; register `[287, 295)` (8 entries).

This corrects a potential unit mismatch in any future implementation: keep DT SPI base, parent SPI number, and architected INTID as explicitly named and separately converted values. Do not pass 128 or 247 directly to a registry that is queried with INTIDs.

### 3. Existing GICv2m attach provides a useful but incomplete template

The existing `gicv2m_attach()`:
- Requires `msi-controller` and exactly one register resource.
- Requires its immediate parent to be the system PIC returned by `syspic_get_dip()`.
- Obtains parent operations through `syspic_get_child_ops()`.
- Maps the frame, derives/validates its SPI range, translates the doorbell register address through the parent range, creates a vmem allocator, and only then registers the range with the parent GIC.

That sequence is a useful ordering model for MIP attach: validate parent and resources, compute the translated doorbell PA and all range values, initialize allocator/state, then atomically claim the parent interval. However, the current parent callback cannot reject a conflicting claim. The v2m range-bound check also computes `base + count - 1` in 32-bit arithmetic; a new checked API should use subtraction-based overflow-safe validation rather than copy that expression.

### 4. MSI allocation and enable state must be separate

The GICv2m implementation keeps per-requesting-device allocation state: interrupt type, first inum, count, contiguous MSI base or per-vector MSI-X array. ENABLE resolves the inum to a vector, configures the parent interrupt, installs the handler, and then publishes the MSI doorbell address/data into the DDI handle. DISABLE removes the handler; FREE returns allocations.

For MIP, model at least:
- A controller-instance allocator over the MIP's message-data slots.
- Per-device allocation records keyed by the requesting `rdip` and allocation identity, with type, inum base/count, slot mapping, raw DeviceID/RID, and per-vector enabled/handler state.
- MSI contiguous/aligned allocation constraints separately from independently allocated MSI-X slots.
- An ENABLE path that installs/configures the parent GIC interrupt before the PCI framework programs the device.
- A DISABLE path that safely removes the handler and disables the MIP slot; a FREE path that releases allocation only after vectors are disabled.

Do not assume the Linux 61-vector RP1 child domain and the MIP's 64 message slots are interchangeable: they are separate allocation layers.

### 5. Attach/detach and rollback requirements

The existing GICv2m driver refuses detach, so its successful range registration has no normal detach rollback path. MIP should not blindly copy that policy without an explicit platform lifecycle decision. If MIP detach is supported, it must reject detach while allocations or enabled vectors remain, unregister the exact parent INTID range, then destroy allocator and MMIO state in a safe order. If detach is intentionally unsupported, document that explicitly and ensure all attach failures occur before successful parent registration or have a safe unregister rollback.

The PCI framework can call controller DISABLE after a successful controller ENABLE if later PCI programming fails. Controller DISABLE must therefore be safe for this rollback and must not free the allocation prematurely; allocation release belongs to FREE. A failed ENABLE must unwind any partial handler, MIP-slot, and parent-GIC setup before returning failure.

### Immediate implementation gate

Before coding MIP:
1. Decide whether to harden the shared GIC range-registration API (recommended) or prove and document a single-owner static platform invariant.
2. Add unit tests for zero count, overflow, out-of-domain range, exact duplicate, partial overlap, adjacent non-overlap, and exact unregister.
3. Lock down all range variables in INTID units at the parent interface boundary.
4. Define per-device allocation identity and partial-enable rollback semantics.
5. Only then implement MIP controller operations and the separate RP1 child interrupt nexus.

No source code was changed in upstream illumos; this is a design/source audit update only. No build or hardware validation was performed.
