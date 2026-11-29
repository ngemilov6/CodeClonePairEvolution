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

// The commit numbers of the separate changes.
list[int] separateChanges(PairHistory h) = [h.versions[s + 1].version.nr | s <- separateSteps(h)];

// At least `minimum` separate changes, never caught up, and in the lineage's
// last version still a clone pair whose copies differ.
bool isDivergence(PairHistory h, int minimum)
    = size(separateSteps(h)) >= minimum
    && latePropagation(h) == []
    && reachesEnd(h)
    && lastVersion(h).clone
    && lastVersion(h).a.hash != lastVersion(h).b.hash;
