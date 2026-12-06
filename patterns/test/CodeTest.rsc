module CodeTest

import IO;
import List;
import String;
import Code;
import Commits;

list[str] w(str s) = [x | x <- split(" ", s), x != ""];
void check(str name, bool ok) { println("<ok ? "PASS" : "FAIL"> <name>"); }
list[CommitInfo] counted(list[int] changed) = [commitInfo(i + 1, "c<i + 1>", "2020-01-01", 300, changed[i]) | i <- [0..size(changed)]];

int main(list[str] args) {
  // edits
  check("a renamed copy carries the same edit", carriesEdit(w("x = 1 ;"), w("x = 1 ; log ( ) ;"), w("y = 1 ;"), w("y = 1 ; log ( ) ;")));
  v = vocabulary([w("x = 1 ;"), w("x = 1 ; log ( ) ;")], [w("y = 1 ;"), w("y = 1 ; check ( y ) ;")]);
  check("an unrelated edit carries less than half",
        carries(edit(w("x = 1 ;"), w("x = 1 ; log ( ) ;"), v), edit(w("y = 1 ;"), w("y = 1 ; check ( y ) ;"), v)) < 0.5);
  check("an unrelated edit is not carried", !carriesEdit(w("x = 1 ;"), w("x = 1 ; log ( ) ;"), w("y = 1 ;"), w("y = 1 ; check ( y ) ;")));
  check("an empty edit carries nothing: -1", carries(edit(w("a = 1 ;"), w("a = 1 ;"), {}), edit(w("b ;"), w("c ;"), {})) == -1.0);
  check("names the edit keeps are hidden", edit(w("x = 1 ;"), w("x = 2 ;"), {}) == edit(w("y = 1 ;"), w("y = 2 ;"), {}));
  check("names the edit adds stay", edit(w("x = 1 ;"), w("x = 1 ; log ( ) ;"), {}) != edit(w("x = 1 ;"), w("x = 1 ; check ( ) ;"), {}));
  check("names of one copy only are hidden, also when the edit removes them", edit(w("x = f ( ) ;"), w("x = 1 ;"), {}) == edit(w("x = g ( ) ;"), w("x = 1 ;"), {}));
  // f is in both copies (the other one calls it), but as a method name it is hidden
  check("method names are hidden", sameEdit(w("void f ( ) { }"), w("public void f ( ) { }"), w("void g ( ) { f ( ) ; }"), w("public void g ( ) { f ( ) ; }")));
  check("an annotation is not the method name", vocabulary([w("@ SuppressWarnings ( \"x\" ) void f ( )")], [w("@ SuppressWarnings ( \"x\" ) void g ( ) { f ( ) ; }")]) == {"SuppressWarnings"});
  check("the same edit both ways", sameEdit(w("a ( ) ;"), w("a ( ) ; b ( ) ;"), w("a ( ) ; c ;"), w("a ( ) ; c ; b ( ) ;")));
  check("different edits", !sameEdit(w("a ( ) ;"), w("a ( ) ; b ( ) ;"), w("a ( ) ;"), w("a ( 1 ) ;")));
  check("renaming to the same new name is the same edit", sameEdit(w("x = 1 ;"), w("count = 1 ;"), w("y = 1 ;"), w("count = 1 ;")));
  check("renaming to different names is not", !sameEdit(w("x = 1 ;"), w("z = 1 ;"), w("y = 1 ;"), w("q = 1 ;")));
  check("two empty edits are the same", sameEdit(w("a ;"), w("a ;"), w("b ;"), w("b ;")));
  check("one empty edit is not the same", !sameEdit(w("a ;"), w("a ;"), w("y = 1 ;"), w("y = 2 ;")));
  check("a removal that matches only half of a replacement is not carried",
        !carriesEdit(w("super ( n , Type . TSIG , d ) ;"), w("super ( n , Type . TKEY , d ) ;"), w("super ( n , Type . TSIG , d ) ;"), w("this ( n , d ) ;")));
  check("an edit counts each occurrence", edit(w("x ; x ;"), w("x ; x ; x ;"), {"x"}).added != ());
  check("half of the added and half of the removed is carried",
        carriesEdit(w("a = ( short ) s ; b = ( byte ) s ; c = s ;"), w("a = s ; b = s ; c = s ;"), w("d = ( byte ) s ; e = s ;"), w("d = s ; e = s ;")));
  // large commits
  check("under 100 commits: no large commits", largeCommits(counted([1..100])) == {});
  check("the 1% that change the most files", largeCommits(counted([1..201])) == {"c199", "c200"});
  check("and at least 10 files", largeCommits(counted([9] + [1 | _ <- [1..200]])) == {});
  check("commits that tie with the 1% count too", largeCommits(counted([50, 50, 50] + [1 | _ <- [1..200]])) == {"c1", "c2", "c3"});
  check("years: the first analysed commit of each year", yearStarts([commitInfo(1, "a", "1998-09-06", 1, 1), commitInfo(2, "b", "1998-10-01", 1, 1),
        commitInfo(3, "c", "1999-01-02", 1, 1)]) == [<1, "1998">, <3, "1999">]);
  return 0;
}
