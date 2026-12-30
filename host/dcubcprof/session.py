"""One run of the sampling: the connection, the scheduler, the profile file and
the estimates."""

from . import choice
from .profile import sample_line
from .runner import Runner
from .sampling import Scheduler

# New addresses are chosen when the number of samples has grown by this share.
GROWTH_STEP = 0.1


class Session:
    """Takes samples until it is stopped.

    profile: the ProfileFile to continue.  estimator: has request (number) and
    poll ().  options: arguments of Runner."""

    def __init__(self, connection, profile, elf, estimator, text, notice,
                 seed=None, **options):
        self.scheduler = Scheduler(choice.first_regions(elf), seed)
        self.scheduler.resume(profile.samples.points,
                              profile.samples.visits())
        self.coverage = None
        self._file = profile.append()
        self._estimator = estimator
        self._next_request = 0
        self.runner = Runner(
            connection, self.scheduler,
            lambda addr: choice.check_word(elf, addr), choice.probes(elf),
            self._record, text, notice, **options)

    def _record(self, point, answer):
        self._file.write(sample_line(point, answer).encode())

    def step(self, until):
        """Go on, at most until UNTIL."""
        self.runner.step(until)
        advice = self._estimator.poll()
        if advice:
            self.scheduler.add_regions(advice.regions)
            self.scheduler.set_candidates(advice.addresses)
            self.coverage = advice.coverage
        elif (not self._estimator.busy and self.scheduler.regions_known
              and self.scheduler.n_address_samples >= self._next_request):
            self._next_request = (1 + GROWTH_STEP
                                  ) * self.scheduler.n_address_samples
            self._file.flush()
            # Enough for the time until the next advice is there.
            self._estimator.request(self.scheduler.wanted // 2 + 50)

    def flush(self):
        self._file.flush()

    def finish(self):
        """End the sampling on the target and close the file."""
        try:
            if not self.runner.closed:
                self.runner.finish()
        finally:
            self._file.close()
