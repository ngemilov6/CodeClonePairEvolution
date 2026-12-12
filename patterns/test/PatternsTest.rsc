module PatternsTest
import IO;
import Exception;
import List;
import Patterns;
import Fixtures;

int main(list[str] args) {
  list[str] said = [];
  void remember(str line) { said += [line]; }

  code = whenOutOfMemory(int () { throw Java("OutOfMemoryError", "Java heap space"); }, remember);
  check("the heap of Java running out inside a library function: said as Java itself says it",
        said == ["java.lang.OutOfMemoryError: Java heap space"]);
  check("...and the pattern detection ends with code 3", code == 3);
  said = [];
  code = whenOutOfMemory(int () { throw Java("OutOfMemoryError", "Java heap space", IllegalArgument()); }, remember);
  check("...also with a cause", said == ["java.lang.OutOfMemoryError: Java heap space"] && code == 3);
  said = [];
  check("otherwise the result of the work, and nothing said", whenOutOfMemory(int () { return 0; }, remember) == 0 && said == []);
  return 0;
}
