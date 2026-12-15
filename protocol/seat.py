from dataclasses import dataclass, field, replace
from enum import Enum


class Driver(Enum):
    HUMAN = "human"
    AGENT = "agent"


@dataclass(frozen=True, eq=False)
class Lease:
    driver: Driver


@dataclass(frozen=True)
class Seat:
    lease: Lease = field(default_factory=lambda: Lease(Driver.HUMAN))
    held: frozenset[str] = frozenset()

    def handoff(self, driver: Driver) -> "Seat":
        return Seat(Lease(driver))

    def hold(self, lease: Lease, action: str) -> "Seat":
        if lease != self.lease:
            return self
        return replace(self, held=self.held | {action})
