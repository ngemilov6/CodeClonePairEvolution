module Genealogy

// Reads OmniCCG's clone genealogy (ccg_data.xml), computes transition
// patterns, and writes the HTML report.
import IO;
import List;
import Map;
import Set;
import String;
import lang::json::IO;
import lang::xml::DOM;

data Copy = copy(str file, int startLine, int endLine, str hash);
data Version = version(int nr, str commit, str evolution, str change, list[Copy] copies);
alias Lineage = list[Version];

data CopyMatch = copyMatch(str key, str beforeHash, str afterHash, str beforeFile, str afterFile);

data Transition
    = transition(
          int fromIndex, int toIndex, int fromNr, int toNr, str fromCommit, str toCommit, bool matchable,
          str matchingIssue, list[CopyMatch] matches, list[str] addedKeys, list[str] removedKeys,
          str changePattern, str evolutionPattern, str reportedChange, str reportedEvolution);

// One clone class followed over the versions reported by OmniCCG.
list[Lineage] readLineages(loc xml) {
    if (document(element(_, "lineages", lineages)) := parseXMLDOMTrim(readFile(xml))) {
        return
            [[readVersion(kids) | element(_, "version", kids) <- versions]
            | element(_, "lineage", versions) <- lineages];
    }
    throw "<xml> is not a ccg_data.xml from OmniCCG";
}

Version readVersion(list[Node] kids) {
    copies
        = [copy(
               relative(attr(s, "file")),
               toInt(attr(s, "startline")),
               toInt(attr(s, "endline")),
               attr(s, "hash")
           ) | element(_, "class", cls) <- kids, element(_, "source", s) <- cls];
    return
        version(
            toInt(attr(kids, "nr")),
            attr(kids, "hash"),
            attr(kids, "evolution"),
            attr(kids, "change"),
            copies
        );
}

str attr(list[Node] kids, str name) = [t | attribute(_, n, t) <- kids, n == name][0];

// OmniCCG writes absolute paths into its workspace: retain the repository path.
str relative(str path) = /cloned_repositories\/[^\/]+\/repo\/<rest:.*>$/ := path ? rest : path;

str directory(str file) = /^<d:.*>\/[^\/]*$/ := file ? d : ".";

set[str] hashes(Version v) = {c.hash| c <- v.copies};

// Keep the last snapshot for each consecutive run of equal commit numbers.
Lineage perCommit(Lineage l) {
    if (size(l) <= 1)
        return l;
    kept = [];
    for (i <- [0..size(l) - 1]) {
        current = l[i];
        next = l[i + 1];
        if (current.nr != next.nr)
            kept += current;
    }
    kept += l[size(l) - 1];
    return kept;
}

// How the copies of two consecutive versions correspond, as positions in their
// copies lists. Ambiguous: some copies of a file could not be told apart.
data Matching = matching(list[tuple[int, int]] pairs, bool ambiguous);

bool isBefore(Copy a, Copy b) = a.file == b.file ? a.startLine < b.startLine : a.file < b.file;

list[int] byPosition(list[Copy] copies)
    = sort([0..size(copies)], bool (int a, int b) { return isBefore(copies[a], copies[b]); });

// A class can have several copies in one file, so the path alone is not enough:
//   1. copies in the same file with the same code;
//   2. copies with the same code whose file is gone: it was renamed;
//   3. what is left in a file, in line order, if it has as many copies as before.
Matching matchCopies(list[Copy] old, list[Copy] now) {
    list[int] freeOld = byPosition(old);
    list[int] freeNow = byPosition(now);
    list[tuple[int, int]] pairs = [];
    
    for (b <- freeOld) {
        candidates = [n | n <- freeNow, now[n].file == old[b].file, now[n].hash == old[b].hash];
        if (candidates != []) {
            pairs += [<b, candidates[0]>];
            freeOld -= [b];
            freeNow -= [candidates[0]];
        }
    }
    
    oldFiles = {c.file | c <- old};
    nowFiles = {c.file | c <- now};
    for (b <- freeOld, old[b].file notin nowFiles) {
        sources = [x | x <- freeOld, old[x].file notin nowFiles, old[x].hash == old[b].hash];
        candidates = [n | n <- freeNow, now[n].file notin oldFiles, now[n].hash == old[b].hash];
        if (size(sources) == 1 && size(candidates) == 1) {
            pairs += [<b, candidates[0]>];
            freeOld -= [b];
            freeNow -= [candidates[0]];
        }
    }
    
    bool ambiguous = false;
    for (file <- oldFiles & nowFiles) {
        oldRest = [b | b <- freeOld, old[b].file == file];
        nowRest = [n | n <- freeNow, now[n].file == file];
        if (size(oldRest) == size(nowRest))
            pairs += [<oldRest[k], nowRest[k]> | k <- [0..size(oldRest)]];
        else if (oldRest != [] && nowRest != [])
            ambiguous = true;
    }
    return matching(pairs, ambiguous);
}

str classifyChange(list[CopyMatch] matches, bool canMatch) {
    if (!canMatch || matches == [])
        return "NotComparable";
    int changedCount = size([m | m <- matches, m.beforeHash != m.afterHash]);
    
    if (changedCount == 0)
        return "Same";
    if (changedCount == size(matches))
        return "Consistent";
    return "Inconsistent";
}

// Count-based evolution pattern; these spellings match OmniCCG's XML labels.
str evolution(Version before, Version after) {
    if (size(before.copies) == size(after.copies))
        return "Same";
    if (size(after.copies) > size(before.copies))
        return "Add";
    return "Subtract";
}

// A key no earlier copy of the lineage has had: its file and a number.
str freshKey(str file, set[str] used) {
    int k = 1;
    while ("<file>#<k>" in used)
        k += 1;
    return "<file>#<k>";
}

// The copies' keys in each version (by position in its copies list), and the
// transitions between the versions.
data Following = following(list[map[int, str]] keys, list[Transition] transitions);

list[Transition] transitions(Lineage l) = followCopies(l).transitions;

// A copy keeps its key for as long as it can be followed, so keys can be
// compared between transitions. In a file whose copies can't be told apart,
// the copies left unmatched get new keys; the other copies keep theirs. A key
// that is lost never comes back.
Following followCopies(Lineage l) {
    if (l == [])
        return following([], []);
    set[str] used = {};
    map[int, str] oldKeys = ();
    for (p <- byPosition(l[0].copies)) {
        key = freshKey(l[0].copies[p].file, used);
        used += {key};
        oldKeys[p] = key;
    }
    
    list[map[int, str]] keys = [oldKeys];
    list[Transition] result = [];
    for (i <- [0..size(l) - 1]) {
        before = l[i];
        after = l[i + 1];
        m = matchCopies(before.copies, after.copies);
        canMatch = !m.ambiguous;
        list[tuple[int, int]] pairs = m.pairs;
        
        map[int, str] newKeys = (n : oldKeys[b] | <b, n> <- pairs);
        kept = {newKeys[n] | n <- newKeys};
        list[str] added = [];
        for (p <- byPosition(after.copies), p notin newKeys) {
            key = freshKey(after.copies[p].file, used);
            used += {key};
            newKeys[p] = key;
            added += [key];
        }
        list[str] removed = [oldKeys[b] | b <- byPosition(before.copies), oldKeys[b] notin kept];
        matches = [copyMatch(oldKeys[b], before.copies[b].hash, after.copies[n].hash,
                             before.copies[b].file, after.copies[n].file) | <b, n> <- pairs];
        
        result += [transition(
            i,
            i + 1,
            before.nr,
            after.nr,
            before.commit,
            after.commit,
            canMatch,
            canMatch ? "" : "Copies in one file cannot be told apart",
            matches,
            canMatch ? added : [],
            canMatch ? removed : [],
            classifyChange(matches, canMatch),
            evolution(before, after),
            after.change,
            after.evolution
        )];
        oldKeys = newKeys;
        keys += [newKeys];
    }
    return following(keys, result);
}

str files(Version v) = intercalate(", ", [c.file | c <- v.copies]);

value lineageJson(Lineage l)
    = [(
       "nr"                : v.nr,                                     
       "commit"            : v.commit,                                 
       "reportedEvolution" : v.evolution,                              
       "reportedChange"    : v.change,                                 
       "copies"            : [("file"  : c.file,     
                               "start" : c.startLine,
                               "end"   : c.endLine,  
                               "hash"  : c.hash      ) | c <- v.copies]
       ) | v <- l];

value transitionJson(Transition t)
    = (
      "fromIndex"         : t.fromIndex,                               
      "toIndex"           : t.toIndex,                                 
      "fromNr"            : t.fromNr,                                  
      "toNr"              : t.toNr,                                    
      "fromCommit"        : t.fromCommit,                              
      "toCommit"          : t.toCommit,                                
      "matchable"         : t.matchable,                               
      "matchingIssue"     : t.matchingIssue,                           
      "computedChange"    : t.changePattern,                           
      "computedEvolution" : t.evolutionPattern,                        
      "reportedChange"    : t.reportedChange,                          
      "reportedEvolution" : t.reportedEvolution,                       
      "addedKeys"         : t.addedKeys,                               
      "removedKeys"       : t.removedKeys,                             
      "matches"           : [(
                             "key"        : m.key,                     
                             "beforeHash" : m.beforeHash,              
                             "afterHash"  : m.afterHash,               
                             "changed"    : m.beforeHash != m.afterHash
                             )
                            | m <- t.matches]
      );

value transitionsJson(Lineage l) = [transitionJson(t) | t <- transitions(l)];

loc writeReport(loc results, int lineages, int pairs, list[map[str, value]] patterns, value histories, str code) {
    map[str, value] report = ("results"   : results.path,
                              "lineages"  : lineages,
                              "pairs"     : pairs,
                              "patterns"  : patterns,
                              "histories" : histories);
    
    str json = replaceAll(asJSON(report), "\</", "\<\\/");
    loc page = results + "patterns.html";
    
    writeFile(page, replaceFirst(replaceFirst(readFile(|cwd:///report.html|), "__CODE__", code), "__DATA__", json));
    
    return page;
}