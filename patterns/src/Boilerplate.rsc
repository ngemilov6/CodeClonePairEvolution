module Boilerplate

// Boiler-plating due to language in-expressiveness (Kapser and Godfrey, 2006),
// per clone pair: copies in the same directory that are kept in step by hand.
// An operational heuristic: it finds candidates, not why the code was copied.
import List;
import Genealogy;
import Pairs;
import Code;

// Joint changes that show the copies are kept in step: both got the same edit,
// in a commit that isn't large (large: commit hashes, see Commits.rsc).
@memo
list[int] evidenceSteps(PairHistory h, set[str] large)
    = [s | s <- togetherSteps(h), h.versions[s + 1].version.commit notin large,
           sameEdit(h.versions[s].tokensA, h.versions[s + 1].tokensA, h.versions[s].tokensB, h.versions[s + 1].tokensB)];

// When a pair is boiler-plating: see Periods.rsc.
