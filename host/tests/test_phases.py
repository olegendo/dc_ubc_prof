import unittest

import numpy as np

from dcubcprof.phases import Phases
from dcubcprof.profile import Samples
from tests.support import BASE

CYCLES = 1000000


def samples(rates, order):
    """Samples of 5 ms.  RATES: point -> function of the time in seconds,
    executions per sample."""
    result = Samples()
    lines = []
    for i, point in enumerate(order):
        lines.append(b"s %08x %u 0 %u %u\n" % (
            *point, rates[point](i * CYCLES / 200e6), CYCLES))
    result.parse(b"".join(lines))
    return result


class PhasesTest(unittest.TestCase):
    def test_alternating(self):
        # Two groups of addresses that never run together, in turns of 0.4 s.
        region = (BASE, 2)
        addresses = [(BASE + 2 * i, 0) for i in range(20)]
        rates = {region: lambda t: 1000}
        for i, a in enumerate(addresses):
            rates[a] = lambda t, i=i: 500 * (int(t / 0.4) % 2 == i % 2)
        random = np.random.default_rng(2)
        order = [([region] + addresses)[k] for k in random.integers(
            0, 21, 6000)]
        phases = Phases(samples(rates, order))
        profile = np.array([phases.profile(a) for a, _ in addresses])
        together = np.minimum(profile[0], profile).sum(1)
        self.assertGreater(together[2::2].min(), 0.8)
        self.assertLess(together[1::2].max(), 0.15)
        for a, _ in addresses:
            self.assertAlmostEqual(phases.addresses[a] / (250 * 6000), 1,
                                   delta=0.1)
        self.assertAlmostEqual(phases.share.sum(), 1)

    def test_late_address(self):
        # The region is busy in the first half only.  An address that was
        # counted in the second half alone still has executions in the first.
        region, early, late = (BASE, 2), (BASE, 0), (BASE + 2, 0)
        rates = {region: lambda t: 900 if t < 10 else 100}
        rates[early] = lambda t: rates[region](t) // 2
        rates[late] = lambda t: rates[region](t) // 10
        order = [region, early] * 1000 + [region, early, late, late] * 500
        phases = Phases(samples(rates, order))
        self.assertAlmostEqual(phases.addresses[late[0]] / (50 * 4000), 1,
                               delta=0.15)
        self.assertAlmostEqual(phases.addresses[early[0]] / (250 * 4000), 1,
                               delta=0.1)

    def test_never_executed(self):
        a = (BASE, 0)
        phases = Phases(samples({a: lambda t: 0}, [a] * 10))
        self.assertEqual(phases.addresses, {BASE: 0})
        self.assertIsNone(phases.profile(BASE))
        self.assertEqual(phases.visits, {BASE: 10})

    def test_no_samples(self):
        self.assertEqual(Phases(Samples()).addresses, {})


if __name__ == "__main__":
    unittest.main()
