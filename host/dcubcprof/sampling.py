"""The order of the samples: which point is counted next.

A point is an (address, mask); mask 0 is one address, others are regions."""

import collections
import math
import random

# Samples of each region before single addresses are counted, and the share of
# the samples that regions have afterwards.
REGION_ROUNDS = 4
SHARE_OF_REGIONS = 0.2

# Number of single addresses after n samples of single addresses:
# GROWTH * sqrt (n).  Then the samples of each address increase in the same way,
# with sqrt (n) / GROWTH.  A block without a count and a block with a noisy one
# both make the profile worse, and both get rarer while the program runs.  With
# 160 samples of addresses per second there are 310 addresses with 31 samples
# each after 1 minute, and 1000 with 97 after 10 minutes.
GROWTH = 3.2

# An address with less than this share of the usual number of samples is new
# and is counted CATCH_UP times as often as the others.
NEW = 0.8
CATCH_UP = 3


class Scheduler:
    """Decides what is counted next, and goes on for ever."""

    def __init__(self, regions, seed=None):
        self._random = random.Random(seed)
        self.visits = collections.Counter()
        self.regions = []
        self.addresses = []
        self._candidates = []
        self.n_address_samples = 0
        self._region_round = []
        self._address_round = []
        self._credit = 0.0
        self.add_regions(regions)

    def add_regions(self, regions):
        """Count these regions as well."""
        have = set(self.regions)
        self.regions += [r for r in regions if r not in have]

    def resume(self, points, visits):
        """Take over the samples of an earlier run."""
        for point, n in zip(points, visits):
            self.visits[point] = int(n)
            if point[1]:
                self.add_regions([point])
            else:
                self.addresses.append(point)
                self.n_address_samples += int(n)

    def set_candidates(self, points):
        """The addresses to be added next, the most important one first."""
        have = set(self.addresses)
        self._candidates = [p for p in points if p not in have][::-1]

    @property
    def wanted(self):
        """The number of addresses that there should be now."""
        # At the start there is no sample yet, but a few have to be chosen.
        return max(50, int(GROWTH * math.sqrt(self.n_address_samples)))

    def next(self):
        """The point of the next sample."""
        while len(self.addresses) < self.wanted and self._candidates:
            self._insert(self._candidates.pop())
        if self.addresses and self.regions_known:
            self._credit += SHARE_OF_REGIONS
            if self._credit < 1:
                return self._next_address()
            self._credit -= 1
        return self._next_region()

    @property
    def regions_known(self):
        """Whether all regions have been counted a few times."""
        return all(self.visits[r] >= REGION_ROUNDS for r in self.regions)

    def _insert(self, point):
        """Add an address, at a random place of the present round."""
        self.addresses.append(point)
        self._address_round.insert(self._random.randint(
            0, len(self._address_round)), point)

    def _next_region(self):
        if not self._region_round:
            self._region_round = self.regions[:]
            if not self.regions_known:
                self._region_round = [r for r in self.regions if
                                      self.visits[r] < REGION_ROUNDS]
            self._random.shuffle(self._region_round)
        return self._region_round.pop()

    def _next_address(self):
        """All addresses in random order, the new ones several times."""
        if not self._address_round:
            usual = self.n_address_samples / len(self.addresses)
            for point in self.addresses:
                new = self.visits[point] < NEW * usual
                self._address_round += [point] * (CATCH_UP if new else 1)
            self._random.shuffle(self._address_round)
        return self._address_round.pop()

    def counted(self, point):
        """A sample of the point was answered."""
        self.visits[point] += 1
        if not point[1]:
            self.n_address_samples += 1
