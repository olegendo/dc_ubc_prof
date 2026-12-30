"""The phases of a program: what is executed together, from samples of one
address at a time.

A sample says how often one point was executed during a few milliseconds.  The
program is taken as a sequence of phases, e.g. physics, drawing, loading.  In
each phase every point has a certain rate, and a phase can come back many times.
Nothing is assumed about when, and the program does not have to repeat its
work.  Phases and rates are found together (hidden Markov model, EM algorithm):

  * from the rates, how probable each phase is at each time: all samples of a
    short time say something about it, and phases do not change all the time;
  * from these probabilities, the rate of each point in each phase.

An address that was counted late has no samples in the early phases, and any
address has only a few in some of them.  There its rate follows the rate of its
region, which is counted all the time: rate = share of the address in the region
* rate of the region in this phase.

The result has the count of each address over the whole time, corrected for
the phases that its samples happened to meet, and its distribution over the
phases, which says how often two pieces of code run at the same time."""

import numpy as np

from .protocol import CLOCK, REGION_BITS

STEP = 0.05                     # seconds, the time in which the phase is one
MAX_STEPS = 24000
PHASES = 32
ROUNDS = 20
# In the first rounds the samples have less weight, so that the random start
# matters less.
SLOW_ROUNDS = 10
BLOCK = 10                      # steps with the same phases at the start

# The assumed rate of a point in a phase has the weight of so many samples.
PRIOR = 0.3
FLOOR = 1e-3                    # smallest rate, relative to the mean
MIN_REGION = 0.02               # added to the relative rates of regions


class Phases:
    """regions: (address, mask) -> count over the whole time.  addresses:
    address -> count.  visits: address -> number of samples.  share: of the
    time that each phase has."""

    def __init__(self, samples, step=STEP, n_phases=PHASES):
        self._points = points = samples.points
        n = len(points)
        self._n = n
        count = np.bincount(samples.point, samples.count, n)
        cycles = np.maximum(np.bincount(samples.point, samples.cycles, n), 1)
        mean = count / cycles
        self._region = self._regions_of_addresses()
        self._active = mean > 0
        seconds = samples.total / (CLOCK * 1e6)
        steps = int(np.clip(seconds / step, 1, MAX_STEPS))
        # Samples of points that are never executed say nothing.
        use = self._active[samples.point]
        self._point = samples.point[use]
        middle = samples.begin[use] + samples.cycles[use] / 2
        self._step = np.minimum((middle / max(samples.total, 1)
                                 * steps).astype(int), steps - 1)
        # Counts relative to the mean.  The fit has their square roots, since
        # samples of one phase differ by more than chance.
        value = samples.count[use] / (mean[self._point]
                                      * samples.cycles[use])
        n_phases = min(n_phases, steps)
        probability = self._fit(np.sqrt(value), steps, n_phases)
        rate = self._rates(probability, value)
        self.share = probability.mean(0)
        self.n_bins = n_phases
        self._executed = rate * self.share * mean[:, None]
        total = self._executed.sum(1) * samples.total
        visits = samples.visits()
        self.regions, self.addresses, self.visits = {}, {}, {}
        self._row = {}
        for i, (addr, mask) in enumerate(points):
            if mask:
                self.regions[addr, mask] = float(total[i])
            else:
                self.addresses[addr] = float(total[i])
                self.visits[addr] = int(visits[i])
                self._row[addr] = i

    def _regions_of_addresses(self):
        """For each address the index of its smallest region, or -1."""
        index = {p: i for i, p in enumerate(self._points) if p[1]}
        result = np.full(self._n, -1)
        for i, (addr, mask) in enumerate(self._points):
            if mask:
                continue
            for size, bits in sorted(REGION_BITS.items()):
                region = index.get((addr >> bits << bits, size))
                if region is not None:
                    result[i] = region
                    break
        return result

    def _sums(self, probability, value):
        """Sums of VALUE (per sample) by point and phase."""
        return np.stack([np.bincount(self._point, value * p[self._step],
                                     self._n) for p in probability.T], 1)

    def _rates(self, probability, value):
        """The mean of VALUE of each point in each phase."""
        total = self._sums(probability, value)
        number = self._sums(probability, np.ones(len(value)))
        mean = total.sum(1) / np.maximum(number.sum(1), 1e-9)
        rate = (total + PRIOR * mean[:, None]) / (number + PRIOR)
        rows = np.where((self._region >= 0) & self._active)[0]
        rows = rows[self._active[self._region[rows]]]
        region = rate[self._region[rows]]
        region = region + MIN_REGION * region.mean(1, keepdims=True) + 1e-9
        part = total[rows].sum(1) / np.maximum((number[rows] * region).sum(1),
                                               1e-9)
        rate[rows] = ((total[rows] + PRIOR * part[:, None] * region)
                      / (number[rows] + PRIOR))
        return rate

    def _fit(self, value, steps, n_phases):
        """The probability of each phase in each step."""
        random = np.random.default_rng(1)
        probability = np.repeat(random.dirichlet(
            np.full(n_phases, 0.3), steps // BLOCK + 1), BLOCK, 0)[:steps]
        change = np.full((n_phases, n_phases), 0.1 / n_phases)
        change += 0.9 * np.eye(n_phases)
        for i in range(ROUNDS):
            rate = np.maximum(self._rates(probability, value), FLOOR)
            weight = 2 * min(1, (i + 1) / (SLOW_ROUNDS + 1))
            # Logarithm of the probability of the samples of each step.
            fit = np.stack([np.bincount(
                self._step, value * np.log(r)[self._point] - r[self._point],
                steps) for r in rate.T], 1) * weight
            fit = np.exp(fit - fit.max(1, keepdims=True)) + 1e-12
            probability, change = _forward_backward(
                fit, probability.mean(0), change)
        return probability

    def profile(self, addr):
        """Distribution of the count of an address over the phases (sum 1), or
        None if it is never executed."""
        part = self._executed[self._row[addr]]
        total = part.sum()
        return part / total if total > 0 else None


def _forward_backward(fit, start, change):
    """The probability of each phase in each step from FIT, the probability of
    the samples of the step in each phase, and the new probabilities of the
    changes from one phase to another."""
    steps, n = fit.shape
    forward = np.empty((steps, n))
    backward = np.ones((steps, n))
    after = np.empty((steps, n))
    x = start * fit[0]
    forward[0] = x / x.sum()
    for t in range(1, steps):
        x = (forward[t - 1] @ change) * fit[t]
        forward[t] = x / x.sum()
    x = np.ones(n)
    for t in range(steps - 1, 0, -1):
        after[t] = fit[t] * x
        x = change @ after[t]
        x /= x.sum()
        backward[t - 1] = x
    if steps > 1:
        scale = ((forward[:-1] @ change) * after[1:]).sum(1)
        pairs = (forward[:-1] / np.maximum(scale, 1e-300)[:, None]
                 ).T @ after[1:] * change + 0.1 / n
        change = pairs / pairs.sum(1, keepdims=True)
    probability = forward * backward
    return probability / probability.sum(1, keepdims=True), change
