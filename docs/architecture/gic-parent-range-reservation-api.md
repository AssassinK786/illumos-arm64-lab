# GIC parent SPI-range reservation API

**Status:** design proposal for the private ARM64 lab  
**Source baseline:** `richlowe/illumos-gate:arm64-gate`  
**Scope:** shared GICv2/GICv3 parent ownership registry, GICv2m/GICv3 MBI migration, and the future BCM2712 MIP consumer.

## 1. Audit findings

The current interface is declared in `usr/src/uts/armv8/sys/gic_ops.h` as two `void` callbacks:

```c
void (*gpo_register_msi_range)(void *ctx, uint32_t base, uint32_t count);
void (*gpo_unregister_msi_range)(void *ctx, uint32_t base, uint32_t count);
```

The arguments are **architected GIC INTIDs**, not SPI-relative numbers. Both GIC implementations keep a list of half-open INTID intervals and protect it with a dedicated mutex:

- GICv2: `gicv2_conf_t.gc_msi_lock` protects `gc_msi_ranges`.
- GICv3: `gicv3_conf_t.gc_msi_lock` protects `gc_msi_ranges`.
- The range mutex is distinct from the distributor/register lock. The GICv2 source explicitly says it is independent of `gc_lock`, with no nesting. GICv3 likewise documents `gc_msi_lock` as independent of the distributor and LPI locks.
- The range predicate is called with `gc_msi_lock` held by GETTARGET/SETTARGET paths.

### Callers

| Provider | Caller | Current behavior |
|---|---|---|
| GICv2 | `gicv2m.c:gicv2m_attach()` through `gictwo_v2m_register_msi_range()` | Registers one frame range after the allocator and optional IRM pool are initialized. |
| GICv2 | `gicv2m.c` detach path through `gictwo_v2m_unregister_msi_range()` | Wrapper exists, but `gicv2m_detach()` currently always returns `DDI_FAILURE`; normal detach does not release the range. |
| GICv3 | `gicv2m.c:gicv2m_attach()` through `gicthree_v2m_register_msi_range()` | Same child-frame registration path. |
| GICv3 | `gicv2m.c` detach path through `gicthree_v2m_unregister_msi_range()` | Wrapper exists; current GICv2m detach refusal means it is not used in normal operation. |
| GICv3 | GICv3 MBI initialization loop in `gicthree.c` | Registers each parsed MBI range separately, after constructing the MBI arena and attempting IRM-pool creation. There is no corresponding per-range unregister in the MBI path. |

The GICv2 and GICv3 registration functions allocate a record, take the range mutex, and append it without validating count, arithmetic, architectural/controller bounds, overlap, or duplicate ownership. Unregister matches only base and count; it cannot distinguish two consumers that claim the same interval. If no exact match is found, it panics.

The MBI caller is materially different from GICv2m: it can publish multiple discontiguous ranges. Migrating it by repeatedly calling a single-range reservation API would retain partial-publication failure semantics. It must use one batch reservation.

### Locking and lifecycle constraints

1. Reservation is called from attach/initialization context and may allocate with `KM_SLEEP` before taking the mutex.
2. The mutex must cover the complete global conflict check and publication. No observer may see a prefix of a batch.
3. The reservation mutex must not be nested with the distributor lock or other GIC locks.
4. The GICv2m frame currently refuses detach. Do not silently make detach succeed as part of this change.
5. GICv3 MBI state is part of the GIC provider. Its range lifetime is tied to provider lifetime; the GICv3 detach policy must be preserved. If a future detach path becomes possible, its reservation must be explicitly released before the range registry is destroyed.

## 2. Proposed API

Replace base/count register and unregister callbacks with a batch API and an opaque ownership token.

```c
typedef struct gic_msi_range {
        uint32_t        gmr_base;       /* first architected GIC INTID */
        uint32_t        gmr_count;      /* number of consecutive INTIDs */
} gic_msi_range_t;

typedef struct gic_msi_reservation *gic_msi_reservation_t;

int (*gpo_reserve_msi_ranges)(void *ctx,
    const gic_msi_range_t *ranges, size_t nranges,
    gic_msi_reservation_t *reservationp);

int (*gpo_release_msi_ranges)(void *ctx,
    gic_msi_reservation_t reservation);
```

The reservation handle is opaque to consumers. A successful reserve returns one handle representing the complete batch. A successful release consumes that handle. Consumers must clear their stored handle after release and must not reuse or copy it. A handle presented to the wrong parent or presented twice is rejected; it must never cause an unrelated reservation to be removed.

Return `DDI_SUCCESS` only when the complete batch is published. Return `DDI_EINVAL` for malformed input, `DDI_ENOSPC` for a conflict or unsupported interval, and `DDI_FAILURE` for an invalid/stale/non-owned release token. Exact errno mapping should be checked against local DDI conventions before implementation.

### Parent-side representation

Use one reservation record per owner/batch, containing:
- a list node in the parent's reservation list;
- an immutable copy of the complete range array;
- the number of ranges.

The reservation record's address is the opaque token. The parent list is the authority for token validity and ownership. The record is inserted once, after all checks pass. This avoids per-range partially visible ownership records.

### Validation

For every input range:

1. Reject a null array, zero ranges, null output pointer, zero count, and malformed/unsupported ranges.
2. Convert to a wide endpoint before addition:
   `uint64_t end = (uint64_t)base + (uint64_t)count;`
3. Require `end > base` and require the entire half-open interval `[base, end)` to lie inside the parent's implemented, reservable SPI INTID interval.
4. Never validate using `base + count` in 32-bit arithmetic.
5. Reject overlap with every already-published reservation.
6. Reject overlap between any two entries in the proposed batch. Adjacent ranges are valid.
7. Keep the interval convention half-open everywhere. A range ending at the exclusive parent limit is valid.

The common API must not hard-code GICv2's limit as a universal GICv3 limit. Each provider validates against the actual SPI INTID interval it implements and exposes. For GICv2, the architectural SPI interval is INTIDs [32, 1020), i.e. 32 through 1019 inclusive. A provider-specific implemented-SPIs limit may be narrower. If GICv3 extended SPI support is added or already represented by the provider, its supported interval must be represented explicitly rather than truncated to GICv2 assumptions.

### Atomic reserve algorithm

1. Validate pointer/count shape and allocate the reservation plus immutable range copy outside the mutex.
2. Validate each proposed interval against provider bounds using wide arithmetic.
3. Enter `gc_msi_lock`.
4. Check every proposed interval against every existing reservation and against earlier entries in the same batch.
5. If any check fails, exit without publishing any entry.
6. Insert exactly one reservation record while still holding the mutex.
7. Store the opaque token in `*reservationp`, then unlock and return success.

The conflict check and insertion are one critical section. No observer can see partial batch publication. Free temporary allocations after unlocking on failure.

### Exact release algorithm

1. Reject a null token.
2. Enter `gc_msi_lock`.
3. Find the exact reservation-record pointer in this parent's list.
4. If absent, unlock and return failure; do not panic and do not match by base/count.
5. Remove the complete reservation record while holding the mutex.
6. Unlock, then free its range copy and record.

Release is all-or-nothing. The token is the ownership capability; range equality is not proof of ownership.

## 3. Consumer migration

### GICv2 provider

- Replace `gicv2_msi_range_t` entries and base/count functions with reservation records.
- Preserve `gc_msi_lock` as the sole protection for the registry.
- Keep the existing GICD lock separate; do not nest it with the reservation mutex.
- Update GICv2 child-op wrappers to return status and pass the token.
- Keep GETTARGET/SETTARGET exclusion semantics unchanged: any INTID covered by a live reservation returns `DDI_ENOTSUP`.

### GICv3 provider and MBI

- Use the same reservation implementation and locking discipline as GICv2, while applying GICv3 provider-specific supported bounds.
- GICv2m uses the same new callback pair as under GICv2.
- MBI must reserve its entire parsed discontiguous range array in one call. Convert the validated property pairs to a temporary `gic_msi_range_t[]`; publish once.
- If MBI batch reservation fails, unwind the MBI initialization state created before reservation (arena, device-state lock/list, and any successfully created IRM pool) and return initialization failure. Do not leave an unreserved but enabled MBI allocator.
- Set `gc_mbi_enabled` only after reservation succeeds.
- Preserve the current GICv3 detach policy. Do not add a speculative MBI unregister path unless provider teardown is made reachable and its lifetime ordering is proven.

### GICv2m child

- Store the reservation token in `gicv2m_state_t`.
- Reserve only after the frame's range and doorbell are validated and allocator setup has succeeded.
- If reservation fails, unwind all attach-time resources and return `DDI_FAILURE`.
- Keep `gicv2m_detach()` returning `DDI_FAILURE` for now. If detach is later enabled, release the exact token only after interrupt/device state is safely quiesced and before destroying child state.

## 4. MIP integration implications

BCM2712 MIP ranges are expressed to the GIC parent as architected INTIDs:

- MIP0: `[160, 224)` (64 INTIDs).
- MIP1: `[287, 295)` (8 INTIDs).

The MIP driver must reserve its complete parent interval before exposing MSI operations. The message-data offset is a separate MIP translation concern; it must not be applied to the GIC parent INTID reservation. MIP0 reserves one interval; MIP1 reserves one interval. Parent overlap checks protect against accidental conflict with GICv2m or other MBI owners.

## 5. Test plan

Tests must exercise the contract, not merely mirror implementation details:

- zero count, empty batch, null pointers, unsupported bounds, and 32-bit endpoint overflow;
- exact lower and upper parent boundaries;
- adjacent ranges accepted; overlapping ranges rejected;
- overlap between entries in the same batch rejected;
- conflict with an existing reservation rejected without publishing any part of the batch;
- successful release removes all ranges in one reservation;
- duplicate, stale, and wrong-parent tokens rejected without altering another owner;
- simultaneous competing reservations result in exactly one success for overlapping intervals;
- disjoint concurrent reservations both succeed;
- injected allocation failure leaves registry unchanged;
- injected validation/conflict failure leaves registry unchanged;
- GICv3 MBI multi-range reservation is all-or-nothing;
- GICv2m attach reservation failure unwinds the frame and does not expose MSI operations.

Concurrency tests should use the kernel test facilities available in this tree. If no suitable unit-test harness exists for these drivers, first add a small testable interval/registry helper with an explicit lock abstraction; do not claim that a host-side Python model proves kernel locking behavior.

## 6. Implementation sequence

1. Confirm provider-specific SPI bounds and all MBI setup unwind paths.
2. Add shared types and callback contract in `gic_ops.h`.
3. Implement the reservation registry in GICv2 and GICv3 with identical semantics.
4. Migrate GICv2m and GICv3 MBI callers.
5. Add kernel-oriented tests for interval validation, batch publication, token ownership, and concurrency.
6. Add MIP as a separate driver change after the parent API is stable.

## 7. Additional source findings to carry into implementation

The detailed GICv3 MBI audit confirms two adjacent hardening requirements:

- The current MBI range parser computes `base + count - 1` in 32-bit arithmetic and performs its explicit overflow check only afterward. The new shared validator must use a widened exclusive endpoint before any endpoint comparison or diagnostic formatting. The existing parser should delegate to that validator or be corrected in the same change.
- The MBI arena setup ignores the return value from `vmem_add()` for ranges after the first. A failed add must prevent MBI enablement and trigger cleanup; otherwise the advertised MBI range set and allocator contents can diverge.
- `ndi_irm_create()` failure is currently treated as optional (the MBI path continues with a null IRM pool). The migration must preserve that policy unless a separate design decision changes it. Cleanup should destroy an IRM pool only when creation succeeded.
- `gicv3_detach()` explicitly always returns `DDI_FAILURE`, matching the GICv2m detach refusal. The MBI reservation therefore remains provider-lifetime state in the current design; no MBI release callback is needed for the existing detach path.

These findings are source-level observations. They do not establish that the current code has been built or exercised on hardware.

## 8. Evidence and limits

This design is based on source inspection of `arm64-gate`, specifically:

- `usr/src/uts/armv8/sys/gic_ops.h`
- `usr/src/uts/armv8/io/gictwo.c`
- `usr/src/uts/armv8/io/gicthree.c`
- `usr/src/uts/armv8/io/gicv2m.c`

It is a design artifact, not a kernel implementation or build result. GICv3 uses `gc_maxsources` as the inclusive upper bound in its MBI parser; implementation must confirm that this field accurately represents the provider's implemented SPI ceiling for all supported configurations. MBI cleanup details must be implemented and reviewed alongside the reservation change.
