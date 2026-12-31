# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the host-side BCM2712 MIP range model."""
import unittest

from scripts.mip_range_model import (
    GICV2_SPI_MAX,
    MipConfig,
    MipConfigError,
    MipVectorAllocator,
    MsiRange,
    parse_ranges,
    register_ranges_with_rollback,
)


class RangeValidationTests(unittest.TestCase):
    def test_pi5_mip0_mapping(self):
        config = parse_ranges([("gicv2", 128, 4, 64)])
        alloc = MipVectorAllocator(config)
        first, last = alloc.translate(0), alloc.translate(63)
        self.assertEqual((first.parent_spi, first.message_data), (128, 0))
        self.assertEqual((last.parent_spi, last.message_data), (191, 63))
        self.assertEqual((first.parent_spi + 32, last.parent_spi + 32), (160, 223))

    def test_pi5_mip1_offset_applies_to_parent_and_message(self):
        config = parse_ranges([("gicv2", 247, 4, 8)], msi_offset=8)
        alloc = MipVectorAllocator(config)
        first, last = alloc.translate(0), alloc.translate(7)
        self.assertEqual((first.parent_spi, first.message_data), (255, 8))
        self.assertEqual((last.parent_spi, last.message_data), (262, 15))
        self.assertEqual((first.parent_spi + 32, last.parent_spi + 32), (287, 294))

    def test_discontiguous_parent_ranges_keep_local_namespace_dense(self):
        config = parse_ranges([("gicv2", 128, 4, 4), ("gicv2", 200, 4, 4)])
        alloc = MipVectorAllocator(config)
        self.assertEqual(alloc.translate(3).parent_spi, 131)
        self.assertEqual(alloc.translate(4).parent_spi, 200)
        self.assertEqual(alloc.translate(4).message_data, 4)

    def test_zero_count_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 0)])

    def test_gicv2_low_and_high_spi_boundaries(self):
        self.assertEqual(parse_ranges([("gicv2", 0, 4, 1)]).ranges[0].gic_spi_base, 0)
        self.assertEqual(parse_ranges([("gicv2", GICV2_SPI_MAX, 4, 1)]).ranges[0].gic_spi_base,
                         GICV2_SPI_MAX)

    def test_gicv2_range_crossing_maximum_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", GICV2_SPI_MAX, 4, 2)])

    def test_offset_that_pushes_range_outside_gicv2_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", GICV2_SPI_MAX, 4, 1)], msi_offset=1)

    def test_u32_overflow_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 0xFFFFFFFE, 4, 4)])

    def test_overlap_rejected_but_adjacent_allowed(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 8), ("gicv2", 135, 4, 4)])
        self.assertEqual(len(parse_ranges([
            ("gicv2", 128, 4, 8), ("gicv2", 136, 4, 4)
        ]).ranges), 2)

    def test_invalid_parent_and_trigger_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("", 128, 4, 1)])
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 1, 1)])

    def test_duplicate_parent_ranges_rejected(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 8), ("gicv2", 128, 4, 8)])

    def test_allocator_rejects_non_config_and_invalid_manual_ranges(self):
        with self.assertRaises(MipConfigError):
            MipVectorAllocator(())
        bad = MipConfig((MsiRange("gicv2", 128, 2, 1),), 0)
        with self.assertRaises(MipConfigError):
            MipVectorAllocator(bad)
        bad = MipConfig((MsiRange("gicv2", GICV2_SPI_MAX, 2, 0),), 0)
        with self.assertRaises(MipConfigError):
            MipVectorAllocator(bad)
        bad = MipConfig((MsiRange("gicv2", 128, 1, "0"),), 0)
        with self.assertRaises(MipConfigError):
            MipVectorAllocator(bad)

    def test_model_capacity_is_bounded(self):
        with self.assertRaises(MipConfigError):
            parse_ranges([("gicv2", 128, 4, 1 << 17)])

    def test_offset_is_owned_by_config_for_all_operations(self):
        config = parse_ranges([("gicv2", 247, 4, 8)], msi_offset=8)
        alloc = MipVectorAllocator(config)
        self.assertEqual(alloc.translate(0).message_data, 8)
        registered = []
        register_ranges_with_rollback(config, lambda *args: registered.append(args) or True,
                                      lambda *args: True)
        self.assertEqual(registered, [("gicv2", 255, 8, 4)])
        self.assertIs(alloc.config, config)
        self.assertEqual(alloc.msi_offset, 8)

    def test_registration_compensation_is_reverse_order_and_not_atomic(self):
        config = parse_ranges([
            ("gicv2", 128, 4, 4), ("gicv2", 200, 4, 4), ("gicv2", 300, 4, 4)
        ])
        registered, unregistered = [], []

        def register(*args):
            if args[1] == 300:
                return False
            registered.append(args)
            return True

        def unregister(*args):
            unregistered.append(args)
            return True

        with self.assertRaises(MipConfigError):
            register_ranges_with_rollback(config, register, unregister)
        self.assertEqual(unregistered, list(reversed(registered)))

    def test_registration_exception_compensates_prior_successes(self):
        config = parse_ranges([("gicv2", 128, 4, 2), ("gicv2", 200, 4, 2)])
        unregistered = []

        def register(*args):
            if args[1] == 200:
                raise RuntimeError("injected failure")
            return True

        with self.assertRaises(RuntimeError):
            register_ranges_with_rollback(config, register,
                                          lambda *args: unregistered.append(args) or True)
        self.assertEqual(unregistered, [("gicv2", 128, 2, 4)])


class AllocationTests(unittest.TestCase):
    def test_msi_requires_power_of_two_and_message_alignment(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 32)]))
        self.assertEqual(alloc.allocate_msi(4), 0)
        self.assertEqual(alloc.allocate_msi(2), 4)
        with self.assertRaises(MipConfigError):
            alloc.allocate_msi(3)

    def test_nonzero_offset_aligns_message_data_not_local_index(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 247, 4, 32)], msi_offset=8))
        self.assertEqual(alloc.allocate_msi(16), 8)
        self.assertEqual(alloc.translate(8).message_data % 16, 0)

    def test_msi_block_does_not_cross_discontiguous_parent_boundary(self):
        alloc = MipVectorAllocator(parse_ranges([
            ("gicv2", 128, 4, 2), ("gicv2", 200, 4, 2)
        ]))
        with self.assertRaises(MipConfigError):
            alloc.allocate_msi(4)

    def test_msix_allocates_individual_vectors(self):
        alloc = MipVectorAllocator(parse_ranges([
            ("gicv2", 128, 4, 2), ("gicv2", 200, 4, 2)
        ]))
        self.assertEqual([alloc.allocate_msix() for _ in range(4)], [0, 1, 2, 3])
        with self.assertRaises(MipConfigError):
            alloc.allocate_msix()

    def test_fragmentation_and_reuse_after_free(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 16)]))
        a = alloc.allocate_msix()
        b = alloc.allocate_msix()
        c = alloc.allocate_msix()
        alloc.free(b, 1)
        self.assertEqual(alloc.allocate_msi(2), 4)
        alloc.free(a, 1)
        alloc.free(c, 1)
        self.assertEqual(alloc.allocate_msix(), 0)

    def test_free_requires_exact_live_allocation(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 8)]))
        start = alloc.allocate_msi(4)
        with self.assertRaises(MipConfigError):
            alloc.free(start, 2)
        alloc.free(start, 4)
        with self.assertRaises(MipConfigError):
            alloc.free(start, 4)

    def test_invalid_public_arguments_rejected(self):
        alloc = MipVectorAllocator(parse_ranges([("gicv2", 128, 4, 8)]))
        for bad in (True, 0, -1, 1.5, "2"):
            with self.assertRaises(MipConfigError):
                alloc.allocate_msi(bad)
        with self.assertRaises(MipConfigError):
            alloc.translate(True)
        with self.assertRaises(MipConfigError):
            alloc.free(True, 1)
        with self.assertRaises(MipConfigError):
            alloc.free(0, True)


if __name__ == "__main__":
    unittest.main()
