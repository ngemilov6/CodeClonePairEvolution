module LatePropagation

// Late propagation, per clone pair (Barbour et al., 2011, 2013): one copy
// changes without the other, and later the other copy gets the same edit.
// "The same edit" is judged by content (Code.rsc), not by timing: the other
// copy's next change can be unrelated.
import List;
import Genealogy;
import Pairs;
import Code;

// Indices into the pair's versions: the version after the separate change, and
// the one after the propagation. converged: the copies are then identical.
// stayedClone: NiCad reported them as a pair in every version in between.
data Finding = finding(int diverged, int propagated, bool converged, bool stayedClone, str laggingFile);

// The step at which the other copy gets the edit of separate step s, alone or
// together with a change of the first copy, while the first copy still has
// that edit (not undone since); -1 if it never does.
int propagationOf(PairHistory h, int s) {
    vs = h.versions;
    bool byA = changedA(h, s);
    x0 = byA ? vs[s].tokensA : vs[s].tokensB;
    x1 = byA ? vs[s + 1].tokensA : vs[s + 1].tokensB;
    if (x0 == [] || x1 == [])
        return -1;
    for (t <- [s + 1..size(vs) - 1], byA ? changedB(h, t) : changedA(h, t)) {
        y0 = byA ? vs[t].tokensB : vs[t].tokensA;
        y1 = byA ? vs[t + 1].tokensB : vs[t + 1].tokensA;
        x = byA ? vs[t + 1].tokensA : vs[t + 1].tokensB;
        if (y0 != [] && y1 != [] && carriesEdit(x0, x1, y0, y1) && x != [] && carriesEdit(x0, x1, x0, x))
            return t;
    }
    return -1;
}

// Each separate change that is propagated later, with the step that propagates
// it. A propagation is not itself a new change to be propagated.
@memo
lrel[int change, int propagation] propagations(PairHistory h) {
    lrel[int, int] found = [];
    set[int] propagating = {};
    for (s <- separateSteps(h), s notin propagating) {
        t = propagationOf(h, s);
        if (t >= 0) {
            found += [<s, t>];
            propagating += {t};
        }
    }
    return found;
}

bool isPropagation(PairHistory h, int t) = t in {p | <_, p> <- propagations(h)};

list[Finding] latePropagation(PairHistory h) {
    vs = h.versions;
    return [finding(s + 1, t + 1, identical(vs[t + 1]), all(pv <- vs[s..t + 2], pv.clone),
                    changedA(h, s) ? vs[s + 1].b.file : vs[s + 1].a.file)
           | <s, t> <- propagations(h)];
}
