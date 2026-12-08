module Fixtures

// Helpers for the tests: small lineages whose "hashes" are code.
import IO;
import String;
import List;
import Genealogy;
import Pairs;
import Outcome;

Version v(int nr, list[tuple[str,int,str]] cs) = version(nr, "c<nr>", "Same", "Same", [copy(f, s, s + 5, h) | <f, s, h> <- cs]);
Version ab(int nr, str a, str b) = v(nr, [<"d/A",1,a>, <"d/B",1,b>]);

// Clones of each other, with similarity 80, both ways round.
map[Fragment, map[Fragment, int]] clones(set[tuple[Fragment, Fragment]] pairs)
    = (f : (b : 80 | <a, b> <- both, a == f) | both := pairs + {<b, a> | <a, b> <- pairs}, <f, _> <- both);

// Every pair of copies is a clone pair in every version.
Detected allClones(Lineage l)
    = (x.commit : clones({<fragment(c), fragment(d)> | c <- x.copies, d <- x.copies, c != d}) | x <- l);

// Only these pairs of files are clone pairs, in every version.
Detected only(Lineage l, set[tuple[str, str]] files)
    = (x.commit : clones({<fragment(c), fragment(d)> | c <- x.copies, d <- x.copies, <c.file, d.file> in files}) | x <- l);

// At this commit A and B are each paired with another copy, not with each other.
map[Fragment, map[Fragment, int]] apart(str a, str b)
    = clones({<<"d/A", a>, <"d/Z", "z">>, <<"d/B", b>, <"d/Z", "z">>});

// The readers of pairs/ as they were, keeping every pair: the ones that keep
// only the pairs that are looked up must agree with them.
Detected readAllPairs(loc folder, set[str] commits) {
    Detected detected = ();
    for (commit <- commits, exists(folder + "<commit>.tsv")) {
        map[Fragment, map[Fragment, int]] clones = ();
        for (line <- readFileLines(folder + "<commit>.tsv"), line != "") {
            f = split("\t", line);
            Fragment a = <f[0], f[3]>;
            Fragment b = <f[4], f[7]>;
            clones[a] = (clones[a] ? ()) + (b : toInt(f[8]));
            clones[b] = (clones[b] ? ()) + (a : toInt(f[8]));
        }
        detected[commit] = clones;
    }
    return detected;
}

Positions readAllPositions(loc folder, set[str] commits) {
    Positions positions = ();
    for (commit <- commits, exists(folder + "<commit>.tsv")) {
        map[Fragment, set[tuple[int, int]]] here = ();
        for (line <- readFileLines(folder + "<commit>.tsv"), line != "") {
            f = split("\t", line);
            for (k <- [0, 4]) {
                Fragment fr = <f[k], f[k + 3]>;
                here[fr] = (here[fr] ? {}) + {<toInt(f[k + 1]), toInt(f[k + 2])>};
            }
        }
        positions[commit] = here;
    }
    return positions;
}

// In these tests a copy's "hash" is its code: its tokens are its words.
list[str] words(str code) = [w | w <- split(" ", code), w != ""];
map[tuple[str, str], list[str]] tokensOf(Lineage l) = (<c.file, c.hash> : words(c.hash) | x <- l, c <- x.copies);
list[PairHistory] hs(Lineage l, Detected d) = pairHistories(0, l, d, tokensOf(l));
list[PairHistory] ps(Lineage l) = hs(l, allClones(l));
PairHistory p1(Lineage l) = ps(l)[0];

void check(str name, bool ok) { println("<ok ? "PASS" : "FAIL"> <name>"); }

// Code for the content checks: A and B get the same edit (a call of log),
// or B gets an unrelated one.
public str A0 = "x = 1 ;";
public str A1 = "x = 1 ; log ( ) ;";
public str B0 = "y = 1 ;";
public str B1 = "y = 1 ; log ( ) ;";
public str B2 = "y = 2 ;";

// A pair's row of pairs.csv, by column name (pair number 7, last analysed commit 3).
map[str, value] fields(PairHistory h) = (COLUMNS[i] : row(7, h, {}, 3)[i] | i <- [0..size(COLUMNS)]);
