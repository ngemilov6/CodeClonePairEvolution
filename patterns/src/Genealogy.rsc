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
    for (i <- [0..size(l) - 2]) {
        current = l[i];
        next = l[i + 1];
        if (current.nr != next.nr)
            kept += current;
    }
    kept += l[size(l) - 1];
    return kept;
}

// Path-only identity is safe only if a class has at most one copy per file.
str copyKey(Copy c) = c.file;

bool uniqueCopyKeys(list[Copy] copies) = size({copyKey(c)| c <- copies}) == size(copies);

map[str, Copy] copiesByKey(list[Copy] copies) = (copyKey(c): c| c <- copies);

bool matchable(Version before, Version after)
    = uniqueCopyKeys(before.copies) && uniqueCopyKeys(after.copies);

list[CopyMatch] matchedCopies(Version before, Version after) {
    if (!matchable(before, after))
        return [];
    oldByKey = copiesByKey(before.copies);
    newByKey = copiesByKey(after.copies);
    shared = domain(oldByKey) & domain(newByKey);
    matches = [];
    for (key <- shared) {
        oldCopy = oldByKey[key];
        newCopy = newByKey[key];
        matches += copyMatch(key, oldCopy.hash, newCopy.hash, oldCopy.file, newCopy.file);
    }
    return matches;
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

str change(Version before, Version after) {
    matches = matchedCopies(before, after);
    return classifyChange(matches, matchable(before, after));
}

// Count-based evolution pattern; these spellings match OmniCCG's XML labels.
str evolution(Version before, Version after) {
    if (size(before.copies) == size(after.copies))
        return "Same";
    if (size(after.copies) > size(before.copies))
        return "Add";
    return "Subtract";
}

Transition analyzeTransition(Lineage l, int fromIndex) {
    before = l[fromIndex];
    after = l[fromIndex + 1];
    canMatch = matchable(before, after);
    
    if (!canMatch) {
        return
            transition(
                fromIndex,
                fromIndex + 1,
                before.nr,
                after.nr,
                before.commit,
                after.commit,
                false,
                "Relative file path is duplicated in a snapshot",
                [],
                [],
                [],
                "NotComparable",
                evolution(before, after),
                after.change,
                after.evolution
            );
    }
    oldByKey = copiesByKey(before.copies);
    newByKey = copiesByKey(after.copies);
    oldKeys = domain(oldByKey);
    newKeys = domain(newByKey);
    
    // Line 155
    shared = oldKeys & newKeys;
    matches = [];
    for (key <- shared) {
        oldCopy = oldByKey[key];
        newCopy = newByKey[key];
        matches += copyMatch(key, oldCopy.hash, newCopy.hash, oldCopy.file, newCopy.file);
    }
    list[str] addedCopyKeys = [key | key <- newKeys, key notin oldKeys];
    list[str] removedCopyKeys = [key | key <- oldKeys, key notin newKeys];
    
    return
        transition(
            fromIndex,
            fromIndex + 1,
            before.nr,
            // Line 170
            after.nr,
            before.commit,
            after.commit,
            true,
            "",
            matches,
            addedCopyKeys,
            removedCopyKeys,
            classifyChange(matches, true),
            evolution(before, after),
            after.change,
            after.evolution
        );
}

list[Transition] transitions(Lineage l) {
    if (size(l) < 2)
        return [];
    return [analyzeTransition(l, i) | i <- [0..size(l) - 2]];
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

loc writeReport(loc results, int lineages, list[map[str, value]] patterns) {
    map[str, value] report = ("results"  : results.path,
                              "lineages" : lineages,    
                              "patterns" : patterns,
                              "cloneDetails" : readCloneDetails(results));
    
    str json = replaceAll(asJSON(report), "\</", "\<\\/");
    loc page = results + "patterns.html";
    
    writeFile(page, replaceFirst(readFile(|cwd:///report.html|), "__DATA__", json));
    
    return page;
}

value readCloneDetails(loc results) {
    loc details = results + "clone_pairs.json";
    if (exists(details))
        return readJSON(#value, details);
    return (
        "available"       : false,
        "analyzedCommits" : 0,
        "pairCount"       : 0,
        "detectors"       : [],
        "commits"          : [],
        "copies"           : (),
        "snippets"         : ()
    );
}
