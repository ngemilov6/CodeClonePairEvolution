module Boilerplate

// Boiler-plating due to language in-expressiveness (Kapser and Godfrey, 2006),
// per clone pair: copies in the same directory that are kept in step by hand.
// An operational heuristic: it finds candidates, not why the code was copied.
import List;
import Genealogy;
import Pairs;

// In the same directory and a clone pair in every version; changed together at
// least once and never one alone; not identical in the last version.
bool isBoilerplate(PairHistory h)
    = all(pv <- h.versions, pv.clone, directory(pv.a.file) == directory(pv.b.file))
    && togetherSteps(h) != []
    && [s | s <- steps(h), changedA(h, s) != changedB(h, s)] == []
    && lastVersion(h).a.hash != lastVersion(h).b.hash;

int changedTogether(PairHistory h) = size(togetherSteps(h));
