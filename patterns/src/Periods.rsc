module Periods

// When which pattern holds in a pair's history. A period is a span of the
// pair's versions; they are found in this order, and a step belongs to the
// first period that claims it:
//   - late propagation: from a separate change to its propagation; periods
//     that overlap are merged;
//   - divergence: from the first to the last of a run of independent changes
//     (joint changes in between are allowed; a late propagation or a version
//     where the two aren't clones ends the run), with at least `minimum` of
//     them, clones throughout, not identical at its end;
//   - boiler-plating: from the first to the last joint same edit outside large
//     commits, in a run without a change to one copy alone, in the same
//     directory and clones throughout, not identical at its end.
// Like every period, it starts at the version after its first change. The
// copies must also be clones (in the same directory) at the version before
// that change: a same edit is only evidence if they were clones when made.
// A pair has a pattern if it has a period of it.
import IO;
import List;
import Set;
import String;
import util::Math;
import Genealogy;
import Pairs;
import LatePropagation;
import Divergence;
import Boilerplate;

// from, to: indices into the pair's versions. changes: how many changes make
// it (propagated changes, independent changes, or joint same edits). open: it
// is the pair's last period, the pair is still followed at the last analysed
// commit, and it isn't a late propagation (which has ended by definition).
data Period = period(str pattern, int from, int to, int changes, bool open);

// A pattern giving way to the next, or the last one to how the history ends.
alias PatternChange = tuple[str from, str to, int lineage, str commit];

bool overlaps(Period p, int from, int to) = p.from <= to && from <= p.to;

bool inside(list[Period] ps, int version) = any(p <- ps, overlaps(p, version, version));

// The pair is a clone pair in every version from `from` to `to`.
bool clonesThrough(PairHistory h, int from, int to) = all(i <- [from..to + 1], h.versions[i].clone);

// ... and its copies are in the same directory.
bool keptTogetherThrough(PairHistory h, int from, int to)
    = all(i <- [from..to + 1], h.versions[i].clone, directory(h.versions[i].a.file) == directory(h.versions[i].b.file));

list[Period] latePeriods(PairHistory h) {
    list[Period] merged = [];
    for (f <- sort(latePropagation(h), bool (Finding x, Finding y) { return x.diverged < y.diverged; })) {
        int n = size(merged) - 1;
        if (n >= 0 && f.diverged <= merged[n].to)
            merged[n] = period("late_propagation", merged[n].from, max(merged[n].to, f.propagated), merged[n].changes + 1, false);
        else
            merged += [period("late_propagation", f.diverged, f.propagated, 1, false)];
    }
    return merged;
}

// The steps cut into runs: a step joins the run before it if continues(previous, step).
list[list[int]] runs(list[int] steps, bool (int, int) continues) {
    list[list[int]] result = [];
    for (s <- steps) {
        int n = size(result) - 1;
        if (n >= 0 && continues(result[n][size(result[n]) - 1], s))
            result[n] += [s];
        else
            result += [[s]];
    }
    return result;
}

list[Period] divergencePeriods(PairHistory h, list[Period] taken, int minimum) {
    candidates = [s | s <- independentSteps(h), !inside(taken, s + 1)];
    found = runs(candidates, bool (int x, int y) { return !any(p <- taken, overlaps(p, x + 1, y + 1)) && clonesThrough(h, x + 1, y + 1); });
    return [period("divergence", r[0] + 1, r[size(r) - 1] + 1, size(r), false)
           | r <- found, size(r) >= minimum, clonesThrough(h, r[0] + 1, r[size(r) - 1] + 1), !identical(h.versions[r[size(r) - 1] + 1])];
}

list[Period] boilerplatePeriods(PairHistory h, list[Period] taken, set[str] large) {
    candidates = [s | s <- evidenceSteps(h, large), !inside(taken, s + 1)];
    found = runs(candidates, bool (int x, int y) {
        return !any(s <- [x + 1..y], changedA(h, s) != changedB(h, s)) && keptTogetherThrough(h, x, y + 1)
            && !any(p <- taken, overlaps(p, x + 1, y + 1)); });
    return [period("boilerplate", r[0] + 1, r[size(r) - 1] + 1, size(r), false)
           | r <- found, keptTogetherThrough(h, r[0], r[size(r) - 1] + 1), !identical(h.versions[r[size(r) - 1] + 1])];
}

// minimum: the independent changes a divergence needs (MIN_SEPARATE_CHANGES).
// alive: the pair is still followed at the last analysed commit.
list[Period] periods(PairHistory h, set[str] large, bool alive, int minimum) {
    late = latePeriods(h);
    diverging = divergencePeriods(h, late, minimum);
    found = sort(late + diverging + boilerplatePeriods(h, late + diverging, large),
                 bool (Period x, Period y) { return x.from < y.from; });
    int n = size(found) - 1;
    if (alive && n >= 0 && found[n].pattern != "late_propagation")
        found[n] = period(found[n].pattern, found[n].from, found[n].to, found[n].changes, true);
    return found;
}

str sequence(list[Period] ps) = intercalate("\>", [p.pattern | p <- ps]);

list[PatternChange] patternChanges(int lineage, PairHistory h, list[Period] ps, str ending)
    = (size(ps) > 1 ? [<ps[i].pattern, ps[i + 1].pattern, lineage, h.versions[ps[i + 1].from].version.commit> | i <- [0..size(ps) - 1]] : [])
    + (ps == [] ? [] : [<ps[size(ps) - 1].pattern, ending, lineage, lastVersion(h).version.commit>]);

bool isDivergence(PairHistory h, int minimum) = any(p <- periods(h, {}, false, minimum), p.pattern == "divergence");

bool isBoilerplate(PairHistory h, set[str] large) = any(p <- periods(h, large, false, MIN_SEPARATE_CHANGES), p.pattern == "boilerplate");

// periods.csv: one row per period. dates: the date of each analysed commit, by number.
public list[str] PERIOD_COLUMNS = ["pair", "lineage", "position", "pattern", "from_nr", "from_commit", "from_date",
                                   "to_nr", "to_commit", "to_date", "changes", "open"];

list[list[value]] periodRows(int pair, PairHistory h, list[Period] ps, map[int, str] dates)
    = [[pair, h.lineages[0], i + 1, p.pattern, v0.nr, v0.commit, dates[v0.nr] ? "", v1.nr, v1.commit, dates[v1.nr] ? "",
        p.changes, p.open ? 1 : 0]
      | i <- [0..size(ps)], p := ps[i], v0 := h.versions[p.from].version, v1 := h.versions[p.to].version];

void writePeriods(loc results, list[PairHistory] pairs, list[list[Period]] periodsOf, map[int, str] dates) {
    lines = [intercalate(",", PERIOD_COLUMNS)]
          + [intercalate(",", [csvField(v) | v <- r]) | i <- [0..size(pairs)], r <- periodRows(i, pairs[i], periodsOf[i], dates)];
    writeFile(results + "periods.csv", intercalate("\n", lines) + "\n");
}

// Per kind of pattern change: how many pairs, and in how many distinct commits
// of a lineage (one commit can move many pairs of a class at once).
lrel[str from, str to, int pairs, int commits] changeCounts(list[PatternChange] changes)
    = [<from, to, size(these), size({<c.lineage, c.commit> | c <- these})>
      | <from, to> <- sort({<c.from, c.to> | c <- changes}), these := [c | c <- changes, c.from == from, c.to == to]];

// The sequences of more than nothing, most common first.
lrel[str sequence, int pairs] sequenceCounts(list[str] sequences)
    = sort([<s, size([x | x <- sequences, x == s])> | s <- {x | x <- sequences, x != ""}],
           bool (tuple[str, int] x, tuple[str, int] y) { return x[1] > y[1] || (x[1] == y[1] && x[0] < y[0]); });

// The steps of a pattern's periods, of the given steps.
list[int] periodSteps(list[Period] ps, str pattern, list[int] steps)
    = [s | s <- steps, any(p <- ps, p.pattern == pattern, p.from <= s + 1, s + 1 <= p.to)];
