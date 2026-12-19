# Project Malum: BCM2712 / RP1 hardware-enablement audit

**Audit date:** 2026-12-20  
**Project Malum revision inspected:** `Cam396/ProjectMalum@ab705123eec952e50c1456a601898561b1d868a3`  
**illumos revision inspected:** `richlowe/illumos-gate@c9338c9ea55734a97f204d82ba2ae5b1e5746501`, branch `arm64-gate`  
**Purpose:** extract hardware and integration leads relevant to illumos ARM64 without importing XNU-specific code.

## Executive finding

Project Malum contains useful, unusually concrete BCM2712/RP1 implementation research: PCIe1 root-complex bring-up, read-only PCIe2 diagnostics, RP1 endpoint discovery, MSI-X-to-MIP0 routing, and device-tree gating for RP1 xHCI. The most relevant files are `malum-kext/rp1_msi.hpp`, `rp1_msi.cpp`, `rp1_interrupts.hpp`, `pcie_bcm2712.cpp`, and `docs/APPLE-USB-STACK.md`.

This is not an illumos driver port. Malum targets XNU/IOKit and uses project-specific abstractions plus an EL2 HVC interrupt relay. Its hardware facts and sequencing are research leads to verify against the BCM2712/RP1 documentation, Raspberry Pi device trees, firmware state, and the illumos DDI/PCI interrupt contracts. Do not transplant its implementation wholesale.

## What the inspected code says

### 1. Keep PCIe1 and PCIe2 roles separate

`pcie_bcm2712.cpp` explicitly brings up **PCIe1**, described as the external PCIe connector. It maps the reset and RESCAL blocks, checks whether PCIe2 (the RP1 link) is already up before running shared calibration, configures a 64-GiB inbound BAR1 window, programs an outbound window, trains PCIe1, and configures an endpoint at bus 1 / device 0.

That code is not an RP1 PCIe2 root-complex driver. In particular:

- PCIe1 is the external connector / NVMe path in the Malum design.
- PCIe2 is the already-present RP1 link and has its own diagnostic and MSI-window handling.
- The PCIe1 bring-up sequence must not be copied as the PCIe2 initialization sequence. RP1 may already be enumerated and active before the OS driver runs.

**illumos implication:** model the two root complexes and their firmware handoff states separately. Determine which RCs the boot firmware enables and which configuration-space and translation windows are already live before deciding what the kernel should reprogram.

### 2. RP1 MSI-X is routed through BCM2712 MIP0, not through GIC ITS

The inspected `rp1_msi.hpp` defines these values:

| Item | Value in Malum |
|---|---:|
| MIP0 base | `0x1000130000` |
| MIP register window | `0xc0` bytes |
| MSI message address | `0xfffffff000` |
| MIP vectors | 64 |
| GIC INTID mapping | `160 + vector` |
| RP1 MSI-X table offset | `0x410000` (in `rp1_msi.cpp`) |
| RP1 APB slave offset | `0x108000` (in `rp1_msi.cpp`) |
| PCIe2 RC BAR7 config | `0x40ec / 0x40f0` |
| PCIe2 UBUS remap | `0x4124 / 0x4128` |

The header describes a BAR7 4-KiB inbound aperture to the MIP message page. The template checks that the aperture registers are unused, writes high words before low words, then reads back the programmed values. The MSI-X programming path checks that entries are masked and RP1 APB sources are disabled before programming; it configures MIP host/VPU masks, writes the MSI message address and vector, and only then enables the source.

The code also defines edge and level trigger modes. Edge routing enables the RP1 APB IACK path; level routing enables IACK with the source. These are hardware semantics that need confirmation against the RP1 peripheral documentation and actual register behavior.

**Critical distinction:** GICv3 ITS translates PCIe MSI writes using DeviceID/EventID tables and an ITS doorbell. The Malum RP1 path instead writes an MSI-X message to the BCM2712 MIP0 aperture, and MIP0 raises a GIC SPI. This is not an ITS configuration. Existing illumos ITS support does not, by itself, implement this MIP routing path.

The mapping `INTID = 160 + vector` is stated in the Malum header; it must be checked against the actual Pi 5 firmware DT and GIC interrupt numbering before being used in illumos.

### 3. Device-tree validation is part of the interrupt safety gate

The search and inspected excerpts from `rp1_interrupts.hpp` and `docs/APPLE-USB-STACK.md` show that Malum enables the MSI-X path only when the firmware FDT indicates the expected wiring, including:

- a MIP node compatible with `brcm,bcm2712-mip`;
- PCIe2 `msi-parent` pointing to that MIP node;
- expected PCIe2 `dma-ranges`;
- enabled RP1 USB nodes with `snps,dwc3`, host mode, and the expected edge-triggered interrupt specifiers.

If the FDT checks or hardware checks fail, the documented USB path stays polled rather than assuming MSI-X is usable.

**illumos implication:** parse the live FDT and validate phandles, status, parentage, interrupt cells, and DMA ranges. Do not infer the MIP route from a board model string or hard-code a vector mapping without checking the actual DT. The safe failure mode should be an explicitly supported fallback or no attach, not a fabricated interrupt route.

### 4. The RP1 MSI path has platform-specific dependencies

`rp1_msi.cpp` calls an HVC service (`hvc #0`, service selector `0x77770008`) to register the corresponding GIC SPI with Malum's EL2 relay. It also uses Malum's `MmioRegion`, configuration lock, endpoint access, and platform abstractions.

Those are not generic ARM or illumos interfaces. In particular, illumos cannot assume the same EL2 monitor service exists. The GIC SPI delivery and ownership model must be integrated with illumos's interrupt framework and the actual boot firmware / hypervisor environment.

Other review targets before adapting the algorithm:

- how MIP vector allocation is serialized across drivers;
- how MSI-X table ownership and masks are coordinated with PCI configuration;
- how failure rollback restores all touched entries and MIP masks;
- whether sharing one GIC vector across several RP1 sources is intended and safe for the target consumer;
- how interrupt affinity, CPU migration, suspend/resume, and detach are handled;
- whether BAR7 is available and reserved by firmware, and whether the inbound aperture conflicts with DMA windows.

Do not treat the constants or the code's successful return paths as independent hardware validation.

## Comparison with current illumos ARM64 code

The inspected `richlowe/illumos-gate:arm64-gate` source has several useful foundations:

- `usr/src/uts/armv8/rpi4/io/bcm2711_pcie/bcm2711_pcie.c` is a substantial BCM2711/Raspberry Pi 4 root-complex driver. Its own header documents one Gen2 x1 lane, the VL805 downstream device, a simple 32-vector MSI controller, and hardware-specific config-space and firmware handling. This is not a BCM2712 driver and should not be mechanically retargeted.
- `usr/src/uts/armv8/io/gicv3_its.c` implements the GICv3 ITS model: DeviceID/EventID translation tables, LPI allocation, command queue operations, and GICv3 delivery. It provides useful examples of illumos DDI, DMA, interrupt-handle, locking, and lifecycle integration, but MIP is a different hardware block and interrupt path.
- `usr/src/uts/armv8/io/pciex/pcie_armv8.c` is platform glue for PCIe bus private state and power setup; it is not a BCM2712 host-controller implementation.
- `usr/src/uts/armv8/dboot/dboot_conf_fdt.c` counts generic ECAM and `brcm,bcm2711-pcie` nodes for boot-time PCIe root-complex accounting. It does not yet count `brcm,bcm2712-pcie` nodes in the inspected upstream branch. The local working tree has a user patch in this area; compare that patch with the upstream file before any change and preserve it.

The existing BCM2711 driver is useful for illumos conventions and the PCI nexus integration boundary. The ITS driver is useful for the GIC side. Neither supplies BCM2712 MIP support.

## Recommended implementation sequence

1. **Freeze the source baseline.** Record exact commits for the outer `arm64-gate` bootstrap repository and inner `illumos-gate` checkout, plus the current local diff and untracked files. Preserve the existing `dboot_conf_fdt.c` change and `fastfetch/` untracked directory.
2. **Establish hardware facts.** Cross-check the MIP base, register offsets, MSI-X table layout, message address, vector count, GIC SPI mapping, PCIe2 BAR7 mapping, and DT bindings against official BCM2712/RP1 documentation and the exact Pi 5 DTB/DTS revision. Separate verified facts from Malum-only assertions.
3. **Audit illumos interrupt APIs.** Trace PCI MSI/MSI-X allocation, `ddi_intr` operations, `syspic` registration, GIC SPI allocation, nexus interrupt translation, DMA access attributes, and detach/error cleanup. Identify the narrowest supported place to add MIP support.
4. **Audit PCIe2 enumeration and firmware ownership.** Determine whether the generic PCIe nexus can enumerate the firmware-configured RP1 endpoint without resetting or reprogramming the live link. Verify ECAM/config access, BAR windows, bridge bus numbers, DMA ranges, and resource allocation.
5. **Implement the smallest vertical slice.** First aim for safe detection and read-only diagnostics. Then add a bounded MIP controller abstraction and one interrupt path only after the framework integration and register semantics are proven. Keep PCIe1/NVMe bring-up separate.
6. **Test incrementally.** Add host tests for pure FDT validation, vector/range arithmetic, and register sequencing with fake MMIO. Compile the smallest affected illumos objects. Hardware interrupt delivery must be tested on an identified Pi 5; QEMU or host tests do not prove silicon behavior.


## Additional illumos interrupt-framework findings

A targeted read of the full upstream files narrows the integration point:

- `gicv3_its.c` implements a `bus_intr_op` entry point (`gicv3_its_intr_ops`, around line 1199) and advertises `DDI_INTR_TYPE_MSI | DDI_INTR_TYPE_MSIX` through `DDI_INTROP_SUPPORTED_TYPES` (around line 1262). Its module description explicitly says the ITS is an interrupt-operations nexus and does not enumerate child devices (around line 1901).
- The ITS path obtains MSI address/data for the PCI nexus to program. It uses the GIC ITS doorbell and EventID-to-LPI translation; this is structurally different from MIP's fixed message aperture and MIP-vector-to-GIC-SPI delivery.
- `bcm2711_pcie.c` implements `bcm2711_pcie_intr_ops` (around line 704), delegates common operations to `pcierc_intr_ops`, then augments mask/enable operations for BCM2711's local INTx controller. The attach path explicitly removes MSI-controller properties before calling `pcierc_attach` (around lines 1464–1472). Its 32-vector local MSI demultiplexer is specific to BCM2711.
- This suggests two separate questions, not one driver copy: (a) how RP1's MIP-backed interrupt controller should expose/translate the firmware FDT interrupt specifiers into GIC SPI handlers; and (b) how the PCIe endpoint's MSI-X table and APB source enables are programmed and coordinated with the RP1 child devices. The exact illumos framework contract for both must be traced before selecting a nexus shape.

**Do not assume** that registering MIP as a standard `msi-controller` makes it equivalent to GIC ITS. Confirm the binding and semantics of the Pi 5 FDT node first. In particular, distinguish interrupt-controller `#interrupt-cells` semantics from PCI MSI-controller `#msi-cells` semantics and determine which consumer nodes reference the MIP phandle through `interrupt-parent` versus `msi-parent`.


## Licensing and provenance

- Project Malum's `pcie_bcm2712.cpp` says its register facts were taken from Raspberry Pi Linux `rpi-6.12.y` GPL-2.0 sources while describing the implementation as independent. Treat register facts as research references; do not copy Linux implementation code into illumos.
- `rp1_msi.hpp` and `rp1_msi.cpp` explicitly attribute the RP1 MSI-X router to Pectin by Cosmo and state MIT permission. Preserve the stated attribution if any material is reused, and independently review the Pectin source and license text.
- The target illumos files carry CDDL and, in the BCM2711 case, retain ISC-derived notices. Check the exact target file's license and provenance before combining code.
- Project Malum's `AGENTS.md` requires evidence-backed hardware behavior, no fake success, bounded waits, safe failure/cleanup, explicit security boundaries, and reproducible validation. These are sensible review requirements for this research, but they do not replace illumos contribution policy.

## Evidence gaps and non-claims

This audit is based on source and documentation at the recorded GitHub revisions. It does **not** independently establish:

- that every Malum register value or sequence is correct on all Pi 5 board revisions;
- that the MIP route works under illumos or that the HVC relay exists outside Malum;
- that the full Malum project claims are independently reproduced;
- that the current local illumos tree is identical to the GitHub branch inspected;
- that any driver is ready to copy, compile, boot, or merge.

Before writing kernel code, resolve the baseline and hardware/API evidence gaps above.
