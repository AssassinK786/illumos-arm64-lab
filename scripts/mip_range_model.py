# SPDX-License-Identifier: Apache-2.0
"""Host-side model for BCM2712 MIP MSI range validation and allocation.

This is a design/test model, not an illumos driver and not copied from Linux.
The pinned Pi 5 DTS currently describes one range per MIP instance.
Tuple-order local indices below are a proposed multi-range contract, not behavior
established by the pinned driver or firmware.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

UINT32_MAX = (1 << 32) - 1
GIC_SPI = 0
IRQ_TYPE_EDGE_RISING = 4


class MipConfigError(ValueError):
    """Invalid firmware description or unsupported range topology."""


@dataclass(frozen=True)
class MsiRange:
    parent: str
    gic_spi_base: int
    count: int
    local_start: int
    trigger: int = IRQ_TYPE_EDGE_RISING


@dataclass(frozen=True)
class Vector:
    local_index: int
    message_data: int
    parent: str
    parent_spi: int
    trigger: int


def _u32(value: int, field: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= UINT32_MAX:
        raise MipConfigError(f"{field} must be an unsigned 32-bit integer")


def parse_ranges(
    tuples: Iterable[tuple[str, int, int, int]],
    *,
    msi_offset: int = 0,
) -> tuple[MsiRange, ...]:
    """Validate tuples of (parent-phandle-name, GIC SPI base, trigger, count).

    Local message-data indices are assigned consecutively in tuple order.
    Parent interrupt ranges remain independent; holes are never reserved.
    """
    _u32(msi_offset, "msi_offset")
    result: list[MsiRange] = []
    local = 0
    for index, item in enumerate(tuples):
        if len(item) != 4:
            raise MipConfigError(f"tuple {index} must contain parent, base, trigger, count")
        parent, base, trigger, count = item
        if not isinstance(parent, str) or not parent:
            raise MipConfigError(f"tuple {index} has an invalid parent")
        _u32(base, f"tuple {index} base")
        _u32(trigger, f"tuple {index} trigger")
        _u32(count, f"tuple {index} count")
        if count == 0:
            raise MipConfigError(f"tuple {index} has zero count")
        if trigger != IRQ_TYPE_EDGE_RISING:
            raise MipConfigError(f"tuple {index} must use edge-rising trigger")
        # The MIP implementation and GIC fwspec use 32-bit cells.
        if base + msi_offset + count - 1 > UINT32_MAX:
            raise MipConfigError(f"tuple {index} parent GIC SPI arithmetic overflows")
        if local + count > UINT32_MAX + 1:
            raise MipConfigError("local vector namespace overflows")
        if local + msi_offset + count - 1 > UINT32_MAX:
            raise MipConfigError("message-data arithmetic overflows")
        candidate = MsiRange(parent, base, count, local, trigger)
        for old in result:
            if old.parent == parent:
                a0, a1 = old.gic_spi_base, old.gic_spi_base + old.count
                b0, b1 = base, base + count
                if max(a0, b0) < min(a1, b1):
                    raise MipConfigError("overlapping parent interrupt ranges")
        result.append(candidate)
        local += count
    if not result:
        raise MipConfigError("at least one msi-ranges tuple is required")
    return tuple(result)


def register_ranges_atomically(
    ranges: tuple[MsiRange, ...],
    register,
    unregister,
    *,
    msi_offset: int = 0,
) -> None:
    """Register each shifted parent interval, rolling back in reverse on failure.

    Callbacks accept (parent, base, count, trigger). A false return is failure.
    This models a proposed checked parent API. Existing illumos GICv2 callbacks
    are void advisory range-registration operations and cannot report failure.
    """
    _u32(msi_offset, "msi_offset")
    completed: list[tuple[str, int, int, int]] = []
    try:
        for segment in ranges:
            base = segment.gic_spi_base + msi_offset
            _u32(base, "registered parent GIC SPI base")
            if register(segment.parent, base, segment.count, segment.trigger) is False:
                raise MipConfigError("parent range registration failed")
            completed.append((segment.parent, base, segment.count, segment.trigger))
    except Exception as original:
        rollback_errors = []
        for args in reversed(completed):
            try:
                if unregister(*args) is False:
                    rollback_errors.append(args)
            except Exception as rollback_error:
                rollback_errors.append((args, str(rollback_error)))
        if rollback_errors:
            raise MipConfigError(
                f"registration failed and rollback was incomplete: {rollback_errors}"
            ) from original
        raise


class MipVectorAllocator:
    """Small deterministic allocator model for MSI blocks and MSI-X vectors."""

    def __init__(self, ranges: tuple[MsiRange, ...], *, msi_offset: int = 0):
        if not ranges:
            raise MipConfigError("ranges cannot be empty")
        _u32(msi_offset, "msi_offset")
        self.ranges = ranges
        self.msi_offset = msi_offset
        self.capacity = max(r.local_start + r.count for r in ranges)
        self._used = [False] * self.capacity
        self._allocations: dict[int, int] = {}

    def _segment_for(self, local: int) -> MsiRange:
        for segment in self.ranges:
            if segment.local_start <= local < segment.local_start + segment.count:
                return segment
        raise MipConfigError("local vector is not covered by a parent range")

    def translate(self, local: int) -> Vector:
        segment = self._segment_for(local)
        parent_spi = segment.gic_spi_base + (local - segment.local_start) + self.msi_offset
        message_data = local + self.msi_offset
        _u32(parent_spi, "translated parent GIC SPI")
        _u32(message_data, "message data")
        return Vector(local, message_data, segment.parent, parent_spi, segment.trigger)

    def _reserve(self, start: int, count: int) -> int:
        if any(self._used[start:start + count]):
            raise MipConfigError("allocation overlaps an existing allocation")
        for local in range(start, start + count):
            self._segment_for(local)
        self._allocations[start] = count
        for local in range(start, start + count):
            self._used[local] = True
        return start

    def allocate_msi(self, count: int) -> int:
        """Allocate aligned power-of-two contiguous MSI vectors in one segment."""
        if count <= 0 or count & (count - 1):
            raise MipConfigError("MSI count must be a positive power of two")
        for start in range(0, self.capacity - count + 1):
            if start % count:
                continue
            end = start + count
            try:
                first = self._segment_for(start)
                last = self._segment_for(end - 1)
            except MipConfigError:
                continue
            if first is not last:
                continue
            if not any(self._used[start:end]):
                return self._reserve(start, count)
        raise MipConfigError("no aligned contiguous MSI block available")

    def allocate_msix(self) -> int:
        """Allocate one MSI-X vector; each call is independent."""
        for start, used in enumerate(self._used):
            if not used:
                return self._reserve(start, 1)
        raise MipConfigError("no MSI-X vector available")

    def free(self, start: int, count: int) -> None:
        if self._allocations.get(start) != count:
            raise MipConfigError("free does not match a live allocation")
        del self._allocations[start]
        for local in range(start, start + count):
            self._used[local] = False
