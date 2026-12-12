module Code

// What changed in a copy, judged by its code. clone_evo.py saves the Java
// tokens of every copy (comments and whitespace left out) in code.tsv:
//   - a copy changed only if its tokens changed, so a change of layout or
//     comments is no change;
//   - an edit is the token pairs added and those removed, each counted as
//     often as it occurs. The names an edit adds stay as they are: they are
//     what the edit is about. Of the other names, those that occur in only one
//     of the two copies, and both methods' own names, become "$", so that
//     copies with different names can be compared;
//   - one edit carries another if the other has at least SAME_EDIT of the
//     token pairs it added, and at least SAME_EDIT of those it removed.
// SAME_EDIT was calibrated on dnsjava: experiments/calibration/.
import IO;
import List;
import Set;
import String;
import lang::json::IO;
import util::Math;

public int GRAM = 2;
public real SAME_EDIT = 0.5;

// Token pairs and how often they occur.
alias Bag = map[list[str], int];
alias Edit = tuple[Bag added, Bag removed];

set[str] KEYWORDS = {"abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const",
    "continue", "default", "do", "double", "else", "enum", "extends", "final", "finally", "float", "for", "goto",
    "if", "implements", "import", "instanceof", "int", "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "void", "volatile", "while", "var", "true", "false", "null"};

bool isIdentifier(str t) = /^[A-Za-z_$][A-Za-z0-9_$]*$/ := t && t notin KEYWORDS;

set[str] PRIMITIVE_TYPES = {"boolean", "byte", "char", "short", "int", "long", "float", "double"};

// A literal stays one token: a string or character, a number, true, false or null.
bool isLiteral(str t) = /^["'0-9]/ := t || /^\.[0-9]/ := t || t in {"true", "false", "null"};

// The tokens with each identifier, literal and primitive type replaced by a
// placeholder: two copies that agree then differ at most as a Type-2 clone pair
// does, in names, literals and types (Roy and Cordy).
list[str] normalized(list[str] ts)
    = [isIdentifier(t) ? "$name" : isLiteral(t) ? "$literal" : t in PRIMITIVE_TYPES ? "$type" : t | t <- ts];

// The tokens of the wanted copies, by file and code hash.
map[tuple[str file, str hash], list[str]] readTokens(loc results, set[tuple[str, str]] wanted) {
    map[tuple[str file, str hash], list[str]] tokens = ();
    for (line <- readFileLines(results + "code.tsv")) {
        fields = split("\t", line);
        if (size(fields) != 4)
            throw "<results.path>/code.tsv is from before tokens were saved: run OmniCCG again (run.sh without --patterns-only)";
        key = <fields[0], fields[1]>;
        if (key in wanted)
            tokens[key] = parseJSON(#list[str], fields[2]);
    }
    return tokens;
}

// The method's own name: the first identifier before "(" that isn't an annotation.
str methodName(list[str] ts) {
    for (i <- [0..size(ts) - 1], ts[i + 1] == "(", isIdentifier(ts[i]), i == 0 ? true : ts[i - 1] != "@")
        return ts[i];
    return "";
}

set[str] identifiers(list[list[str]] versions) = {t | ts <- versions, t <- ts, isIdentifier(t)};

// The identifiers kept in edits: in both copies, but not the methods' names.
set[str] vocabulary(list[list[str]] x, list[list[str]] y)
    = (identifiers(x) & identifiers(y)) - {methodName(ts) | ts <- x + y};

list[str] blind(list[str] ts, set[str] kept) = [isIdentifier(t) && t notin kept ? "$" : t | t <- ts];

Bag grams(list[str] ts) {
    list[list[str]] tokenPairs = size(ts) < GRAM ? (ts == [] ? [] : [ts]) : [ts[i..i + GRAM] | i <- [0..size(ts) - GRAM + 1]];
    Bag counted = ();
    for (g <- tokenPairs)
        counted[g] = (counted[g] ? 0) + 1;
    return counted;
}

// What x has more of than y.
Bag minus(Bag x, Bag y) = (g : x[g] - (y[g] ? 0) | g <- x, x[g] > (y[g] ? 0));

int count(Bag x) = (0 | it + x[g] | g <- x);

int common(Bag x, Bag y) = (0 | it + min(x[g], y[g]) | g <- x, g in y);

// shared: the vocabulary of the two copies. The names this edit adds stay too.
Edit edit(list[str] before, list[str] after, set[str] shared) {
    kept = shared + (identifiers([after]) - identifiers([before]));
    b = grams(blind(before, kept));
    a = grams(blind(after, kept));
    return <minus(a, b), minus(b, a)>;
}

// The share of e1 that is also in e2: of what e1 added, and of what it removed,
// whichever is smaller (a part e1 doesn't have doesn't count); -1.0 if e1 is empty.
real carries(Edit e1, Edit e2) {
    list[real] shares = [toReal(common(e1.added, e2.added)) / count(e1.added) | e1.added != ()]
                      + [toReal(common(e1.removed, e2.removed)) / count(e1.removed) | e1.removed != ()];
    return shares == [] ? -1.0 : min(shares);
}

// The change of copy x (x0 to x1) is also in the change of copy y (y0 to y1).
bool carriesEdit(list[str] x0, list[str] x1, list[str] y0, list[str] y1) {
    kept = vocabulary([x0, x1], [y0, y1]);
    return carries(edit(x0, x1, kept), edit(y0, y1, kept)) >= SAME_EDIT;
}

// Both copies got the same edit. Two edits that are empty once the copies' own
// identifiers are hidden (each only renamed its own) count as the same.
bool sameEdit(list[str] a0, list[str] a1, list[str] b0, list[str] b1) {
    kept = vocabulary([a0, a1], [b0, b1]);
    ea = edit(a0, a1, kept);
    eb = edit(b0, b1, kept);
    ca = carries(ea, eb);
    cb = carries(eb, ea);
    if (ca < 0.0 || cb < 0.0)
        return ca < 0.0 && cb < 0.0;
    return ca >= SAME_EDIT && cb >= SAME_EDIT;
}
