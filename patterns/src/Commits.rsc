module Commits

// The analysed commits, from commits.tsv (written by clone_evo.py), and which of
// them are large: they change so many files at once (a reformat, a rename, a
// move) that a joint change there says little about how the clones are kept.
import IO;
import List;
import String;
import util::Math;

data CommitInfo = commitInfo(int nr, str commit, str date, int javaFiles, int changedFiles);

// Hindle, German and Holt (MSR 2008) studied "the 1% commits that contained
// the largest number of files". Too few commits give no meaningful 1%.
public int LARGE_SHARE_PERCENT = 1;
public int LARGE_MIN_FILES = 10;
public int LARGE_MIN_COMMITS = 100;

list[CommitInfo] readCommits(loc results) {
    if (!exists(results + "commits.tsv"))
        throw "No commits.tsv in <results.path>: these results are from an older version. Run OmniCCG again (run.sh without --patterns-only).";
    return [commitInfo(toInt(f[0]), f[1], f[2], toInt(f[3]), toInt(f[4]))
           | line <- tail(readFileLines(results + "commits.tsv")), line != "", f := split("\t", line)];
}

// The first analysed commit of each year, as (number, year), for the report's time axis.
lrel[int nr, str year] yearStarts(list[CommitInfo] commits)
    = [<commits[i].nr, commits[i].date[..4]> | i <- [0..size(commits)], commits[i].date != "",
                                               i == 0 ? true : commits[i - 1].date[..4] != commits[i].date[..4]];

set[str] largeCommits(list[CommitInfo] commits) {
    int n = size(commits) * LARGE_SHARE_PERCENT / 100;
    if (size(commits) < LARGE_MIN_COMMITS || n == 0)
        return {};
    int threshold = reverse(sort([c.changedFiles | c <- commits]))[n - 1];
    return {c.commit | c <- commits, c.changedFiles >= max(threshold, LARGE_MIN_FILES)};
}
