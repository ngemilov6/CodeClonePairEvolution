module Pairs

// Clone pairs. NiCad's clone classes join overlapping pairs, so two copies of
// one class need not be clones of each other. The patterns are therefore
// detected per pair: two copies of a lineage, in the versions where both can
// be followed, with whether NiCad reported them as a clone pair.
import IO;
import List;
import Map;
import Set;
import String;
import Genealogy;
import lang::json::IO;

// A copy as NiCad and OmniCCG both know it: its file and OmniCCG's hash of its
// code. Not its lines: OmniCCG keeps a copy's old line numbers in versions
// where its code did not change.
alias Fragment = tuple[str file, str hash];

// Per commit (7-character hash): NiCad's clone pairs, both ways round, with their similarity.
alias Detected = map[str, map[tuple[Fragment, Fragment], int]];

Fragment fragment(Copy c) = <c.file, c.hash>;

// The pairs/ folder that clone_evo.py writes: one <commit>.tsv per analysed commit.
Detected readPairs(loc folder) {
    Detected detected = ();
    for (name <- listEntries(folder), endsWith(name, ".tsv")) {
        map[tuple[Fragment, Fragment], int] pairs = ();
        for (line <- readFileLines(folder + name), line != "") {
            f = split("\t", line);
            Fragment a = <f[0], f[3]>;
            Fragment b = <f[4], f[7]>;
            pairs[<a, b>] = toInt(f[8]);
            pairs[<b, a>] = toInt(f[8]);
        }
        detected[replaceLast(name, ".tsv", "")] = pairs;
    }
    return detected;
}

// Per commit: where NiCad found each copy (it can be several places, if a file
// has identical copies).
alias Positions = map[str, map[Fragment, set[tuple[int, int]]]];

Positions readPositions(loc folder) {
    Positions positions = ();
    for (name <- listEntries(folder), endsWith(name, ".tsv")) {
        map[Fragment, set[tuple[int, int]]] here = ();
        for (line <- readFileLines(folder + name), line != "") {
            f = split("\t", line);
            for (k <- [0, 4]) {
                Fragment fr = <f[k], f[k + 3]>;
                here[fr] = (here[fr] ? {}) + {<toInt(f[k + 1]), toInt(f[k + 2])>};
            }
        }
        positions[replaceLast(name, ".tsv", "")] = here;
    }
    return positions;
}

// The copy with NiCad's lines at this commit, where they are known for certain:
// OmniCCG can keep old line numbers.
Copy placed(Copy c, str commit, Positions positions) {
    here = (positions[commit] ? ())[fragment(c)] ? {};
    if ({<s, e>} := here)
        return copy(c.file, s, e, c.hash);
    return c;
}

// One version of a pair. index: the version's position in perCommit(lineage).
data PairVersion = pairVersion(int index, Version version, Copy a, Copy b, bool clone, int similarity);

// Two copies, by their keys, over the consecutive versions where both are
// followed. last: the index of the lineage's last version.
data PairHistory = pairHistory(str keyA, str keyB, list[PairVersion] versions, int last);

// The pairs of a lineage that NiCad reported as clones at least once. A version
// counts only if NiCad saw both copies at its commit: in a lineage's last
// version, OmniCCG can repeat copies from an earlier one whose code has since
// changed or moved.
list[PairHistory] pairHistories(Lineage lineage, Detected detected) {
    l = perCommit(lineage);
    keys = followCopies(l).keys;
    map[tuple[str, str], list[PairVersion]] seen = ();
    list[tuple[str, str]] order = [];
    for (i <- [0..size(l)]) {
        v = l[i];
        pairsHere = detected[v.commit] ? ();
        seenHere = {p[0] | p <- pairsHere};
        positions = sort(toList(domain(keys[i])), bool (int x, int y) { return keys[i][x] < keys[i][y]; });
        for (x <- [0..size(positions)], y <- [x + 1..size(positions)]) {
            a = v.copies[positions[x]];
            b = v.copies[positions[y]];
            k = <keys[i][positions[x]], keys[i][positions[y]]>;
            p = <fragment(a), fragment(b)>;
            if (p[0] notin seenHere || p[1] notin seenHere)
                continue;
            pv = pairVersion(i, v, a, b, p in pairsHere, pairsHere[p] ? 0);
            if (k notin seen) {
                seen[k] = [];
                order += [k];
            }
            seen[k] += [pv];
        }
    }
    return [pairHistory(k[0], k[1], seen[k], size(l) - 1) | k <- order, any(pv <- seen[k], pv.clone)];
}

bool changedA(PairHistory h, int step) = h.versions[step].a.hash != h.versions[step + 1].a.hash;
bool changedB(PairHistory h, int step) = h.versions[step].b.hash != h.versions[step + 1].b.hash;

list[int] steps(PairHistory h) = [0..size(h.versions) - 1];

// Inconsistent changes: one copy of a clone pair changed and the other did not.
list[int] separateSteps(PairHistory h)
    = [s | s <- steps(h), h.versions[s].clone, changedA(h, s) != changedB(h, s)];

// Both copies changed.
list[int] togetherSteps(PairHistory h) = [s | s <- steps(h), changedA(h, s), changedB(h, s)];

PairVersion lastVersion(PairHistory h) = h.versions[size(h.versions) - 1];

// Both copies are still followed in the lineage's last version.
bool reachesEnd(PairHistory h) = lastVersion(h).index == h.last;

// The copies are still in the lineage but no longer a clone pair: divergence
// in the sense of Kim et al. (2005) and Barbour et al. (2013).
bool stoppedBeingClones(PairHistory h) = reachesEnd(h) && !lastVersion(h).clone;

str files(PairHistory h) = "<lastVersion(h).a.file>:<lastVersion(h).a.startLine>, <lastVersion(h).b.file>:<lastVersion(h).b.startLine>";

// The pair as a two-copy lineage, for the report.
value pairJson(PairHistory h, Positions positions)
    = lineageJson([version(pv.version.nr, pv.version.commit, pv.version.evolution, pv.version.change,
                           [placed(pv.a, pv.version.commit, positions), placed(pv.b, pv.version.commit, positions)])
                   | pv <- h.versions]);

// The code of the pairs' copies, from code.tsv, as the text of a JSON object:
// "file<tab>hash" to the code. The code is copied as clone_evo.py wrote it.
str codeJson(loc results, list[PairHistory] pairs) {
    if (!exists(results + "code.tsv"))
        return "{}";
    wanted = {"<c.file>\t<c.hash>" | h <- pairs, pv <- h.versions, c <- [pv.a, pv.b]};
    entries = [];
    for (line <- readFileLines(results + "code.tsv")) {
        tab1 = findFirst(line, "\t");
        tab2 = findFirst(line[tab1 + 1..], "\t") + tab1 + 1;
        key = line[..tab2];
        if (tab1 > 0 && key in wanted) {
            entries += ["<asJSON(key)>:<line[tab2 + 1..]>"];
            wanted -= {key};
        }
    }
    return "{" + intercalate(",", entries) + "}";
}

value similarityJson(PairHistory h) = [pv.clone ? pv.similarity : 0 | pv <- h.versions];
