module PairsTest
import IO;
import String;
import List;
import Map;
import Genealogy;
import Pairs;
import LatePropagation;
import Divergence;
import Boilerplate;
import Outcome;
import Periods;
import lang::json::IO;
import Fixtures;
import Commits;

int main(list[str] args) {
  // late propagation
  late = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B1)];
  check("late propagation", [<f.diverged, f.propagated> | f <- latePropagation(p1(late))] == [<1, 2>]);
  check("late propagation names the lagging file", latePropagation(p1(late))[0].laggingFile == "d/B");
  undone = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A0,B0), ab(4,A0,B1)];
  check("an edit undone before the other copy gets it: not late propagation", latePropagation(p1(undone)) == []);
  extended = [ab(1,A0,B0), ab(2,A1,B0), ab(3,"x = 1 ; log ( ) ; z = 3 ;",B0), ab(4,"x = 1 ; log ( ) ; z = 3 ;",B1)];
  check("an edit built on before the other copy gets it: still late propagation", [<f.diverged, f.propagated> | f <- latePropagation(p1(extended))] == [<1, 3>]);
  hosts = [ab(186,"a0","b0"), ab(187,"a1","b0"), ab(221,"a1","b0"), ab(222,"a2","b0"), ab(296,"a2","b0"), ab(297,"a3","b1"), ab(300,"a3","b1")];
  check("unrelated changes of the other copy: not late propagation", latePropagation(p1(hosts)) == []);
  check("...but divergence at 187 and 222", isDivergence(p1(hosts), 2) && separateChanges(p1(hosts)) == [187, 222]);
  gap = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B1)];
  dGap = allClones(gap); dGap["c2"] = apart(A1, B0);
  f = latePropagation(hs(gap, dGap)[0]);
  check("not a clone pair in between: still late propagation, marked", size(f) == 1 && !f[0].stayedClone);
  dEnd = allClones(gap); dEnd["c3"] = apart(A1, B1);
  fEnd = latePropagation(hs(gap, dEnd)[0]);
  check("not a clone pair after the catch-up: still late propagation, marked", size(fEnd) == 1 && !fEnd[0].stayedClone);
  // divergence
  lone = [ab(1,"a","b"), ab(2,"a2","b"), ab(3,"a2","b")];
  check("one separate change: N=1 only", isDivergence(p1(lone), 1) && !isDivergence(p1(lone), 2));
  twice = [ab(1,"a","b"), ab(2,"a2","b"), ab(3,"a3","b")];
  dNo = allClones(twice); dNo["c3"] = apart("a3", "b");
  check("not a clone pair at the end: no divergence, stopped being clones",
        !isDivergence(hs(twice, dNo)[0], 2) && stoppedBeingClones(hs(twice, dNo)[0]));
  gone = [ab(1,"a","b"), ab(2,"a2","b"), ab(3,"a3","b"), v(4,[<"d/A",1,"a3">])];
  check("a copy that leaves the lineage later: its divergence period still counts", isDivergence(p1(gone), 2));
  same = [ab(1,"a","b"), ab(2,"a1","b"), ab(3,"b","b")];
  check("identical at the end: no divergence", !isDivergence(p1(same), 1));
  // boiler-plating
  bp = [ab(1,A0,B0), ab(2,A1,B1)];
  check("boiler-plating", isBoilerplate(p1(bp), {}) && !isDivergence(p1(bp), 1) && latePropagation(p1(bp)) == []);
  far = [v(1,[<"d/A",1,A0>,<"e/B",1,B0>]), v(2,[<"d/A",1,A1>,<"e/B",1,B1>])];
  check("different directories: no boiler-plating", !isBoilerplate(p1(far), {}));
  check("single version: nothing", ps([ab(1,"a","b")]) != [] && !isBoilerplate(p1([ab(1,"a","b")]), {}) && !isDivergence(p1([ab(1,"a","b")]), 1));
  // pairs, not classes
  abc = [v(1,[<"d/A",1,A0>,<"d/B",1,B0>,<"d/C",1,"c ;">]), v(2,[<"d/A",1,A1>,<"d/B",1,B0>,<"d/C",1,"c ;">]), v(3,[<"d/A",1,A1>,<"d/B",1,B1>,<"d/C",1,"c ;">])];
  chain = hs(abc, only(abc, {<"d/A","d/B">, <"d/B","d/C">}));
  check("A-B and B-C clones, A-C not: two pairs", {<h.versions[0].a.file, h.versions[0].b.file> | h <- chain} == {<"d/A","d/B">, <"d/B","d/C">});
  check("late propagation only in A-B", [<h.versions[0].a.file, h.versions[0].b.file> | h <- chain, latePropagation(h) != []] == [<"d/A","d/B">]);
  check("three clones: three pairs", size(ps(abc)) == 3);
  mixed = [h | h <- ps(abc), latePropagation(h) != []];
  check("A changes, B catches up, C does not: A-B late propagation only", [<h.versions[0].a.file, h.versions[0].b.file> | h <- mixed] == [<"d/A","d/B">]);
  sameFile = [v(1,[<"d/A",1,A0>,<"d/A",50,B0>]), v(2,[<"d/A",1,A1>,<"d/A",52,B0>]), v(3,[<"d/A",1,A1>,<"d/A",52,B1>])];
  check("copies in one file: late propagation", size(latePropagation(p1(sameFile))) == 1);
  check("similarity comes from NiCad", similarityJson(p1(late)) == [80, 80, 80]);
  stale = [ab(1,"a","b"), ab(2,"a","b")];
  dStale = allClones(stale); dStale["c2"] = clones({<<"d/A","x">, <"d/B","b">>});
  h = hs(stale, dStale)[0];
  check("a copy NiCad did not see: version skipped, not stopped being clones", size(h.versions) == 1 && !stoppedBeingClones(h));
  // outcomes: one per pair, the first that applies
  check("outcome: not followed", outcome(p1([ab(1,"a","b")]), {}) == "not_followed");
  check("outcome: late propagation", outcome(p1(late), {}) == "late_propagation");
  lateThenApart = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B1), ab(4,"x = 9 ; log ( ) ;",B1), ab(5,"x = 8 ; log ( ) ;",B1)];
  dLate = allClones(lateThenApart); dLate["c5"] = apart("x = 8 ; log ( ) ;", B1);
  hLate = hs(lateThenApart, dLate)[0];
  check("outcome: late propagation goes before stopped being clones", stoppedBeingClones(hLate) && outcome(hLate, {}) == "late_propagation");
  check("outcome: divergence", outcome(p1(hosts), {}) == "divergence");
  check("outcome: stopped being clones", outcome(hs(twice, dNo)[0], {}) == "stopped_being_clones");
  check("outcome: inconsistent only", outcome(p1(lone), {}) == "inconsistent_only");
  check("outcome: boiler-plating goes before consistent only", outcome(p1(bp), {}) == "boilerplate");
  check("outcome: consistent only", outcome(p1(far), {}) == "consistent_only");
  bpLone = [ab(1,A0,B0), ab(2,A1,B1), ab(3,"q = 5 ;",B1)];
  check("outcome: boiler-plating goes before inconsistent only", separateSteps(p1(bpLone)) != [] && outcome(p1(bpLone), {}) == "boilerplate");
  bpApart = [ab(1,A0,B0), ab(2,A1,B1), ab(3,A1,B1)];
  dBpApart = allClones(bpApart); dBpApart["c3"] = apart(A1, B1);
  hBpApart = hs(bpApart, dBpApart)[0];
  check("outcome: boiler-plating goes before stopped being clones", stoppedBeingClones(hBpApart) && outcome(hBpApart, {}) == "boilerplate");
  check("outcome: stopped being clones goes before inconsistent only", separateSteps(hs(twice, dNo)[0]) != [] && outcome(hs(twice, dNo)[0], {}) == "stopped_being_clones");
  check("outcome: unchanged", outcome(p1([ab(1,"a","b"), ab(2,"a","b")]), {}) == "unchanged");
  back = [ab(1,"a","b"), ab(2,"a","b"), ab(3,"a2","b"), ab(4,"a3","b")];
  dBack = allClones(back); dBack["c2"] = apart("a", "b");
  hBack = hs(back, dBack)[0];
  check("a change while not a clone pair is not a separate change", size(separateSteps(hBack)) == 1);
  lateOnly = [ab(1,"a","b"), ab(2,"a","b"), ab(3,"a2","b")];
  dLateOnly = allClones(lateOnly); dLateOnly["c2"] = apart("a", "b");
  check("outcome: changed only while not a clone pair is other", outcome(hs(lateOnly, dLateOnly)[0], {}) == "other");
  check("csv quoting", csvField("a,\"b") == "\"a,\"\"b\"" && csvField(3) == "3");
  check("row has every column", size(row(0, p1(late), {}, 3)) == size(COLUMNS));
  commits = [commitInfo(n, "c<n>", "", 2, 1) | n <- [1..6]];
  cc = cloneCommitRows(commits, [p1(late), p1(bp)]);
  check("clone commits: one row per analysed commit", [r[0] | r <- cc] == [1, 2, 3, 4, 5]);
  check("clone commits: changed, together, separately", [r[2..] | r <- cc] == [[0,0,0], [2,1,1], [1,0,1], [0,0,0], [0,0,0]]);
  // content: a change of layout is no change
  cos = [ab(1,"x = 1 ;","y = 1 ;"), ab(2,"x  =  1 ;","y = 1 ;"), ab(3,"x = 2 ;","y = 1 ;")];
  check("a change of layout is no change", !changedA(p1(cos), 0) && changedA(p1(cos), 1) && cosmeticChanges(p1(cos)) == 1);
  // histories joined where OmniCCG broke the lineage
  before = [ab(1,"a ;","b ;"), ab(2,"a ;","b ;")];
  after = [v(3,[<"e/Z",1,"a ;">,<"e/C",1,"b ;">]), v(4,[<"e/Z",1,"a ;">,<"e/C",1,"b2 ;">])];
  joined = joinBreaks(hs(before, allClones(before)) + pairHistories(1, after, allClones(after), tokensOf(after)), [1, 2, 3, 4]);
  check("a pair continues in the next lineage", size(joined) == 1 && size(joined[0].versions) == 4 && joined[0].lineages == [0, 1]);
  check("...with its copies in the same order", [x.a.hash | x <- joined[0].versions] == ["a ;", "a ;", "a ;", "a ;"] && joined[0].keyA == "d/A#1");
  check("...and the change after the break is found", changedB(joined[0], 2) && !changedA(joined[0], 2));
  other = [v(3,[<"f/A",1,"a ;">,<"f/B",1,"b ;">]), v(4,[<"f/A",1,"a ;">,<"f/B",1,"b ;">])];
  third = [v(3,[<"g/A",1,"a ;">,<"g/B",1,"b ;">]), v(4,[<"g/A",1,"a ;">,<"g/B",1,"b ;">])];
  sameNames = hs(before, allClones(before)) + pairHistories(1, other, allClones(other), tokensOf(other)) + pairHistories(2, third, allClones(third), tokensOf(third));
  check("two continuations with the same file names: not joined", size(joinBreaks(sameNames, [1, 2, 3, 4])) == 3);
  oneMatch = hs(before, allClones(before)) + pairHistories(1, other, allClones(other), tokensOf(other)) + pairHistories(2, after, allClones(after), tokensOf(after));
  j = joinBreaks(oneMatch, [1, 2, 3, 4]);
  check("two continuations, one with the same file names: joined to that one", size(j) == 2 && [jh.lineages | jh <- j, size(jh.versions) == 4] == [[0, 1]]);
  check("a continuation must start at the next commit", size(joinBreaks(hs(before, allClones(before)) + pairHistories(1, after, allClones(after), tokensOf(after)), [1, 2, 3, 4, 5]) ) == 1
        && size(joinBreaks(hs(before, allClones(before)) + pairHistories(1, after, allClones(after), tokensOf(after)), [1, 2, 2, 5])) == 2);
  // a pair split over three lineages is joined whole, whatever the order of the histories
  partA = [ab(1,"a ;","b ;"), ab(2,"a ;","b ;")];
  partB = [v(3,[<"e/A",1,"a ;">,<"e/B",1,"b ;">]), v(4,[<"e/A",1,"a ;">,<"e/B",1,"b ;">])];
  partC = [v(5,[<"f/A",1,"a ;">,<"f/B",1,"b ;">]), v(6,[<"f/A",1,"a ;">,<"f/B",1,"b2 ;">])];
  hA = pairHistories(0, partA, allClones(partA), tokensOf(partA));
  hB = pairHistories(1, partB, allClones(partB), tokensOf(partB));
  hC = pairHistories(2, partC, allClones(partC), tokensOf(partC));
  check("three pieces in order: one history of six versions", [size(x.versions) | x <- joinBreaks(hA + hB + hC, [1, 2, 3, 4, 5, 6])] == [6]);
  check("three pieces in reverse order: one history of six versions", [size(x.versions) | x <- joinBreaks(hC + hB + hA, [1, 2, 3, 4, 5, 6])] == [6]);
  check("three pieces, the middle first: one history of six versions", [size(x.versions) | x <- joinBreaks(hB + hC + hA, [1, 2, 3, 4, 5, 6])] == [6]);
  // how a history ends
  leave = [v(1,[<"d/A",1,"a ;">,<"d/B",1,"b ;">,<"d/C",1,"c ;">]), v(2,[<"d/A",1,"a ;">,<"d/C",1,"c ;">])];
  check("a copy that leaves the class", [ending(lh, 2) | lh <- ps(leave), lh.keyB == "d/B#1"] == ["copy_left"]);
  check("still followed at the last commit: alive", ending(p1(before), 2) == "alive");
  check("the class ended before the last commit", ending(p1(before), 9) == "class_ended");
  // late propagation, judged by content
  unrelated = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B2)];
  check("an unrelated later change of the other copy is not late propagation", latePropagation(p1(unrelated)) == [] && isDivergence(p1(unrelated), 2));
  second = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B2), ab(4,A1,"y = 2 ; log ( ) ;")];
  check("propagated at the second later change", [<lf.diverged, lf.propagated> | lf <- latePropagation(p1(second))] == [<1, 3>]);
  joint = [ab(1,A0,B0), ab(2,A1,B0), ab(3,"x = 1 ; log ( ) ; z ( ) ;",B1)];
  check("propagated in a change of both copies", [<lf.diverged, lf.propagated> | lf <- latePropagation(p1(joint))] == [<1, 2>]);
  onward = [ab(1,A0,B0), ab(2,A1,B0), ab(3,A1,B1), ab(4,"x = 2 ; log ( ) ;",B1)];
  check("a propagation is not an independent change", isPropagation(p1(onward), 1) && independentSteps(p1(onward)) == [2] && !isDivergence(p1(onward), 2));
  // boiler-plating, judged by content
  check("a joint change in a large commit is no evidence", !isBoilerplate(p1(bp), {"c2"}) && evidenceSteps(p1(bp), {"c2"}) == []);
  different = [ab(1,A0,B0), ab(2,A1,"y = 1 ; check ( y ) ;")];
  check("a joint change with different edits is no evidence", evidenceSteps(p1(different), {}) == [] && !isBoilerplate(p1(different), {}));
  // pairs.csv
  fl = fields(p1(late));
  check("pairs.csv: a late propagation", fl["propagated"] == 1 && fl["propagations"] == 1 && fl["independent_changes"] == 0 && fl["late_propagations"] == 1);
  fb = fields(p1(bp));
  check("pairs.csv: a joint same edit", fb["together_changes"] == 1 && fb["together_same_edit"] == 1 && fb["together_in_large_commits"] == 0);
  fc = fields(p1(cos));
  check("pairs.csv: pair, lineages, ending, cosmetic changes", fc["pair"] == 7 && fc["lineages"] == "0" && fc["ending"] == "alive" && fc["cosmetic_changes"] == 1);
  // clone types (Roy and Cordy), when NiCad first reports the pair and when it last does
  value typeOf(str a, str b) = fields(p1([ab(1, a, b), ab(2, a, b)]))["type_first"];
  check("type 1: the same tokens", typeOf("x = 1 ;", "x = 1 ;") == 1);
  check("type 2: other names", typeOf("x = f ( a ) ;", "y = g ( b ) ;") == 2);
  check("type 2: other literals", typeOf("s = \"a\" + 1 ;", "s = \"b\" + 2.5 ;") == 2);
  check("type 2: another primitive type", typeOf("int x = 1 ;", "long x = 1 ;") == 2);
  check("type 3: a statement more", typeOf("x = 1 ;", "x = 1 ; log ( ) ;") == 3);
  check("type 3: another operator", typeOf("x = a + b ;", "x = a - b ;") == 3);
  drift = [ab(1, A0, B0), ab(2, A1, B0)];
  check("types: type 2 first, type 3 at the end", fields(p1(drift))["type_first"] == 2 && fields(p1(drift))["type_last"] == 3);
  dLate = allClones(drift); dLate["c1"] = apart(A0, B0);
  check("types: from the first version where NiCad reports the pair", fields(hs(drift, dLate)[0])["type_first"] == 3);
  shown = asJSON(pairJson(p1(cos), ()));
  check("report: a change of layout is not shown as a change", size(findAll(shown, "\"changed\":true")) == 1 && size(findAll(shown, "\"changed\":false")) == 5);
  check("code.tsv: the code is the last field", codeField("d/A.java\t12\t[\"x\",\";\"]\t\"x;\"") == "\"x;\"");
  // pairs/: only the pairs of the versions' copies are kept
  three = [v(1, [<"d/A",1,"a">, <"d/B",1,"b">, <"d/C",1,"c">]), v(2, [<"d/A",1,"a2">, <"d/B",1,"b">, <"d/C",1,"c">])];
  loc folder = |cwd:///pairs-test/|;
  mkDirectory(folder);
  str pairLine(str f1, str h1, int s1, str f2, str h2, int s2, int similarity) = "<f1>\t<s1>\t<s1 + 5>\t<h1>\t<f2>\t<s2>\t<s2 + 5>\t<h2>\t<similarity>";
  // c1: C's only clone is a copy of no version; Y and Z are no version's copies
  writeFile(folder + "c1.tsv", intercalate("\n", [pairLine("d/A","a",1,"d/B","b",1,90), pairLine("d/A","a",1,"d/Z","z",9,80),
                                                  pairLine("d/Y","y",3,"d/Z","z",9,70), pairLine("d/C","c",1,"d/Y","y",3,75),
                                                  pairLine("d/A","a",20,"d/C","c",1,60)]) + "\n");
  writeFile(folder + "c2.tsv", intercalate("\n", [pairLine("d/B","b",1,"d/C","c",1,85), pairLine("d/A","a2",1,"d/Z","z",9,80)]) + "\n");
  everything = readAllPairs(folder, {"c1", "c2"});
  kept = readPairs(folder, versionCopies([three]));
  check("pairs of version copies only: the same pair histories", hs(three, kept) == hs(three, everything));
  check("...from fewer pairs", size(kept["c1"][<"d/A", "a">]) < size(everything["c1"][<"d/A", "a">]) && <"d/Y", "y"> notin kept["c1"]);
  placesAll = readAllPositions(folder, {"c1", "c2"});
  placesKept = readPositions(folder, pairCopies(hs(three, kept)));
  check("places of pair copies only: the same report", [pairJson(h, placesKept) | h <- hs(three, kept)] == [pairJson(h, placesAll) | h <- hs(three, everything)]);
  check("...with a copy found in two places", placesKept["c1"][<"d/A", "a">] == {<1, 6>, <20, 25>});
  return 0;
}
