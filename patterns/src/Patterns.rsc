module Patterns

import IO;
import List;
import String;
import Genealogy;
import LatePropagation;
import Boilerplate;

int main(list[str] args) {
    if (size(args) != 1) {
        println("usage: Patterns RESULTS_FOLDER  (the folder with ccg_data.xml)");
        return 2;
    }
    loc results = |file:///| + args[0];
    lineages = readLineages(results + "ccg_data.xml");
    
    lateCount = size([f | l <- lineages, f <- latePropagation(l)]);
    boiler = [l | l <- lineages, isBoilerplate(l)];
    
    println("Late propagation findings:");
    println(lateCount);
    for (l <- lineages) {
        for (f <- latePropagation(l)) {
            laggingText = intercalate(", ", f.laggingFiles);
            divergedVersion = l[f.diverged];
            propagatedVersion = l[f.propagated];
            
            println("Lagging copies:");
            println(laggingText);
            println("Diverged at version:");
            println(divergedVersion.nr);
            println(divergedVersion.commit);
            println("Propagated at version:");
            println(propagatedVersion.nr);
            println(propagatedVersion.commit);
            println("Exact-hash convergence:");
            println(f.converged);
        }
    }
    
    println("Boiler-plating candidates:");
    println(size(boiler));
    for (l <- boiler) {
        lastVersion = l[size(l) - 1];
        println(files(lastVersion));
        println("Consistent transitions:");
        println(changedTogether(l));
    }
    
    page
        = writeReport(
              results,
              size(lineages),
              [
                  (
                  "id"       : "late-propagation",                      
                  "name"     : "Late propagation",                      
                  "findings" : [(
                                "versions"     : lineageJson(l),    
                                "transitions"  : transitionsJson(l),
                                "diverged"     : f.diverged,        
                                "propagated"   : f.propagated,      
                                "converged"    : f.converged,       
                                "laggingFiles" : f.laggingFiles     
                                )
                               | l <- lineages, f <- latePropagation(l)]
                  ),
                  (
                  "id"       : "boilerplate",                                      
                  "name"     : "Boiler-plating candidates",                        
                  "findings" : [("versions"    : lineageJson(l),   
                                 "transitions" : transitionsJson(l)) | l <- boiler]
                  )
              ]
          );
    
    println("Clone lineages:");
    println(size(lineages));
    println("Report:");
    println(page.path);
    return 0;
}