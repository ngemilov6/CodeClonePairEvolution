module LatePropagation

// Late propagation, per clone pair (Barbour et al., 2011, 2013): one copy
// changes without the other, and later the other copy catches up.
import List;
import Genealogy;
import Pairs;

// Indices into the pair's versions: the version after the separate change, and
// the one after the catch-up. converged: the copies are then identical.
// stayedClone: NiCad reported them as a pair in every version in between.
data Finding = finding(int diverged, int propagated, bool converged, bool stayedClone, str laggingFile);

// At a separate change, one copy leads and the other lags. The first time the
// lagging copy changes after that, it catches up if the leading copy still has
// the code it got and the two are a clone pair again.
list[Finding] latePropagation(PairHistory h) {
    vs = h.versions;
    list[Finding] findings = [];
    for (s <- separateSteps(h)) {
        leadA = changedA(h, s);
        str leadingCode = leadA ? vs[s + 1].a.hash : vs[s + 1].b.hash;
        for (t <- [s + 1..size(vs) - 1]) {
            if (leadA ? changedB(h, t) : changedA(h, t)) {
                str leadingNow = leadA ? vs[t + 1].a.hash : vs[t + 1].b.hash;
                if (leadingNow == leadingCode && vs[t + 1].clone) {
                    findings += [finding(s + 1, t + 1, vs[t + 1].a.hash == vs[t + 1].b.hash,
                                         all(pv <- vs[s..t + 2], pv.clone),
                                         leadA ? vs[s + 1].b.file : vs[s + 1].a.file)];
                }
                break;
            }
        }
    }
    return findings;
}
