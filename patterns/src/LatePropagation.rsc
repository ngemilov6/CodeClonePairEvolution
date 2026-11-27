module LatePropagation

// Late propagation using matched copy paths and OmniCCG content hashes.
import List;
import Set;
import Genealogy;

data Finding = finding(int diverged, int propagated, bool converged, list[str] laggingFiles);

set[str] changedKeys(Transition t) = {m.key| m <- t.matches, m.beforeHash != m.afterHash};

set[str] unchangedKeys(Transition t) = {m.key| m <- t.matches, m.beforeHash == m.afterHash};

bool allKeysPresent(Transition t, set[str] keys)
    = t.matchable && size({m.key| m <- t.matches, m.key in keys}) == size(keys);

// Finding indices name the snapshots reached by the divergence and
// propagation transitions.
list[Finding] latePropagation(Lineage lineage) {
    ts = transitions(lineage);
    findings = [];
    
    if (size(ts) < 2)
        return findings;
    for (i <- [0..size(ts) - 1]) {
        divergence = ts[i];
        leading = changedKeys(divergence);
        lagging = unchangedKeys(divergence);
        
        if (size(leading) > 0 && size(lagging) > 0) {
            participants = leading + lagging;
            searching = true;
            
            if (i + 1 < size(ts)) {
                for (j <- [i + 1..size(ts) - 1]) {
                    later = ts[j];
                    if (searching) {
                        if (!allKeysPresent(later, participants)) {
                            searching = false;
                        }
                        else {
                            changedLagging = [m | m <- later.matches, m.key in lagging, m.beforeHash != m.afterHash];
                            
                            if (size(changedLagging) > 0) {
                                afterHashes = {m.afterHash| m <- later.matches, m.key in participants};
                                laggingFiles = [m.afterFile | m <- divergence.matches, m.key in lagging];
                                findings += finding(divergence.toIndex, later.toIndex, size(afterHashes) == 1, laggingFiles);
                                searching = false;
                            }
                        }
                    }
                }
            }
        }
    }
    return findings;
}