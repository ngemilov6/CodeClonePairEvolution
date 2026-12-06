module GenealogyTest
import IO;
import List;
import Genealogy;
import Map;
Version v(int nr, list[tuple[str,int,str]] cs) = version(nr, "c<nr>", "Same", "Same", [copy(f, s, s + 5, h) | <f, s, h> <- cs]);
void check(str name, bool ok) { println("<ok ? "PASS" : "FAIL"> <name>"); }
int main(list[str] args) {
  four = [v(i, [<"d/A",1,"a<i>">, <"d/B",1,"b<i>">]) | i <- [0..4]];
  check("perCommit keeps all distinct commits", [x.nr | x <- perCommit(four)] == [0,1,2,3]);
  check("perCommit keeps last of a commit", [x.copies[0].hash | x <- perCommit([v(1,[<"d/A",1,"x">]), v(1,[<"d/A",1,"y">]), v(2,[<"d/A",1,"z">])])] == ["y","z"]);
  check("4 versions, 3 transitions", size(transitions(four)) == 3);
  check("2 versions, 1 transition", size(transitions(four[0..2])) == 1);
  late = [v(1,[<"d/A",1,"a">,<"d/B",1,"b">]), v(2,[<"d/A",1,"a2">,<"d/B",1,"b">]), v(3,[<"d/A",1,"a2">,<"d/B",1,"b2">])];
  rm = [v(1,[<"d/A",1,"a">,<"d/A",50,"b">,<"d/A",90,"c">]), v(2,[<"d/A",40,"b">,<"d/A",80,"c">])];
  t = transitions(rm)[0];
  check("same-file removal is Same", t.matchable && t.changePattern == "Same" && size(t.removedKeys) == 1);
  key = [v(1,[<"d/A",1,"a">,<"d/A",50,"b">,<"d/A",90,"c">]), v(2,[<"d/A",40,"b">,<"d/A",80,"c">]), v(3,[<"d/A",40,"b2">,<"d/A",80,"c">])];
  ts = transitions(key);
  check("identity survives a removal", [m.key | m <- ts[1].matches, m.beforeHash != m.afterHash] == [m.key | m <- ts[0].matches, m.beforeHash == "b"]);
  amb = [v(1,[<"d/A",1,"a">,<"d/A",50,"b">]), v(2,[<"d/A",1,"x">])];
  check("ambiguous stays NotComparable", transitions(amb)[0].changePattern == "NotComparable");
  mixed = [v(1,[<"d/A",1,"a">,<"d/A",50,"b">,<"d/B",1,"c">]), v(2,[<"d/A",1,"x">,<"d/B",1,"c">])];
  f = followCopies(mixed);
  check("an ambiguous file leaves the other files matched", f.keys[1][1] == f.keys[0][2] && f.transitions[0].changePattern == "NotComparable");
  check("...and makes its own copies new", f.keys[1][0] notin range(f.keys[0]));
  ren = [v(1,[<"d/A",1,"a">,<"d/B",1,"b">]), v(2,[<"d/A2",1,"a">,<"d/B",1,"b">])];
  t = transitions(ren)[0];
  check("unchanged renamed file is matched", size(t.matches) == 2 && t.changePattern == "Same");
  swap = [v(1,[<"d/A",1,"a">,<"d/B",1,"b">]), v(2,[<"d/B",1,"b">,<"d/A",1,"a">])];
  check("listing order is irrelevant", transitions(swap)[0].changePattern == "Same");
  return 0;
}
