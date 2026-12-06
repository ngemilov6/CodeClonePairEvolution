module Divergence

// Divergence, per clone pair: the two copies stay clones but evolve separately.
// An adaptation of independent evolution (Aversano et al., CSMR 2007;
// Bettenburg et al., WCRE 2009), which does not require them to stay clones.
import List;
import Genealogy;
import Pairs;
import LatePropagation;

// One separate change can be a forgotten update; several suggest separate evolution.
public int MIN_SEPARATE_CHANGES = 2;

// Separate changes that are neither propagated later nor a propagation themselves.
list[int] independentSteps(PairHistory h) {
    p = propagations(h);
    involved = {s | <s, _> <- p} + {t | <_, t> <- p};
    return [s | s <- separateSteps(h), s notin involved];
}

// The commit numbers of the independent changes.
list[int] separateChanges(PairHistory h) = [h.versions[s + 1].version.nr | s <- independentSteps(h)];

// When a pair diverges: see Periods.rsc.
