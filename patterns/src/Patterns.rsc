module Patterns

// Detects the clone patterns per clone pair in OmniCCG's ccg_data.xml, using
// the NiCad pairs (pairs/), the copies' tokens (code.tsv) and the analysed
// commits (commits.tsv) that clone_evo.py saves, prints them, and writes
// patterns.html, pairs.csv, periods.csv and clone_commits.csv next to them.
//
//   java -jar rascal-shell-stable.jar Patterns <results-folder>   (run from patterns/)
import IO;
import Exception;
import List;
import Set;
import String;
import Genealogy;
import Pairs;
import Code;
import Commits;
import LatePropagation;
import Boilerplate;
import Divergence;
import Outcome;
import Periods;

// The largest code the report embeds for the pattern histories, in characters.
public int MAX_CODE = 25000000;

// One pair with periods, for the report's pattern histories: its periods as
// [pattern, first commit number, last commit number, changes, open, first
// version index, last version index].
map[str, value] historyJson(int pair, PairHistory h, list[Period] ps, str ending, Positions positions)
    = ("pair": pair, "lineage": h.lineages[0], "files": [lastVersion(h).a.file, lastVersion(h).b.file],
       "first": h.versions[0].version.nr, "last": lastVersion(h).version.nr, "ending": ending,
       "periods": [[p.pattern, h.versions[p.from].version.nr, h.versions[p.to].version.nr, p.changes, p.open, p.from, p.to] | p <- ps],
       "versions": pairJson(h, positions), "similarity": similarityJson(h));

// The commit numbers of the independent changes in the pair's divergence periods.
list[int] divergenceCommits(PairHistory h, list[Period] ps)
    = [h.versions[s + 1].version.nr | s <- periodSteps(ps, "divergence", independentSteps(h))];

// Java running out of its heap inside a library function reaches main as Rascal's
// Java("OutOfMemoryError", ...), which run.py doesn't take for running out of
// memory, so it wouldn't try again on fewer commits: say it as Java itself does.
int main(list[str] args) = whenOutOfMemory(int () { return detectPatterns(args); }, void (str line) { println(line); });

// The result of work(), or 3 if Java ran out of its heap inside it, after saying
// so in Java's own words.
int whenOutOfMemory(int () work, void (str) say) {
    try {
        return work();
    }
    catch Java("OutOfMemoryError", str message): {
        say("java.lang.OutOfMemoryError: <message>");
        return 3;
    }
    catch Java("OutOfMemoryError", str message, _): {
        say("java.lang.OutOfMemoryError: <message>");
        return 3;
    }
}

int detectPatterns(list[str] args) {
    if (size(args) != 1) {
        println("usage: Patterns RESULTS_FOLDER  (the folder with ccg_data.xml)");
        return 2;
    }
    loc results = |file:///| + args[0];
    if (!exists(results + "pairs") || !exists(results + "commits.tsv")) {
        println("<results.path> is from an older version of this tool: it has no pairs/ or commits.tsv.");
        println("Run OmniCCG again (run.sh without --patterns-only).");
        return 1;
    }
    // lineages.xml: ccg_data.xml with only the last version per commit, all this
    // uses (perCommit); results from before have only ccg_data.xml.
    lineages = readLineages(exists(results + "lineages.xml") ? results + "lineages.xml" : results + "ccg_data.xml");
    analysed = readCommits(results);
    large = largeCommits(analysed);
    nrs = sort([c.nr | c <- analysed]);
    maxNr = nrs == [] ? 0 : nrs[size(nrs) - 1];
    detected = readPairs(results + "pairs", versionCopies(lineages));
    tokens = readTokens(results, {<c.file, c.hash> | l <- lineages, v <- l, c <- v.copies});
    perLineage = [h | i <- [0..size(lineages)], h <- pairHistories(i, lineages[i], detected, tokens)];
    pairs = joinBreaks(perLineage, nrs);
    periodsOf = [periods(h, large, ending(h, maxNr) == "alive", MIN_SEPARATE_CHANGES) | h <- pairs];
    writePairs(results, pairs, large, maxNr, periodsOf);
    writePeriods(results, pairs, periodsOf, (c.nr : c.date | c <- analysed));
    writeCloneCommits(results, analysed, pairs);
    changes = [c | i <- [0..size(pairs)], c <- patternChanges(pairs[i].lineages[0], pairs[i], periodsOf[i], ending(pairs[i], maxNr))];

    bool has(int i, str pattern) = any(p <- periodsOf[i], p.pattern == pattern);
    late = [<h, f> | h <- pairs, f <- latePropagation(h)];
    boiler = [<pairs[i], periodsOf[i]> | i <- [0..size(pairs)], has(i, "boilerplate")];
    diverged = [<pairs[i], periodsOf[i]> | i <- [0..size(pairs)], has(i, "divergence")];
    divergedOnce = [h | h <- pairs, isDivergence(h, 1)];
    stopped = [h | h <- pairs, stoppedBeingClones(h)];
    separate = (0 | it + size(separateSteps(h)) | h <- pairs);

    println("Clone pairs: <size(pairs)> in <size(lineages)> clone lineages (<size(perLineage) - size(pairs)> continued in another lineage)");
    println("Changes of layout or comments only, not counted: <(0 | it + cosmeticChanges(h) | h <- pairs)>");
    println("Large commits (the <LARGE_SHARE_PERCENT>% that change the most files, at least <LARGE_MIN_FILES>): <size(large)> of <size(analysed)>");
    println("Separate changes (one copy of a pair changed alone): <separate>");
    println("\nLate propagation (the other copy got the same edit later): <size(late)>");
    for (<h, f> <- late) {
        println("  <files(h)>");
        println("    diverged at #<h.versions[f.diverged].version.nr> (<h.versions[f.diverged].version.commit>), " +
                "propagated at #<h.versions[f.propagated].version.nr> (<h.versions[f.propagated].version.commit>)" +
                "<f.converged ? ", now identical" : ""><f.stayedClone ? "" : ", not a clone pair throughout">");
    }
    println("\nBoiler-plating candidates: <size(boiler)>");
    for (<h, ps> <- boiler)
        println("  <files(h)>: the same edit made to both <size(periodSteps(ps, "boilerplate", evidenceSteps(h, large)))> time(s)");
    println("\nDivergence (at least <MIN_SEPARATE_CHANGES> independent changes): <size(diverged)>  (at least 1: <size(divergedOnce)>)");
    for (<h, ps> <- diverged)
        println("  <files(h)>: independent changes at <divergenceCommits(h, ps)>");
    println("\nStopped being clones (copies still in the lineage): <size(stopped)>");
    println("\nHow patterns change (pairs; distinct commits in a lineage):");
    for (<from, to> <- sort({<c.from, c.to> | c <- changes})) {
        these = [c | c <- changes, c.from == from, c.to == to];
        println("  <from> -\> <to>: <size(these)> (<size({<c.lineage, c.commit> | c <- these})>)");
    }

    shown = [h | <h, _> <- late] + [h | <h, _> <- boiler] + [h | <h, _> <- diverged];
    withPeriods = [i | i <- [0..size(pairs)], periodsOf[i] != []];
    historyPairs = [pairs[i] | i <- withPeriods];
    positions = readPositions(results + "pairs", pairCopies(shown + historyPairs));
    // The code of every pair with a period, unless the page would get too large.
    code = codeJson(results, shown + historyPairs);
    bool withCode = size(code) <= MAX_CODE;
    if (!withCode)
        code = codeJson(results, shown);
    histories = ("first": nrs == [] ? 0 : nrs[0], "last": maxNr, "withCode": withCode,
                 "years": [[nr, year] | <nr, year> <- yearStarts(analysed)],
                 "large": sort([c.nr | c <- analysed, c.commit in large]),
                 "pairs": [historyJson(i, pairs[i], periodsOf[i], ending(pairs[i], maxNr), positions) | i <- withPeriods],
                 "changes": [[from, to, n, m] | <from, to, n, m> <- changeCounts(changes)],
                 "sequences": [[s, n] | <s, n> <- sequenceCounts([sequence(ps) | ps <- periodsOf])]);
    page = writeReport(results, size(lineages), size(pairs), [
        ("id": "late-propagation", "name": "Late propagation", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h), "diverged": f.diverged,
              "propagated": f.propagated, "converged": f.converged, "stayedClone": f.stayedClone,
              "laggingFiles": [f.laggingFile]) | <h, f> <- late]),
        ("id": "boilerplate", "name": "Boiler-plating candidates", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h),
              "together": [h.versions[s + 1].version.nr | s <- periodSteps(ps, "boilerplate", evidenceSteps(h, large))]) | <h, ps> <- boiler]),
        ("id": "divergence", "name": "Divergence", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h), "separate": divergenceCommits(h, ps)) | <h, ps> <- diverged])
    ], histories, code);
    println("\nReport: <page.path>");
    return 0;
}
