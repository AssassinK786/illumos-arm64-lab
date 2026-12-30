# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the host-side BCM2712 MIP range model."""
import unittest

from scripts.mip_range_model import (
    MipConfigError,
    MipVectorAllocator,
    parse_ranges,
    register_ranges_atomically,
)


class RangeValidationTests(unittest.TestCase):
    def test_pi5_mip0_mapping(self):
        ranges = parse_ranges([("gicv2", 128, 4, 64)])
        alloc = MipVectorAllocator(ranges)
        first = alloc.translate(0)
        last = alloc.translate(63)
        self.assertEqual(first.parent_spi, 128)
        self.assertEqual(first.parent_spi + 32, 160)  # GICv2 architected INTID
        self.assertEqual(last.parent_spi, 191)
        self.assertEqual(last.parent_spi + 32, 223)
        self.assertEqual(first.message_data, 0)
        self.assertEqual(last.message_data, 63)

    def test_pi5_mip1_offset_applies_to_parent_and_message(self):
        ranges = parse_ranges([("gicv2", 247, 4, 8)], msi_offset=8)
        alloc = MipVectorAllocator(ranges, msi_offset=8)
        first = alloc.translate(0)
        last = alloc.translate(7)
        self.assertEqual(first.parent_spi, 255)
        self.assertEqual(first.parent_spi + 32, 287)  # GICv2 architected INTID
        self.assertEqual(last.parent_spi, 262)
        self.assertEqual(last.parent_spi + 32, 294)
        self.assertEqual(first.message_data, 8)
        self.assertEqual(last.message_data, 15)

    def test_discontiguous_parent_ranges_keep_local_namespace_dense(self):
        ranges = parse_ranges([
            ("gicv2", 128, 4, 4),
            ("gicv2", 200, 4, 4),
        ])
        alloc = MipVectorAllocator(ranges)
        self.assertEqual(alloc.translate(3).parent_spi, 131)
        self.assertEqual(alloc.translate(4).parent_spi, 200)
        self.assertEqual(alloc.translate(4).message_data, 4)

    def test_zero_count_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 0)])

    def test_parent_range_overflow_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 0xFFFFFFFE, 4, 4)])

    def test_offset_overflow_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 0xFFFFFFF0, 4, 32)], msi_offset=16)

    def test_overlap_rejected_but_adjacent_allowed(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 8), ("gicv2", 135, 4, 4)])
        self.assertEqual(len(parse_ranges([
            ("gicv2", 128, 4, 8), ("gicv2", 136, 4, 4)
        ])), 2)

    def test_invalid_parent_and_trigger_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("", 128, 4, 1)])
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 1, 1)])

    def test_duplicate_parent_names_checked_for_overlap(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 8), ("gicv2", 128, 4, 8)])

    def test_parent_registration_uses_shifted_spi_range(self):
        ranges = parse_ranges([("gicv2", 247, 4, 8)], msi_offset=8)
        registered = []
        register_ranges_atomically(
            ranges,
            lambda *args: registered.append(args) or True,
            lambda *args: True,
            msi_offset=8,
        )
        self.assertEqual(registered, [("gicv2", 255, 8, 4)])

    def test_registration_failure_rolls_back_prior_ranges_in_reverse(self):
        ranges = parse_ranges([
            ("gicv2", 128, 4, 4),
            ("gicv2", 200, 4, 4),
            ("gicv2", 300, 4, 4),
        ])
        registered = []
        unregistered = []

        def register(*args):
            if args[1] == 300:
                return False
            registered.append(args)
            return True

        def unregister(*args):
            unregistered.append(args)
            return True

        with self.assertRaises(MipConfigError):
            register_ranges_atomically(ranges, register, unregister)
        self.assertEqual(unregistered, list(reversed(registered)))


class AllocationTests(unittest.TestCase):
    def test_msi_requires_power_of_two_and_alignment(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 16)]))
        self.assertEqual(alloc.allocate_msi(4), 0)
        self.assertEqual(alloc.allocate_msi(2), 4)
        with self.assertRaises(MipConfigError):
            alloc.allocate_msi(3)

    def test_msi_block_does_not_cross_discontiguous_parent_boundary(self):
        alloc = MipVectorAllocator(parse_ranges([
            ("gicv2", 128, 4, 2),
            ("gicv2", 200, 4, 2),
        ]))
        with self.assertRaises(MipConfigError):
            alloc.allocate_msi(4)

    def test_msix_allocates_individual_vectors(self):
        alloc = MipVectorAllocator(parse_ranges([
            ("gicv2", 128, 4, 2),
            ("gicv2", 200, 4, 2),
        ]))
        self.assertEqual([alloc.allocate_msix() for _ in range(4)], [0, 1, 2, 3])
        with self.assertRaises(MipConfigError):
            alloc.allocate_msix()

    def test_free_requires_exact_live_allocation(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 8)]))
        start = alloc.allocate_msi(4)
        alloc.free(start, 4)
        with self.assertRaises(MipConfigError):
            alloc.free(start, 4)


if __name__ == "__main__":
    unittest.main()
