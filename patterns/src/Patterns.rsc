module Patterns

// Detects the clone patterns per clone pair in OmniCCG's ccg_data.xml, using
// the NiCad pairs that clone_evo.py saves in pairs/, prints them, and writes
// patterns.html next to them.
//
//   java -jar rascal-shell-stable.jar Patterns <results-folder>   (run from patterns/)
import IO;
import List;
import Genealogy;
import Pairs;
import LatePropagation;
import Boilerplate;
import Divergence;

int main(list[str] args) {
    if (size(args) != 1) {
        println("usage: Patterns RESULTS_FOLDER  (the folder with ccg_data.xml)");
        return 2;
    }
    loc results = |file:///| + args[0];
    if (!exists(results + "pairs")) {
        println("No pairs/ folder in <results.path>: these results are from before clone pairs were saved.");
        println("Run OmniCCG again (run.sh without --patterns-only).");
        return 1;
    }
    lineages = readLineages(results + "ccg_data.xml");
    detected = readPairs(results + "pairs");
    positions = readPositions(results + "pairs");
    pairs = [h | l <- lineages, h <- pairHistories(l, detected)];
    
    late = [<h, f> | h <- pairs, f <- latePropagation(h)];
    boiler = [h | h <- pairs, isBoilerplate(h)];
    diverged = [h | h <- pairs, isDivergence(h, MIN_SEPARATE_CHANGES)];
    divergedOnce = [h | h <- pairs, isDivergence(h, 1)];
    stopped = [h | h <- pairs, stoppedBeingClones(h)];
    separate = (0 | it + size(separateSteps(h)) | h <- pairs);
    
    println("Clone pairs: <size(pairs)> in <size(lineages)> clone lineages");
    println("Inconsistent changes (one copy of a pair changed alone): <separate>");
    println("\nLate propagation: <size(late)>");
    for (<h, f> <- late) {
        println("  <files(h)>");
        println("    diverged at #<h.versions[f.diverged].version.nr> (<h.versions[f.diverged].version.commit>), " +
                "caught up at #<h.versions[f.propagated].version.nr> (<h.versions[f.propagated].version.commit>)" +
                "<f.converged ? ", now identical" : ""><f.stayedClone ? "" : ", not a clone pair in between">");
    }
    println("\nBoiler-plating candidates: <size(boiler)>");
    for (h <- boiler)
        println("  <files(h)>: changed together <changedTogether(h)> time(s)");
    println("\nDivergence (at least <MIN_SEPARATE_CHANGES> separate changes): <size(diverged)>  (at least 1: <size(divergedOnce)>)");
    for (h <- diverged)
        println("  <files(h)>: separate changes at <separateChanges(h)>");
    println("\nStopped being clones (copies still in the lineage): <size(stopped)>");
    
    shown = [h | <h, _> <- late] + boiler + diverged;
    page = writeReport(results, size(lineages), size(pairs), [
        ("id": "late-propagation", "name": "Late propagation", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h), "diverged": f.diverged,
              "propagated": f.propagated, "converged": f.converged, "stayedClone": f.stayedClone,
              "laggingFiles": [f.laggingFile]) | <h, f> <- late]),
        ("id": "boilerplate", "name": "Boiler-plating candidates", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h)) | h <- boiler]),
        ("id": "divergence", "name": "Divergence", "findings":
            [("versions": pairJson(h, positions), "similarity": similarityJson(h), "separate": separateChanges(h)) | h <- diverged])
    ], codeJson(results, shown));
    println("\nReport: <page.path>");
    return 0;
}
