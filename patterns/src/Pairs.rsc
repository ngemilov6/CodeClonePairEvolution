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
import util::Math;
import Genealogy;
import lang::json::IO;

// A copy as NiCad and OmniCCG both know it: its file and OmniCCG's hash of its
// code. Not its lines: OmniCCG keeps a copy's old line numbers in versions
// where its code did not change.
alias Fragment = tuple[str file, str hash];

// Per commit: each copy's clones, with their similarity (both ways round).
alias Detected = map[str, map[Fragment, map[Fragment, int]]];

Fragment fragment(Copy c) = <c.file, c.hash>;

// Per commit, the copies of the clone class versions with that commit: of
// NiCad's pairs, only those of these copies are looked up (pairHistories looks
// at the pairs of a version's copies at the version's commit). A commit can
// have hundreds of thousands of pairs, so the others are not kept.
map[str, set[Fragment]] versionCopies(list[Lineage] lineages) {
    map[str, set[Fragment]] copies = ();
    for (l <- lineages, v <- l)
        copies[v.commit] = (copies[v.commit] ? {}) + {fragment(c) | c <- v.copies};
    return copies;
}

// The pairs/ folder that clone_evo.py writes: one <commit>.tsv per analysed
// commit. Of the wanted copies of a commit: their clones among the wanted
// copies, and so which have clones at all.
Detected readPairs(loc folder, map[str, set[Fragment]] wanted) {
    Detected detected = ();
    for (commit <- wanted, exists(folder + "<commit>.tsv")) {
        set[Fragment] want = wanted[commit];
        map[Fragment, map[Fragment, int]] clones = ();
        for (line <- readFileLines(folder + "<commit>.tsv"), line != "") {
            f = split("\t", line);
            Fragment a = <f[0], f[3]>;
            Fragment b = <f[4], f[7]>;
            bool wantA = a in want;
            bool wantB = b in want;
            if (wantA)
                clones[a] = (clones[a] ? ()) + (wantB ? (b : toInt(f[8])) : ());
            if (wantB)
                clones[b] = (clones[b] ? ()) + (wantA ? (a : toInt(f[8])) : ());
        }
        detected[commit] = clones;
    }
    return detected;
}

// Per commit: where NiCad found each copy (it can be several places, if a file
// has identical copies).
alias Positions = map[str, map[Fragment, set[tuple[int, int]]]];

// The places of the wanted copies, per commit.
Positions readPositions(loc folder, map[str, set[Fragment]] wanted) {
    Positions positions = ();
    for (commit <- wanted, exists(folder + "<commit>.tsv")) {
        set[Fragment] want = wanted[commit];
        map[Fragment, set[tuple[int, int]]] here = ();
        for (line <- readFileLines(folder + "<commit>.tsv"), line != "") {
            f = split("\t", line);
            for (k <- [0, 4], <f[k], f[k + 3]> in want) {
                Fragment fr = <f[k], f[k + 3]>;
                here[fr] = (here[fr] ? {}) + {<toInt(f[k + 1]), toInt(f[k + 2])>};
            }
        }
        positions[commit] = here;
    }
    return positions;
}

// The copies of the pairs' versions, per commit: those whose places the report shows.
map[str, set[Fragment]] pairCopies(list[PairHistory] histories) {
    map[str, set[Fragment]] copies = ();
    for (h <- histories, pv <- h.versions)
        copies[pv.version.commit] = (copies[pv.version.commit] ? {}) + {fragment(pv.a), fragment(pv.b)};
    return copies;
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
// tokensA, tokensB: the copies' tokens from code.tsv ([] if unknown).
data PairVersion = pairVersion(int index, Version version, Copy a, Copy b, bool clone, int similarity,
                               list[str] tokensA, list[str] tokensB);

// Two copies, by their keys, over the versions where both are followed and
// NiCad saw both (so a version can be left out in between). last: the index
// of the last version of the lineage the last version comes from; lineages:
// the lineages the history runs through (more than one if joinBreaks joined
// it); lastNr: the commit number of that lineage's last version. ending: why the history ends before its lineage's
// last version ("copy_left" or "unseen"), or "" if it doesn't.
data PairHistory = pairHistory(str keyA, str keyB, list[PairVersion] versions, int last, list[int] lineages,
                               int lastNr, str ending);

// The pairs of a lineage that NiCad reported as clones at least once. A version
// counts only if NiCad saw both copies at its commit: in a lineage's last
// version, OmniCCG can repeat copies from an earlier one whose code has since
// changed or moved.
list[PairHistory] pairHistories(int number, Lineage lineage, Detected detected, map[tuple[str, str], list[str]] tokens) {
    l = perCommit(lineage);
    keys = followCopies(l).keys;

    // Which copies NiCad ever reported as clones of each other: by key, the
    // smaller key first. A class of n copies has far more pairs than these.
    set[tuple[str, str]] ever = {};
    list[map[str, int]] placesByKey = [];
    for (i <- [0..size(l)]) {
        v = l[i];
        clones = detected[v.commit] ? ();
        map[Fragment, set[str]] keysOf = ();
        for (p <- keys[i])
            keysOf[fragment(v.copies[p])] = (keysOf[fragment(v.copies[p])] ? {}) + {keys[i][p]};
        for (f <- keysOf, g <- (clones[f] ? ()), g in keysOf, ka <- keysOf[f], kb <- keysOf[g], ka < kb)
            ever += {<ka, kb>};
        placesByKey += [(keys[i][p] : p | p <- keys[i], fragment(v.copies[p]) in clones)];
    }

    list[PairHistory] histories = [];
    for (k <- sort(ever)) {
        list[PairVersion] seen = [];
        for (i <- [0..size(l)], k[0] in placesByKey[i], k[1] in placesByKey[i]) {
            v = l[i];
            a = v.copies[placesByKey[i][k[0]]];
            b = v.copies[placesByKey[i][k[1]]];
            similar = detected[v.commit][fragment(a)];
            seen += [pairVersion(i, v, a, b, fragment(b) in similar, similar[fragment(b)] ? 0,
                                 tokens[fragment(a)] ? [], tokens[fragment(b)] ? [])];
        }
        int end = seen[size(seen) - 1].index;
        str ending = "";
        if (end < size(l) - 1)
            ending = k[0] in range(keys[end + 1]) && k[1] in range(keys[end + 1]) ? "unseen" : "copy_left";
        histories += [pairHistory(k[0], k[1], seen, size(l) - 1, [number], l[size(l) - 1].nr, ending)];
    }
    return histories;
}

str csvField(value v) {
    s = "<v>";
    return /[,"\n\r]/ := s ? "\"<replaceAll(s, "\"", "\"\"")>\"" : s;
}

// A copy changed if its tokens changed: a change of layout or comments is no
// change. Without tokens, the code hash decides.
bool differs(list[str] t0, list[str] t1, str h0, str h1) = (t0 == [] || t1 == []) ? h0 != h1 : t0 != t1;

bool changedA(PairHistory h, int step)
    = differs(h.versions[step].tokensA, h.versions[step + 1].tokensA, h.versions[step].a.hash, h.versions[step + 1].a.hash);
bool changedB(PairHistory h, int step)
    = differs(h.versions[step].tokensB, h.versions[step + 1].tokensB, h.versions[step].b.hash, h.versions[step + 1].b.hash);

// The two copies have the same code (tokens; without tokens, the code hash).
bool identical(PairVersion v) = (v.tokensA == [] || v.tokensB == []) ? v.a.hash == v.b.hash : v.tokensA == v.tokensB;

// Changes of layout or comments only: the code hash changed, the tokens didn't.
int cosmeticChanges(PairHistory h)
    = size([s | s <- steps(h), v0 := h.versions[s], v1 := h.versions[s + 1],
                <t0, t1, h0, h1> <- [<v0.tokensA, v1.tokensA, v0.a.hash, v1.a.hash>, <v0.tokensB, v1.tokensB, v0.b.hash, v1.b.hash>],
                h0 != h1, !differs(t0, t1, h0, h1)]);

// How the history ends: "alive" if still followed at the last analysed commit
// (number maxNr); "class_ended" if OmniCCG's lineage ended before that;
// otherwise "copy_left" or "unseen" (see PairHistory).
str ending(PairHistory h, int maxNr) = h.ending != "" ? h.ending : (h.lastNr >= maxNr ? "alive" : "class_ended");

str base(str file) = /^.*\/<name:[^\/]*>$/ := file ? name : file;

// The two copies' tokens, as a set (the order of A and B doesn't matter).
set[list[str]] bothCodes(PairVersion v) = {v.tokensA, v.tokensB};

PairVersion swapped(PairVersion v) = pairVersion(v.index, v.version, v.b, v.a, v.clone, v.similarity, v.tokensB, v.tokensA);

// OmniCCG ends a lineage where it can't match a class to it, for example when
// the files move. A history that reaches the end of such a lineage continues
// in a pair that starts at the next analysed commit (nrs: all analysed commit
// numbers) with the same tokens for both copies, in another lineage, if there
// is exactly one such pair; or exactly one with the same file names.
list[PairHistory] joinBreaks(list[PairHistory] histories, list[int] nrs) {
    // The next analysed commit after each one, and the histories by the commit
    // and code of their first version, so that each lookup is direct.
    sorted = sort(toSet(nrs));
    map[int, int] nextNr = (sorted[k] : sorted[k + 1] | k <- [0..size(sorted) - 1]);
    map[tuple[int, set[list[str]]], list[int]] starting = ();
    for (j <- [0..size(histories)]) {
        w = histories[j].versions[0];
        key = <w.version.nr, bothCodes(w)>;
        starting[key] = (starting[key] ? []) + [j];
    }

    map[int, int] next = ();  // history -> the history it continues in
    for (i <- [0..size(histories)]) {
        h = histories[i];
        v = lastVersion(h);
        list[int] later = [];
        if (h.lastNr in nextNr)
            later = [nextNr[h.lastNr]];
        else if (sorted != [] && h.lastNr < sorted[size(sorted) - 1])
            later = [n | n <- sorted, n > h.lastNr][..1];  // a last commit not among nrs
        if (h.ending != "" || later == [] || v.tokensA == [] || v.tokensB == [])
            continue;
        candidates = [j | j <- starting[<later[0], bothCodes(v)>] ? [], j != i, histories[j].lineages & h.lineages == []];
        if (size(candidates) > 1)
            candidates = [j | j <- candidates, w := histories[j].versions[0], {base(w.a.file), base(w.b.file)} == {base(v.a.file), base(v.b.file)}];
        if (size(candidates) == 1)
            next[i] = candidates[0];
    }
    // Only a continuation that no other history claims too.
    map[int, int] claims = ();
    for (i <- next)
        claims[next[i]] = (claims[next[i]] ? 0) + 1;
    map[int, int] links = (i : next[i] | i <- next, claims[next[i]] == 1);
    // Each chain is joined from its first history on, whatever the order of the list.
    set[int] continuations = range(links);
    list[PairHistory] result = [];
    for (i <- [0..size(histories)], i notin continuations) {
        h = histories[i];
        int at = i;
        while (at in links) {
            h = continuedBy(h, histories[links[at]]);
            at = links[at];
        }
        result += [h];
    }
    return result;
}

// h, continued by h2: h2's copies in h's order.
PairHistory continuedBy(PairHistory h, PairHistory h2) {
    first = h2.versions[0];
    aligned = <first.tokensA, first.tokensB> == <lastVersion(h).tokensA, lastVersion(h).tokensB> ? h2.versions : [swapped(x) | x <- h2.versions];
    return pairHistory(h.keyA, h.keyB, h.versions + aligned, h2.last, h.lineages + h2.lineages, h2.lastNr, h2.ending);
}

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

// The pair as a two-copy lineage, for the report. changed: the copy's code
// changed since the version before (by tokens: not a change of layout).
value pairJson(PairHistory h, Positions positions)
    = [("nr": pv.version.nr, "commit": pv.version.commit, "reportedEvolution": pv.version.evolution,
        "reportedChange": pv.version.change,
        "copies": [copyJson(placed(pv.a, pv.version.commit, positions), i > 0 && changedA(h, i - 1)),
                   copyJson(placed(pv.b, pv.version.commit, positions), i > 0 && changedB(h, i - 1))])
      | i <- [0..size(h.versions)], pv := h.versions[i]];

map[str, value] copyJson(Copy c, bool changed)
    = ("file": c.file, "start": c.startLine, "end": c.endLine, "hash": c.hash, "changed": changed);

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
            entries += ["<asJSON(key)>:<codeField(line)>"];
            wanted -= {key};
        }
    }
    return "{" + intercalate(",", entries) + "}";
}

// A line of code.tsv is file, hash, tokens and code; JSON has no raw tabs.
str codeField(str line) = line[findLast(line, "\t") + 1..];

value similarityJson(PairHistory h) = [pv.clone ? pv.similarity : 0 | pv <- h.versions];
