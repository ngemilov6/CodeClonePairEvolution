module Outcome

// One outcome per clone pair, so that the outcomes of all pairs add up to 100%,
// and pairs.csv: one row per pair.
import IO;
import List;
import Set;
import String;
import Genealogy;
import Pairs;
import LatePropagation;
import Boilerplate;
import Divergence;
import Periods;
import Code;
import Commits;

// The first that applies: the patterns first (late propagation, divergence,
// boiler-plating), then how the history ends, then what is left. A pair seen in only one
// version could not show any evolution.
str outcome(PairHistory h, set[str] large) = outcomeOf(h, periods(h, large, false, MIN_SEPARATE_CHANGES));

bool has(list[Period] ps, str pattern) = any(p <- ps, p.pattern == pattern);

// ps: the pair's periods (Periods.rsc).
str outcomeOf(PairHistory h, list[Period] ps) {
    if (size(h.versions) < 2)
        return "not_followed";
    if (has(ps, "late_propagation"))
        return "late_propagation";
    if (has(ps, "divergence"))
        return "divergence";
    // Kept in step by hand for a while: not hidden by a stray separate change
    // elsewhere, or by the copies drifting apart later.
    if (has(ps, "boilerplate"))
        return "boilerplate";
    // An ending, not a pattern; before inconsistent_only, because a separate
    // change is usually what ends the clone pair.
    if (stoppedBeingClones(h))
        return "stopped_being_clones";
    if (separateSteps(h) != [])
        return "inconsistent_only";
    // One copy changed, but only while the two were not a clone pair.
    if (any(s <- steps(h), changedA(h, s) != changedB(h, s)))
        return "other";
    return togetherSteps(h) == [] ? "unchanged" : "consistent_only";
}


public list[str] COLUMNS = ["pair", "lineage", "lineages", "key_a", "key_b", "file_a", "file_b", "first_nr", "first_commit",
                     "last_nr", "last_commit", "versions", "ending", "sequence",
                     "separate_changes", "separate_unseen", "propagated", "propagations", "independent_changes",
                     "together_changes", "together_same_edit", "together_in_large_commits", "cosmetic_changes", "late_propagations",
                     "similarity_first", "similarity_last", "same_file", "same_directory", "identical_last", "reaches_end",
                     "late_propagation", "divergence", "divergence_once", "stopped_being_clones", "boilerplate", "outcome",
                     "type_first", "type_last"];

int bit(bool b) = b ? 1 : 0;

// The clone type of the two copies (Roy and Cordy): 1 if they have the same
// tokens, 2 if they do once names, literals and primitive types are replaced
// (Code.rsc's normalized), else 3. 0 if their tokens are unknown and their code differs.
int cloneType(PairVersion v) {
    if (v.tokensA == [] || v.tokensB == [])
        return v.a.hash == v.b.hash ? 1 : 0;
    if (v.tokensA == v.tokensB)
        return 1;
    return normalized(v.tokensA) == normalized(v.tokensB) ? 2 : 3;
}

// The clone type when NiCad first reports the pair (type_first) and when it last
// does (type_last); 0 if it never does in the versions followed.
int typeFirst(PairHistory h) = typeAt([v | v <- h.versions, v.clone]);
int typeLast(PairHistory h) = typeAt(reverse([v | v <- h.versions, v.clone]));
int typeAt(list[PairVersion] reported) = reported == [] ? 0 : cloneType(reported[0]);

// One row of pairs.csv. pair: the row's number; large: the large commits;
// maxNr: the number of the last analysed commit.
//   separate_changes: one copy changed while the two were clones; of those,
//     propagated (the other copy got the same edit later), propagations (that
//     later edit) and independent_changes (neither);
//   separate_unseen: one copy changed while the two were not a clone pair;
//   together_same_edit, together_in_large_commits: of the together_changes;
//   cosmetic_changes: changes of layout or comments only, which don't count;
//   sequence: the patterns of the pair's periods in order (Periods.rsc); the
//     pattern columns say whether the pair has a period of that pattern.
list[value] row(int pair, PairHistory h, set[str] large, int maxNr)
    = row(pair, h, large, maxNr, periods(h, large, ending(h, maxNr) == "alive", MIN_SEPARATE_CHANGES));

list[value] row(int pair, PairHistory h, set[str] large, int maxNr, list[Period] ps) {
    begin = h.versions[0];
    end = lastVersion(h);
    late = propagations(h);
    separate = size(separateSteps(h));
    together = togetherSteps(h);
    return [pair, h.lineages[0], intercalate(" ", h.lineages), h.keyA, h.keyB, end.a.file, end.b.file,
            begin.version.nr, begin.version.commit, end.version.nr, end.version.commit, size(h.versions), ending(h, maxNr), sequence(ps),
            separate, size([s | s <- steps(h), changedA(h, s) != changedB(h, s)]) - separate,
            size(late), size({t | <_, t> <- late}), size(independentSteps(h)),
            size(together), size([s | s <- together, sameEdit(h.versions[s].tokensA, h.versions[s + 1].tokensA, h.versions[s].tokensB, h.versions[s + 1].tokensB)]),
            size([s | s <- together, h.versions[s + 1].version.commit in large]), cosmeticChanges(h), size(latePropagation(h)),
            begin.clone ? begin.similarity : 0, end.clone ? end.similarity : 0,
            bit(end.a.file == end.b.file), bit(directory(end.a.file) == directory(end.b.file)), bit(identical(end)),
            bit(reachesEnd(h)), bit(has(ps, "late_propagation")), bit(has(ps, "divergence")), bit(isDivergence(h, 1)),
            bit(stoppedBeingClones(h)), bit(has(ps, "boilerplate")), outcomeOf(h, ps), typeFirst(h), typeLast(h)];
}

// periodsOf: each pair's periods, in the order of pairs.
void writePairs(loc results, list[PairHistory] pairs, set[str] large, int maxNr, list[list[Period]] periodsOf) {
    lines = [intercalate(",", COLUMNS)] + [intercalate(",", [csvField(v) | v <- row(i, pairs[i], large, maxNr, periodsOf[i])]) | i <- [0..size(pairs)]];
    writeFile(results + "pairs.csv", intercalate("\n", lines) + "\n");
}

// clone_commits.csv: per analysed commit, how many followed pairs changed in it
// (a step to a version of that commit changes either copy), how many of them
// together (both copies) and how many separately (one copy, while the two were
// a clone pair: separateSteps). Commits where no pair changed have zeros.
public list[str] CLONE_COMMIT_COLUMNS = ["nr", "commit", "pairs_changed", "pairs_changed_together", "pairs_changed_separately"];

list[list[value]] cloneCommitRows(list[CommitInfo] analysed, list[PairHistory] pairs) {
    map[int, int] changed = (), together = (), separately = ();
    for (h <- pairs) {
        separate = toSet(separateSteps(h));
        for (s <- steps(h)) {
            // Not in the for's condition: there || would succeed twice when both changed.
            bool a = changedA(h, s), b = changedB(h, s);
            if (!a && !b)
                continue;
            nr = h.versions[s + 1].version.nr;
            changed[nr] = (changed[nr] ? 0) + 1;
            if (a && b)
                together[nr] = (together[nr] ? 0) + 1;
            if (s in separate)
                separately[nr] = (separately[nr] ? 0) + 1;
        }
    }
    return [[c.nr, c.commit, changed[c.nr] ? 0, together[c.nr] ? 0, separately[c.nr] ? 0] | c <- analysed];
}

void writeCloneCommits(loc results, list[CommitInfo] analysed, list[PairHistory] pairs) {
    lines = [intercalate(",", CLONE_COMMIT_COLUMNS)] + [intercalate(",", [csvField(v) | v <- r]) | r <- cloneCommitRows(analysed, pairs)];
    writeFile(results + "clone_commits.csv", intercalate("\n", lines) + "\n");
}
