"""Which repositories run.py clones, starts and stops, so that each stratum ends
with `target` successes in its random draw order.

Per stratum, in draw order, excluded repositories left out:
- the sample is the shortest prefix with `target` successes, known once all of
  it has finished (the whole stratum if it has fewer successes);
- needed: the prefix in which successes and unfinished repositories together
  reach `target`. These must run; the largest go first, over all strata, so
  that the last ones don't run alone;
- extras: the next ones that did not fail, `count` of them, run ahead in draw
  order, so that a late failure finds its replacement running or done.

Every list of candidates here is one stratum in draw order.
"""
from dataclasses import dataclass

UNFINISHED = {"new", "planning", "running"}


@dataclass
class Candidate:
    repo: str
    stratum: str
    order: int
    state: str = "new"  # new, planning, running, success, failure or excluded
    size: int = 0  # commits × Java files, once planned
    planned: bool = False


def needed_end(stratum: list, target: int) -> int:
    """The position in stratum just after the needed prefix."""
    count = 0
    for position, x in enumerate(stratum):
        if count >= target:
            return position
        if x.state == "success" or x.state in UNFINISHED:
            count += 1
    return len(stratum)


def needed(stratum: list, target: int) -> list:
    return [x for x in stratum[:needed_end(stratum, target)] if x.state != "excluded"]


def sample(stratum: list, target: int):
    """The sample, or None while part of it has not finished."""
    prefix, successes = [], 0
    for x in stratum:
        if successes >= target:
            break
        if x.state == "excluded":
            continue
        if x.state in UNFINISHED:
            return None
        prefix.append(x)
        successes += x.state == "success"
    return prefix


def extras(stratum: list, target: int, count: int) -> list:
    return [x for x in stratum[needed_end(stratum, target):] if x.state not in ("excluded", "failure")][:count]


def incomplete(strata: dict, target: int) -> list:
    return [stratum for stratum in strata.values() if sample(stratum, target) is None]


def to_plan(strata: dict, target: int, count: int) -> list:
    """The candidates to clone and count before they can be started."""
    return [x for stratum in incomplete(strata, target)
            for x in needed(stratum, target) + extras(stratum, target, count) if not x.planned]


def to_start(strata: dict, target: int, count: int, free: int) -> list:
    """At most `free` candidates to start: needed ones, the largest first, then extras."""
    open_strata = incomplete(strata, target)
    start = sorted((x for stratum in open_strata for x in needed(stratum, target) if x.state == "new" and x.planned),
                   key=lambda x: -x.size)[:free]
    for stratum in open_strata:
        start += [x for x in extras(stratum, target, count) if x.state == "new" and x.planned]
    return start[:free]


def to_stop(strata: dict, target: int) -> list:
    """Running candidates of complete strata: beyond their sample, no longer of use."""
    return [x for stratum in strata.values() if sample(stratum, target) is not None
            for x in stratum if x.state in ("planning", "running")]


def complete(strata: dict, target: int) -> bool:
    return not incomplete(strata, target)
