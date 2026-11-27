module Boilerplate

// Operational co-location/synchronized-evolution heuristic. It identifies
// candidates; it cannot prove why the code was duplicated.
import List;
import Set;
import Genealogy;

bool isBoilerplate(Lineage lineage) {
    versions = perCommit(lineage);
    if (size(versions) < 2)
        return false;
    ts = transitions(versions);
    if (ts == [])
        return false;
    allMatchable = size([t | t <- ts, !t.matchable]) == 0;
    directories = {directory(c.file)| v <- versions, c <- v.copies};
    lastVersion = versions[size(versions) - 1];
    latestHashes = {c.hash| c <- lastVersion.copies};
    consistent = size([t | t <- ts, t.changePattern == "Consistent"]);
    inconsistent = size([t | t <- ts, t.changePattern == "Inconsistent"]);
    
    return allMatchable && size(directories) == 1 && size(latestHashes) > 1 && consistent > 0 && inconsistent == 0;
}

int changedTogether(Lineage lineage) {
    ts = transitions(perCommit(lineage));
    return size([t | t <- ts, t.matchable, t.changePattern == "Consistent"]);
}