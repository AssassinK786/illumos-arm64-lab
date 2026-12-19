# illumos ARM64 interrupt-routing and CI findings

Date: 2026-12-20

## Scope and source baseline

This note records source inspection of the `richlowe/illumos-gate` repository,
branch `arm64-gate`, at the time of inspection. Relevant source files:

- `usr/src/uts/armv8/io/gicthree.c`
  - blob: `5eef095b24c837d9947e75d417d2123f9d2e5e75`
- `usr/src/uts/armv8/dboot/dboot_conf_fdt.c`
  - blob: `eb177fa2b72aec3f988f40984b4ceb03c1fe6a95`
- `usr/src/uts/armv8/io/rootnex.c`
  - blob: `ac3be4fe7886f944aad712b00ce2a502449627d0`
- `usr/src/uts/common/os/ddi_intr.c`
  - blob: `6ab8e9311e2cf584574daaad411859a936ee0f54`

This is source inspection only. No new kernel build or hardware test was performed.

## Important correction: GICv3 MBI already exists

The current `gicthree.c` is more capable than an ITS-only reading suggests.
It contains optional GICv3 Message-Based Interrupt (MBI) support in addition
to the ITS/LPI path.

At GICv3 attach:

1. The driver initializes the GIC and its system programmable interrupt
   controller (syspic) state.
2. It calls `gicv3_mbi_init()` as an optional, non-fatal feature.
3. MBI is enabled only if all three gates pass:
   - `GICD_TYPER.MBIS` is set;
   - the GIC node has `msi-controller`;
   - `mbi-ranges` exists and is a non-empty even-length list of
     (base INTID, count) pairs.
4. The driver validates ranges against the SPI minimum and maximum, rejects
   zero counts, overflow and overlaps, and creates a vmem arena / IRM pool.
5. The doorbell is based on `mbi-alias` translated through the parent bus
   when present, otherwise the GIC distributor register base plus
   `GICD_SETSPI_NSR`.

The MBI DDI path allocates SPI INTIDs, configures the SPI as edge-triggered,
registers the handler with `add_avintr()`, and supplies the doorbell address
and interrupt ID as the MSI message address/data. This is a genuine existing
DDI MSI/MSI-X implementation path for GICv3 MBI.

### Do not conflate MBI, ITS and BCM2712 MIP

These are three distinct mechanisms:

- **GICv3 ITS:** device/event translation to LPIs, backed by ITS tables and
  redistributor LPI support.
- **GICv3 MBI:** writes to the GIC distributor's SETSPI doorbell cause an SPI
  to be generated, with SPI ranges advertised by `mbi-ranges`.
- **BCM2712 MIP:** the Raspberry Pi 5 RP1/PCIe integration described by the
  Project Malum research, where the RP1 MSI-X message path is routed through
  a BCM2712 MIP aperture and then raises a GIC SPI.

The existence of GICv3 MBI does **not** prove that BCM2712 MIP is compatible
with the GICv3 MBI doorbell model. Do not advertise the GIC node as an MBI
controller for RP1 MIP unless the Pi 5 hardware/FDT description proves that
the actual doorbell semantics match the GIC MBI register interface. Treat
the MIP-to-SPI bridge as a separate hardware path until proven otherwise.

## GICv3 fixed interrupt path

The GICv3 driver expects an already parsed `unit_intr_t` in
`hdlp->ih_private->ip_unitintr`. Its `gicv3_parse_unitintr()` routine
interprets the GIC binding's interrupt cells as:

- interrupt type/configuration;
- vector number;
- trigger/sense flags.

It calculates the INTID using `GIC_FDT_VEC_TO_IRQ(cfg, vector)`.
The DDI ENABLE path obtains the syspic state for the INTID, maps sense value
1 to edge-triggered and the level encoding to level-sensitive, configures
the GIC, and installs the handler through `add_avintr()`. DISABLE removes
that handler with `rem_avintr()`.

This establishes the controller-side consumer contract, but not yet the
whole FDT phandle-resolution implementation. The generic code path that
creates `ip_unitintr` and resolves child `interrupt-parent` phandles was not
located in this inspection. That remains an explicit source-audit task; do
not infer that arbitrary child interrupt controllers can already be
registered merely because the GIC node works.

## Root nexus and MSI dispatch

The ARMv8 root nexus advertises FIXED interrupts and delegates the generic
operations to `i_ddi_intr_ops()`. It is not a general FDT interrupt
controller registry. The GICv3 nexus handles the fixed interrupt operations
that reach it and has a distinct MSI/MSI-X dispatch path for MBI when enabled;
MSI/MSI-X otherwise returns `DDI_ENOTSUP` from that path.

For RP1, keep three ownership questions separate:

1. Who enumerates the RP1 PCI function and owns its PCI MSI-X capability/table?
2. Who translates the RP1 child's two-cell source/trigger interrupt
   specifier and controls RP1 APB source enable/IACK?
3. Who maps the BCM2712 MIP message aperture and allocates/routes the
   resulting GIC SPI?

The OpenBSD `rpone(4)` design is evidence for the RP1 child interrupt
controller and bridge role, but its kernel interfaces are not illumos DDI.
The current illumos GIC MBI implementation is useful as a DDI lifecycle
reference, not as proof that it can replace RP1 MIP.

## Current FDT boot-time handling

The inspected `dboot_conf_fdt.c` handles CPU, PSCI, timer and PCIe-root
enumeration data. It identifies GICv3 by the `arm,gic-v3` compatible string.
The inspected boot-time PCIe counting routine counts generic ECAM and
BCM2711-compatible nodes; it does not establish a BCM2712/RP1 child
interrupt-controller registration mechanism.

## CI implications for the initial Raspberry Pi 5 target

The bootstrap project `richlowe/arm64-gate` README explicitly requires an
illumos system for its build environment. Its documented dependencies
include OmniOS/OpenIndiana packages, GCC 10 and GCC 14, illumos build tools,
and an illumos-specific package sysroot. The bootstrap Makefile uses native
illumos commands such as `pkg`, `pkgrecv`, `pkgrepo`, `ksh`, `gmake`,
and the illumos `nightly` / `bldenv` scripts.

Therefore, a stock GitHub-hosted Ubuntu runner is not a drop-in environment
for the full upstream bootstrap build. A Linux job that only runs formatting
or generic static checks must not be reported as a successful Pi 5 platform
build.

The upstream bootstrap currently documents `qemu-disk` and `rpi4-disk`
targets. It does not yet provide a Raspberry Pi 5 image target. The project
must add a Pi 5 boot-artifact/image path before CI can honestly claim to
produce a Pi 5 bootable image. A generic AArch64 kernel compile can be an
intermediate CI gate, but is not equivalent to Pi 5 platform integration.

### Recommended staged CI

1. **Source gate (GitHub-hosted Linux):** patch whitespace checks, shell/script
   syntax where applicable, metadata/provenance checks, and static tests that
   do not claim to build illumos.
2. **Build gate (OmniOS/OpenIndiana environment):** reproduce the bootstrap
   host dependencies and run the real AArch64 cross-build. The runner
   architecture must be proven first. The official GitHub Actions runner is
   not available as a native illumos runner; a supported Linux self-hosted
   orchestration runner could invoke a controlled OmniOS build VM over SSH,
   or a Linux-hosted OmniOS guest could be provisioned as a dedicated build
   service. Credentials and VM lifecycle must be managed outside pull-request
   code.
3. **Pi 5 artifact gate:** add and validate the BCM2712-specific U-Boot,
   firmware, DTB/overlay and boot-image assembly path; publish artifacts
   with source commit and toolchain provenance.
4. **Emulation gate:** use QEMU only for the parts the selected machine model
   actually emulates. A generic `virt` boot is not a Pi 5 hardware test.
5. **Hardware gate (later):** self-hosted Pi 5 runner for serial-console boot,
   PCIe/RP1 enumeration, interrupt and device tests. This is the first stage
   that requires physical Raspberry Pi 5 hardware.

UNO Q is deliberately excluded from the initial CI matrix. Keep the workflow
configuration extensible, but only add that platform after the Pi 5 build and
artifact path is reproducible.

## Next source-only work

- Trace the generic FDT `interrupt-parent` / `#interrupt-cells` parser and
  the construction of `ip_unitintr`.
- Trace how the current GICv3 nexus is selected as the interrupt parent for
  FDT-described devices.
- Determine whether illumos has a reusable registration mechanism for a
  non-root FDT interrupt controller such as RP1, or whether a small
  FDT/DDI integration layer is required.
- Audit the upstream bootstrap's Pi 4 boot-image path and identify the
  minimal, license-clean changes required for a Pi 5 image path.

## Follow-up: generic ARMv8 FDT interrupt routing located

A subsequent inspection located the missing generic mapping layer in
`usr/src/uts/armv8/os/ddi_impl.c` (blob
`b2524b79658ef47c281439ef282452702b63ef97`). This supersedes the earlier
statement that the generic phandle-resolution path had not yet been found.

The implementation provides a general fixed-interrupt mapping path:

- `i_ddi_interrupt_domain()` follows `interrupt-parent` phandles, or walks
  the device tree parent chain, until it finds a node with
  `#interrupt-cells`. It deliberately does not treat a device's own
  `#interrupt-cells` as the format for that device's own interrupt; those
  cells describe the device's children.
- `i_ddi_unitintr()` reads the device's `interrupts` entry, obtains the
  parent interrupt-domain cell count, and stores the unit address plus
  interrupt specifier in `unit_intr_t`.
- `map_interrupt_parent()` follows the explicit `interrupt-parent` or
  device-tree parent. An interrupt-controller node with no explicit parent
  terminates that walk.
- `map_interrupt_map()` handles nexus `interrupt-map` and
  `interrupt-map-mask`, including parent address-cell and interrupt-cell
  widths. The parent target is resolved from the phandle.
- `map_interrupt()` first constructs the unit interrupt, then recursively
  follows interrupt parents and interrupt maps. It attaches the resolved
  interrupt-domain node hierarchy and dispatches the DDI operation there.
- `i_ddi_intr_ops()` sends FIXED operations through this mapping path and
  routes MSI/MSI-X separately through `map_msi()`.

This is strong evidence that illumos already has generic FDT fixed-interrupt
phandle and interrupt-map translation. It is not, by itself, proof that an
RP1 controller driver can be loaded and used: the RP1 node still needs a
driver/nexus that supplies the required `bus_intr_op` semantics, translates
the two RP1 cells correctly, manages APB source/IACK state, and coordinates
the MSI-X bridge. The GICv3 driver consumes the resulting `unit_intr_t` and
expects its own binding's 3+ cells; it should not parse RP1's two-cell child
specifier directly.

The generic mapping path also means the earlier proposed blocker should be
narrowed: the key remaining question is not whether `interrupt-parent`
phandles can be followed at all, but how a non-root RP1 interrupt-controller
node is bound to an illumos driver/nexus and how its upstream interrupt
delivery is represented and managed.

### Additional design implication

The RP1 controller can be represented in the FDT hierarchy as a child
interrupt domain with its own `#interrupt-cells = <2>`, while its parent
interrupt route points to the BCM2712/GIC delivery domain as appropriate.
However, the exact RP1-to-MIP-to-GIC topology and trigger semantics must be
taken from the Pi 5 DTB and authoritative hardware documentation. Do not
invent `interrupt-parent`, `msi-parent`, or `mbi-ranges` properties by
analogy.

## Follow-up: MSI controller routing is also present in ARMv8 DDI

The same `usr/src/uts/armv8/os/ddi_impl.c` contains generic MSI routing,
which narrows the remaining RP1 integration problem further.

- `i_ddi_resolve_msi_parent()` resolves a simple `msi-parent` phandle,
  requires the target to carry `msi-controller`, extracts the requesting
  PCI function's Requester ID from its `reg` property, and uses that RID as
  the DeviceID (identity mapping).
- `i_ddi_resolve_msi_map()` parses four-cell `msi-map` tuples
  (`rid_base, phandle, devid_base, length`), applies optional
  `msi-map-mask`, resolves the MSI controller phandle, and computes the
  mapped DeviceID.
- `map_msi()` walks each bus hop. It checks `msi-map` first, then
  `msi-parent`; otherwise it returns the parent so normal nexus
  `bus_intr_op` recursion continues toward the controller.
- The resolved controller hierarchy is attached before its DDI interrupt
  operations are invoked.

This is important for RP1 because PCI MSI-X delivery and the RP1 child
interrupt domain need not be the same DDI operation. The generic DDI already
has a mechanism to route a PCI device's MSI/MSI-X allocation to a controller
using `msi-parent` or `msi-map`. A prospective RP1 implementation should
first determine whether the BCM2712 PCIe2/RP1 FDT describes a valid MSI
controller phandle/map compatible with these generic properties, or whether
the MIP route requires a small platform-specific mapping extension.

Do not set `msi-parent` to the GICv3 node merely because the final interrupt
is a GIC SPI. The controller receiving the PCI MSI message must implement
the actual doorbell semantics. If the PCI message targets the BCM2712 MIP
aperture, the MIP endpoint/bridge is the relevant message receiver; the GIC
SPI is the downstream interrupt destination.

The generic MSI mapper's DeviceID comes from PCI RID (or translated
`msi-map` DeviceID). This is distinct from the RP1 peripheral source index
(0-60) used in its child interrupt specifier. Never reuse the RP1 source
index as `ip_msi_devid`.
