import collections
import unittest

from dcubcprof.sampling import REGION_ROUNDS, Scheduler

REGIONS = [(0x8c010000 + i * 4096, 2) for i in range(10)]
ADDRESSES = [(0x8c010000 + i * 2, 0) for i in range(2000)]


class SamplingTest(unittest.TestCase):
    def take(self, scheduler, number):
        points = []
        for _ in range(number):
            points.append(scheduler.next())
            scheduler.counted(points[-1])
        return points

    def test_regions_first(self):
        scheduler = Scheduler(REGIONS, 1)
        scheduler.set_candidates(ADDRESSES)
        points = self.take(scheduler, REGION_ROUNDS * len(REGIONS))
        self.assertEqual(set(collections.Counter(points).values()),
                         {REGION_ROUNDS})
        # Regions are counted afterwards as well.
        later = self.take(scheduler, 1000)
        self.assertAlmostEqual(sum(m != 0 for _, m in later), 200, delta=2)

    def test_without_advice(self):
        points = self.take(Scheduler(REGIONS, 1), 100)
        self.assertEqual(set(points), set(REGIONS))

    def test_growth(self):
        scheduler = Scheduler(REGIONS, 1)
        scheduler.set_candidates(ADDRESSES)
        numbers = []
        for _ in range(3):
            self.take(scheduler, 20000)
            numbers.append(len(scheduler.addresses))
            # The most important addresses are first, and new ones catch up.
            self.assertEqual(scheduler.addresses,
                             ADDRESSES[:len(scheduler.addresses)])
            visits = sorted(scheduler.visits[a] for a in scheduler.addresses)
            self.assertGreater(visits[len(visits) // 5],
                               0.6 * visits[len(visits) // 2])
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertAlmostEqual(numbers[2] / numbers[0], 3 ** 0.5, 1)

    def test_all_in_a_round(self):
        scheduler = Scheduler(REGIONS[:1], 1)
        scheduler.resume(ADDRESSES[:300], [1000] * 300)
        points = self.take(scheduler, 1000)
        single = [p for p in points if p[1] == 0]
        self.assertEqual(len(set(single[:300])), 300)

    def test_new_region(self):
        scheduler = Scheduler(REGIONS[:2], 1)
        self.take(scheduler, 100)
        scheduler.add_regions(REGIONS[:3])
        self.assertEqual(scheduler.regions, REGIONS[:3])
        points = self.take(scheduler, REGION_ROUNDS)
        self.assertEqual(set(points) - set(REGIONS[:2]), {REGIONS[2]})


if __name__ == "__main__":
    unittest.main()
