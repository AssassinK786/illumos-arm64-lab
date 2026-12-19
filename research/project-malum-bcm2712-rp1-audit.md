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


## Cross-OS source audit: OpenBSD 7.8 and FreeBSD device-tree support

**Inspected revisions:** OpenBSD `openbsd/src@921812c78a6efa25f3992a52aef321a8c6ca5df4`; FreeBSD `freebsd/freebsd-src@fee5be48a3f7450119f64247af8de34a4d5da3ee`.

### OpenBSD: a concrete RP1 interrupt-controller implementation

Files inspected:

- `sys/arch/arm64/dev/rpone.c` (file revision/blob `c356ad8bccf644f02a483667b0f90df3b9b9bf18`)
- `share/man/man4/man4.arm64/rpone.4` (blob `18f40e649ed3428218eceed5ff9f65d81de15d56`)
- `sys/arch/arm64/conf/files.arm64` registers `rpone` as an FDT device attached to PCI.

The manual explicitly describes `rpone` as the Raspberry Pi 5 RP1 peripheral controller and says it bridges PCI to the peripherals while mapping peripheral interrupts onto MSI-X. The implementation confirms that architecture:

1. Match the RP1 PCI vendor/product ID.
2. Map the RP1 peripheral BAR (BAR1 in the driver's naming).
3. Ask the PCI layer for the available MSI-X vector count and map each vector to a PCI interrupt handle.
4. Register an FDT interrupt controller for the RP1 PCI device's DT node.
5. Publish a child bus-space tag that translates child peripheral offsets through the mapped BAR.
6. For each child interrupt, use two cells: vector number and trigger type. Establish the corresponding PCI MSI-X interrupt.
7. For level-triggered sources (type value 4 in this implementation), enable the RP1 IACK path and acknowledge after the child handler; for other types, clear IACK-enable before enabling the vector.

The source defines 61 RP1 MSI-X vectors and register offsets around `0x108008`, with SET/CLR aliases at +`0x800` and +`0xc00`. These are implementation details from this OpenBSD revision, not yet cross-validated against an authoritative RP1 register manual.

**Important portability observations:**

- This is the most directly useful non-Linux implementation reference found so far for the RP1 child-bus and MSI-X interrupt bridge.
- The OpenBSD abstraction is not an illumos DDI implementation. Its `interrupt_controller`, FDT registration, `pci_intr_*`, and `bus_space` APIs need conceptual mapping, not textual porting.
- The source shown allocates and maps all MSI-X vectors before registering the interrupt controller. Error paths after allocation/mapping deserve a separate cleanup review; do not assume the short driver is a complete lifecycle template.
- The shown child bus-space mapper checks that the child offset is below the BAR size, then maps `offset + BAR base`. A robust illumos adaptation must also reject a requested range whose end overflows or extends beyond the BAR, and must preserve the parent's bus-space attributes and ordering semantics.
- The handler's level acknowledgement happens after invoking the child handler. Confirm this ordering and trigger-type encoding against the RP1 specification and actual interrupt behavior before adopting it.
- The source and manual carry a permissive ISC-style license grant (use/copy/modify/distribute, with notice preservation). Preserve copyright and permission notices if code is reused; still review the complete file and target illumos contribution requirements.

### FreeBSD: valuable Pi 5 FDT topology, but do not mistake DTS for a working driver

Files inspected:

- `sys/contrib/device-tree/src/arm64/broadcom/bcm2712.dtsi` (blob `761c59d90ffc95b16363526547858faa6bf128f4`)
- `bcm2712-rpi-5-b-base.dtsi` (blob `b7a6bc34ae1ab45b622bc46c61930d3f40182182`)
- `bcm2712-rpi-5-b.dts` (blob `0fc57e72632edca4686a859520a0dce7ff112f06`)
- `rp1-common.dtsi` (blob `16f5359395835f7a145aad75094d525e10dcd2ca`)
- `rp1-nexus.dtsi` (blob `0ef30d7f1c3521cced0548214c1bf8e4c6185af5`)
- `sys/contrib/device-tree/Bindings/misc/pci1de4,1.yaml` (blob `17a8c19af8cc227db4647249f8fab144b0965af2`)
- `sys/contrib/device-tree/Bindings/pci/brcm,stb-pcie.yaml`

The Pi 5 DTS describes two BCM2712 PCIe controllers (`brcm,bcm2712-pcie`), enables `pcie1` and `pcie2`, and describes RP1 as PCI vendor/device compatible `pci1de4,1` behind PCIe2. The RP1 node is itself an interrupt controller with `#interrupt-cells = <2>`, not a generic GIC ITS node.

The RP1 binding is particularly useful because it documents the 61 source indices and their names:

- 0–2: GPIO banks; 3–5: audio/PWM; 6: Ethernet.
- 7–13: I2C; 14–16: I2S; 17–18: SDIO; 19–24: SPI.
- 25: UART0; 26–29: timers; 30–39: USB host and sub-interrupts.
- 40: DMA; 41: PWM1; 42–46: UART1–UART5; 47–48: MIPI.
- 49: video out; 50–51: PIO; 52: ADC FIFO; 53: PCIe out; 54–60: SPI6–8, processor misc, syscfg, default clocks, VBUS control.

The binding states that the two interrupt cells are source number and flags, and lists active-high level or rising-edge trigger types. This gives a much better-grounded child interrupt namespace than relying only on a short driver excerpt.

The RP1 child bus in `rp1-common.dtsi` is a `simple-bus` below the RP1 PCI function. It has a 4-MiB child aperture, a `dma-ranges` translation, RP1 clock controller, GPIO, Ethernet, I2C, CSI, and DWC3 USB nodes. The RP1 USB nodes use interrupt source indices 31 and 36 and edge-rising flags. The separate `rp1-nexus.dtsi` repeats the `pci1de4,1` node as an interrupt controller and includes the same child description.

**Scope limitation:** these are FreeBSD's imported/contributed device-tree descriptions and bindings. The inspected searches found these Pi 5/RP1 descriptions, but did not establish a matching FreeBSD BCM2712 PCIe host-controller driver or RP1 MSI-X interrupt-controller driver. Therefore this is strong FDT/topology/binding evidence, not proof that FreeBSD has a functioning Pi 5 RP1 driver stack. A future audit should inspect the FreeBSD platform configuration and actual driver attach paths before making claims about runtime support.

### Licensing implications for FreeBSD DTS

The inspected BCM2712 and RP1 DTS/DTSI files declare SPDX `(GPL-2.0 OR MIT)`. That is an explicit dual-license expression: the MIT option is available, but only if the exact file's complete notice and provenance are retained and the selected MIT grant is honored. Do not infer that every file in the FreeBSD tree, every binding, or any corresponding Linux driver is MIT-licensed.

The `pci1de4,1.yaml` binding declares `(GPL-2.0-only OR BSD-2-Clause)`, which offers a BSD-2-Clause alternative for that binding. The schema is useful as a source for the RP1 interrupt-cell contract; if copying its text, retain the selected license notice and attribution. Prefer independently expressing the facts in illumos-native documentation where practical.

### Updated cross-OS conclusions

1. **OpenBSD is the best direct driver-design reference** for RP1 peripheral BAR mapping, child-bus exposure, and MSI-X interrupt bridging. It is small enough to reason about, and its license is permissive, but its error cleanup and range validation need scrutiny before any adaptation.
2. **FreeBSD is the strongest inspected source for Pi 5 DT topology and RP1 child interrupt numbering.** Its DTS and binding describe PCIe2 -> RP1 -> peripheral bus, DMA ranges, and the 61 interrupt source indices. This audit does not establish FreeBSD runtime driver support for the whole path.
3. **Linux remains the hardware implementation/reference source**, especially for BCM2712 host-controller and MIP behavior, but GPL-only implementation code must not be copied into illumos.
4. **illumos should implement its own DDI integration.** Treat the OpenBSD driver as an architectural reference, FreeBSD DTS/bindings as a device-tree contract reference, and the existing illumos GIC/PCI framework as the integration target.
5. The next source-only investigation should trace the exact illumos DDI contract for FDT interrupt-controller registration and PCI MSI-X allocation, then compare it against OpenBSD's two-cell RP1 interrupt specifier. This can be done without the user's VM; actual boot and interrupt validation cannot.


## illumos DDI interrupt-path analysis

**Inspected revision:** `richlowe/illumos-gate@arm64-gate` (the same source branch used above). Relevant file blobs at inspection time:

- `usr/src/uts/armv8/io/gicv3_its.c`: `5d1cf4b80a1b478a08212568a94624181f53ed43`
- `usr/src/uts/common/os/ddi_intr.c`: `6ab8e9311e2cf584574daaad411859a936ee0f54`
- `usr/src/uts/common/sys/ddi_intr.h`: `15c505dfc2eba603f1d661b69917fa8265d522d5`
- `usr/src/uts/armv8/rpi4/io/bcm2711_pcie/bcm2711_pcie.c`: `381858ac817962bbd10c7c371831baef6b556685`

### 1. What the existing ITS nexus actually owns

The ITS driver is a bus-operations nexus whose `.bus_intr_op` points to `gicv3_its_intr_ops`. It explicitly does not enumerate children. Its operation switch handles the DDI lifecycle operations for MSI/MSI-X: ALLOC, FREE, ENABLE, DISABLE, target selection, priority, pending state, and supported capabilities.

On ALLOC, the ITS implementation:

- reads the PCI DeviceID from `hdlp->ih_private->ip_msi_devid`;
- validates that DeviceID against the hardware Device Table width;
- allocates LPIs from the parent GIC's LPI allocator;
- allocates a DMA-backed ITT with the required alignment;
- issues MAPD to bind the DeviceID to that ITT;
- records one allocation state per PCI device.

On ENABLE, it registers the interrupt handler, enables the LPI configuration, and programs the ITS translation before returning the MSI address/data through the interrupt handle. The comments deliberately install the handler before enabling hardware so a delivered interrupt cannot arrive without a registered handler.

This is a useful model for illumos DDI lifecycle, not a reusable MIP implementation. ITS creates EventID-to-LPI mappings and targets redistributors. MIP uses an RP1 message aperture and delivers through GIC SPIs. MIP does not acquire ITS Device Tables, ITTs, command queues, or LPI allocations merely because both mechanisms serve MSI-family devices.

### 2. What the generic DDI API expects

The public `ddi_intr.h` exposes FIXED, MSI and MSIX as distinct interrupt types. `ddi_intr_alloc()` validates the requested type against the supported-type mask, asks for the supported interrupt count, tracks the device's current interrupt type/count, and dispatches an internal `DDI_INTROP_ALLOC` operation. It then obtains priority and capability information and creates the public handles.

Practical consequences:

- A controller that advertises MSI/MSI-X must implement the associated allocation, enable/disable, free and capability semantics coherently. Returning a supported-type bit is not sufficient.
- The DDI API tracks the allocation as belonging to a device node (`dip`) and uses per-handle `ih_inum`, `ih_type`, `ih_vector`, private state and priority/capability fields. Any RP1 integration must define exactly which node owns each allocation and how a PCI requester ID / DeviceID is derived.
- The ITS uses the PCI-specific private `ip_msi_devid`; a MIP-backed implementation cannot blindly reuse that field as an RP1 peripheral source number. They are different namespaces.
- The framework's count and type accounting means partial allocation and rollback must match its expectations. The ITS returns the actual allocated count and has explicit cleanup for failed LPI/ITT setup. A MIP implementation needs similarly explicit resource accounting.

### 3. BCM2711 is a useful example of nexus interposition, not the MIP design

The existing BCM2711 PCIe driver's `bcm2711_pcie_intr_ops()` first delegates to `pcierc_intr_ops()`. It then interposes only on FIXED interrupts to mask/unmask its local INTx source registers. MSI/MSI-X behavior remains with the generic PCIe RC / interrupt framework.

This establishes a useful illumos pattern: a platform PCIe nexus can wrap the generic PCIe interrupt operations and add controller-specific behavior without reimplementing every DDI operation. But the BCM2711 controller is a local fixed/INTx demultiplexer; its 32-vector MSI implementation and register semantics are not a template for BCM2712 MIP.

### 4. The unresolved architectural split for RP1

The evidence now supports treating the RP1 path as two layers:

**Layer A — RP1 child peripheral interrupt controller.** RP1 children describe a two-cell interrupt specifier: source index and trigger flags (as documented by the FreeBSD binding and consumed by OpenBSD's `rpone`). A controller must translate that child interrupt into the correct RP1 MSI-X vector, configure the corresponding RP1 APB source/IACK behavior, and arrange for the resulting host interrupt to be serviced. This is the OpenBSD `rpone` role.

**Layer B — host delivery of the MSI-X message.** The RP1 endpoint's MSI-X table sends messages through the BCM2712 MIP aperture; MIP raises a GIC SPI. That host-side SPI must be registered and dispatched through illumos's GIC/interrupt infrastructure. It is not an ITS LPI mapping.

A third, adjacent responsibility is PCI nexus MSI-X resource management: discover/configure the RP1 endpoint's MSI-X capability/table and coordinate vector availability with the controller. Whether this should be implemented by an MIP-specific interrupt nexus, an RP1-specific PCI nexus wrapper, or a split controller arrangement depends on the exact DDI routing and FDT nexus model.

### 5. What is not yet proven — and must not be assumed

The inspected files establish the ITS's `bus_intr_op` pattern and the generic DDI allocation contract. They do **not** yet establish a complete illumos equivalent of OpenBSD's `fdt_intr_register()` / `interrupt_controller` registration model for arbitrary child interrupt-controller nodes. Nor do they establish that the current FDT configuration code creates an RP1 child nexus with the necessary interrupt-parent translation semantics.

Before selecting the driver topology, inspect the ARMv8 FDT boot parsing, nexus child creation, interrupt specifier translation and GIC SPI registration path. In particular, answer:

1. How does a child node's `interrupt-parent` phandle resolve to a controller driver in the current illumos ARM64 tree?
2. Where are `#interrupt-cells` parsed and how are the cells passed to a nexus?
3. Can an RP1 child bus be represented using existing `ranges` / `dma-ranges` and nexus conventions without a new FDT interrupt framework?
4. How does the GIC driver allocate/register an SPI for a platform interrupt source, and how is the interrupt removed or held permanently?
5. How does the PCI MSI-X layer route `DDI_INTROP_ALLOC` for the RP1 PCI function to a controller distinct from the GIC ITS?

Until these are answered, do not create a speculative `rp1_mip` driver or add `msi-controller` properties by analogy. A MIP controller node's binding semantics must come from the actual firmware DT and hardware documentation, not from the ITS driver's property requirements.

### Interim design recommendation

The safest first implementation slice remains **read-only discovery**, not interrupt enablement:

- enumerate and identify the RP1 PCI function behind PCIe2 without resetting the link;
- read and report its BAR sizes, MSI-X capability/table location and interrupt-controller DT properties;
- validate RP1 child-bus `ranges`, `dma-ranges`, interrupt-parent phandle, cell count and status;
- do not program the MSI-X table, MIP aperture, RP1 APB interrupt enables, or GIC SPI until the ownership and DDI path are fully specified.

This discovery slice can later support a separate design review and does not require claiming interrupt functionality.
