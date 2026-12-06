module PeriodsTest

import IO;
import List;
import Genealogy;
import Pairs;
import Periods;
import Fixtures;

list[tuple[str, int, int]] spans(PairHistory h) = [<p.pattern, p.from, p.to> | p <- periods(h, {}, false, 2)];

int main(list[str] args) {
  // one period of each pattern
  late = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B1)];
  check("late propagation: from the change to the propagation", spans(p1(late)) == [<"late_propagation", 1, 2>]);
  div = [ab(1,A0,B0), ab(2,"x = 2 ;",B0), ab(3,"x = 3 ;",B0)];
  check("divergence: from the first to the last independent change", spans(p1(div)) == [<"divergence", 1, 2>]);
  check("one independent change: no period", spans(p1([ab(1,A0,B0), ab(2,"x = 2 ;",B0), ab(3,"x = 2 ;",B0)])) == []);
  bp2 = [ab(1,A0,B0), ab(2,A1,B1), ab(3,A1,B1), ab(4,"x = 1 ; log ( ) ; f ( ) ;","y = 1 ; log ( ) ; f ( ) ;")];
  check("boiler-plating: from the first to the last same edit", spans(p1(bp2)) == [<"boilerplate", 1, 3>]);
  check("boiler-plating needs a commit that is not large", spans(hs(bp2, allClones(bp2))[0]) != [] && periods(p1(bp2), {"c2", "c4"}, false, 2) == []);
  // a pattern gives way to another
  turn = [ab(1,A0,B0), ab(2,A1,B1), ab(3,A1,"y = 2 ; log ( ) ;"), ab(4,A1,"y = 3 ; log ( ) ;")];
  check("boiler-plating, then divergence", spans(p1(turn)) == [<"boilerplate", 1, 1>, <"divergence", 2, 3>]);
  check("the sequence of patterns", sequence(periods(p1(turn), {}, false, 2)) == "boilerplate\>divergence");
  // precedence and runs
  inLate = [ab(1,A0,B0), ab(2,A1,B0), ab(3,"x = 2 ; log ( ) ;",B0), ab(4,"x = 2 ; log ( ) ;",B1)];
  check("a change inside a late propagation belongs to it", spans(p1(inLate)) == [<"late_propagation", 1, 3>]);
  two = [ab(1,A0,B0), ab(2,A1,B0), ab(3,"x = 1 ; log ( ) ; f ( ) ;",B0), ab(4,"x = 1 ; log ( ) ; f ( ) ;","y = 1 ; log ( ) ; f ( ) ;")];
  check("overlapping late propagations merge", [<p.pattern, p.from, p.to, p.changes> | p <- periods(p1(two), {}, false, 2)] == [<"late_propagation", 1, 3, 2>]);
  jd = [ab(1,A0,B0), ab(2,"x = 2 ;",B0), ab(3,"x = 2 ; log ( ) ;",B1), ab(4,"x = 3 ; log ( ) ;",B1)];
  check("a joint change inside a divergence belongs to it", spans(p1(jd)) == [<"divergence", 1, 3>]);
  nc = [ab(1,A0,B0), ab(2,"x = 2 ;",B0), ab(3,"x = 3 ;",B0), ab(4,"x = 4 ;",B0)];
  dnc = allClones(nc); dnc["c3"] = apart("x = 3 ;", B0);
  check("a version where they are not clones ends a divergence", spans(hs(nc, dnc)[0]) == []);
  // open periods
  check("the last period is open while the pair is still followed", [p.open | p <- periods(p1(div), {}, true, 2)] == [true]);
  check("...and closed when it is not", [p.open | p <- periods(p1(div), {}, false, 2)] == [false]);
  check("a late propagation is never open", [p.open | p <- periods(p1(late), {}, true, 2)] == [false]);
  // how patterns change
  check("pattern changes, and the ending", patternChanges(5, p1(turn), periods(p1(turn), {}, false, 2), "alive")
        == [<"boilerplate", "divergence", 5, "c3">, <"divergence", "alive", 5, "c4">]);
  check("no pattern: no changes", patternChanges(5, p1([ab(1,"a","b"), ab(2,"a","b")]), [], "alive") == []);
  // labels: a pair has a pattern if it has a period of it
  check("has a divergence period", isDivergence(p1(div), 2) && !isDivergence(p1(late), 1));
  check("has a boiler-plating period", isBoilerplate(p1(turn), {}) && !isBoilerplate(p1(div), {}));
  // the files
  check("pairs.csv: the sequence of patterns", fields(p1(turn))["sequence"] == "boilerplate\>divergence");
  dates = (1 : "2001-01-01", 2 : "2001-01-02", 3 : "2001-01-03", 4 : "2001-01-04");
  check("periods.csv: one row per period", periodRows(7, p1(turn), periods(p1(turn), {}, false, 2), dates)
        == [[7, 0, 1, "boilerplate", 2, "c2", "2001-01-02", 2, "c2", "2001-01-02", 1, 0],
            [7, 0, 2, "divergence", 3, "c3", "2001-01-03", 4, "c4", "2001-01-04", 2, 0]]);
  check("pattern changes counted as pairs and as commits", changeCounts([<"a", "b", 1, "c1">, <"a", "b", 2, "c1">, <"a", "b", 1, "c1">, <"b", "x", 1, "c2">])
        == [<"a", "b", 3, 2>, <"b", "x", 1, 1>]);
  check("sequences counted, most common first", sequenceCounts(["a", "", "a\>b", "a"]) == [<"a", 2>, <"a\>b", 1>]);
  return 0;
}
