# SPDX-License-Identifier: Apache-2.0
"""Host-side model for BCM2712 MIP MSI range validation and allocation.

This is a design/test model, not an illumos driver. The pinned Pi 5 DTS and
Linux driver describe one range per MIP instance. Tuple-order local numbering
is a proposed multi-range contract, not established firmware behavior.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

UINT32_MAX = (1 << 32) - 1
GICV2_SPI_MIN = 0
# GICv2 architected INTIDs end at 1019; DT SPI numbers are INTID - 32.
GICV2_SPI_MAX = 1019 - 32
IRQ_TYPE_EDGE_RISING = 4
MAX_MODEL_VECTORS = 1 << 16


class MipConfigError(ValueError):
    """Invalid firmware description, allocation request, or range topology."""


def _u32(value: int, field: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= UINT32_MAX:
        raise MipConfigError(f"{field} must be an unsigned 32-bit integer")


def _positive_int(value: int, field: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise MipConfigError(f"{field} must be a positive integer")


@dataclass(frozen=True)
class MsiRange:
    parent: str
    gic_spi_base: int
    count: int
    local_start: int
    trigger: int = IRQ_TYPE_EDGE_RISING


@dataclass(frozen=True)
class MipConfig:
    """Validated ranges and the single offset used by every model operation."""
    ranges: tuple[MsiRange, ...]
    msi_offset: int

    @property
    def capacity(self) -> int:
        return sum(segment.count for segment in self.ranges)


@dataclass(frozen=True)
class Vector:
    local_index: int
    message_data: int
    parent: str
    parent_spi: int
    trigger: int


def _validate_segments(ranges: tuple[MsiRange, ...], msi_offset: int) -> None:
    _u32(msi_offset, "msi_offset")
    if not isinstance(ranges, tuple):
        raise MipConfigError("ranges must be an immutable tuple")
    if not ranges:
        raise MipConfigError("at least one msi-ranges tuple is required")
    expected_local = 0
    for index, segment in enumerate(ranges):
        if not isinstance(segment, MsiRange):
            raise MipConfigError(f"range {index} is not an MsiRange")
        if not isinstance(segment.parent, str) or not segment.parent:
            raise MipConfigError(f"range {index} has an invalid parent")
        _u32(segment.gic_spi_base, f"range {index} base")
        _u32(segment.local_start, f"range {index} local start")
        _positive_int(segment.count, f"range {index} count")
        _u32(segment.trigger, f"range {index} trigger")
        if segment.trigger != IRQ_TYPE_EDGE_RISING:
            raise MipConfigError(f"range {index} must use edge-rising trigger")
        if segment.local_start != expected_local:
            raise MipConfigError("local ranges must be dense, ordered, and non-overlapping")
        last_spi = segment.gic_spi_base + msi_offset + segment.count - 1
        if segment.gic_spi_base + msi_offset < GICV2_SPI_MIN or last_spi > GICV2_SPI_MAX:
            raise MipConfigError(f"range {index} is outside the GICv2 SPI domain")
        if expected_local + msi_offset + segment.count - 1 > UINT32_MAX:
            raise MipConfigError("message-data arithmetic overflows")
        for old in ranges[:index]:
            if old.parent == segment.parent:
                old_start = old.gic_spi_base + msi_offset
                old_end = old_start + old.count
                new_start = segment.gic_spi_base + msi_offset
                new_end = new_start + segment.count
                if new_start < old_end and old_start < new_end:
                    raise MipConfigError("overlapping parent interrupt ranges")
        expected_local += segment.count
        if expected_local > MAX_MODEL_VECTORS:
            raise MipConfigError(f"model capacity exceeds {MAX_MODEL_VECTORS} vectors")


def parse_ranges(
    tuples: Iterable[tuple[str, int, int, int]],
    *,
    msi_offset: int = 0,
) -> MipConfig:
    """Parse (parent-name, GIC SPI base, trigger, count) tuples."""
    _u32(msi_offset, "msi_offset")
    result: list[MsiRange] = []
    local = 0
    for index, item in enumerate(tuples):
        try:
            if len(item) != 4:
                raise MipConfigError(f"tuple {index} must contain parent, base, trigger, count")
            parent, base, trigger, count = item
        except (TypeError, ValueError) as exc:
            if isinstance(exc, MipConfigError):
                raise
            raise MipConfigError(f"tuple {index} is malformed") from exc
        if not isinstance(parent, str) or not parent:
            raise MipConfigError(f"tuple {index} has an invalid parent")
        _u32(base, f"tuple {index} base")
        _u32(trigger, f"tuple {index} trigger")
        _positive_int(count, f"tuple {index} count")
        result.append(MsiRange(parent, base, count, local, trigger))
        local += count
    config = MipConfig(tuple(result), msi_offset)
    _validate_segments(config.ranges, config.msi_offset)
    return config


def register_ranges_with_rollback(
    config: MipConfig,
    register: Callable[[str, int, int, int], object],
    unregister: Callable[[str, int, int, int], object],
) -> None:
    """Sequential registration with best-effort reverse compensation.

    This is NOT atomic: intermediate registrations may be observable. A callback
    returning False or raising is required to have made no partial change.
    Existing illumos GICv2 range callbacks are void and do not implement this
    checked contract. A production API needs locked batch publication and
    ownership-aware release, rather than this helper.
    """
    if not isinstance(config, MipConfig):
        raise MipConfigError("config must be a validated MipConfig")
    _validate_segments(config.ranges, config.msi_offset)
    completed: list[tuple[str, int, int, int]] = []
    try:
        for segment in config.ranges:
            args = (segment.parent, segment.gic_spi_base + config.msi_offset,
                    segment.count, segment.trigger)
            if register(*args) is False:
                raise MipConfigError("parent range registration failed")
            completed.append(args)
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
                f"registration failed and compensation was incomplete: {rollback_errors}"
            ) from original
        raise


class MipVectorAllocator:
    """Deterministic allocator model for MSI blocks and individual MSI-X vectors."""

    def __init__(self, config: MipConfig):
        if not isinstance(config, MipConfig):
            raise MipConfigError("allocator requires a validated MipConfig")
        _validate_segments(config.ranges, config.msi_offset)
        self.config = config
        self.ranges = config.ranges
        self.msi_offset = config.msi_offset
        self.capacity = config.capacity
        self._used = [False] * self.capacity
        self._allocations: dict[int, int] = {}

    def _segment_for(self, local: int) -> MsiRange:
        for segment in self.ranges:
            if segment.local_start <= local < segment.local_start + segment.count:
                return segment
        raise MipConfigError("local vector is not covered by a parent range")

    def translate(self, local: int) -> Vector:
        if not isinstance(local, int) or isinstance(local, bool) or not 0 <= local < self.capacity:
            raise MipConfigError("local vector index is outside the configured range")
        segment = self._segment_for(local)
        parent_spi = segment.gic_spi_base + (local - segment.local_start) + self.msi_offset
        message_data = local + self.msi_offset
        _u32(message_data, "message data")
        if not GICV2_SPI_MIN <= parent_spi <= GICV2_SPI_MAX:
            raise MipConfigError("translated parent SPI is outside the GICv2 domain")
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
        """Allocate an aligned power-of-two block; message data must be aligned."""
        _positive_int(count, "MSI count")
        if count & (count - 1):
            raise MipConfigError("MSI count must be a power of two")
        for start in range(0, self.capacity - count + 1):
            if (start + self.msi_offset) % count:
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
        if not isinstance(start, int) or isinstance(start, bool):
            raise MipConfigError("allocation start must be an integer")
        _positive_int(count, "allocation count")
        if self._allocations.get(start) != count:
            raise MipConfigError("free does not match a live allocation")
        del self._allocations[start]
        for local in range(start, start + count):
            self._used[local] = False
