const minCommits = 200;
const maxRetryAttempts = 20;

function parseBody(body, label) {
  if (typeof body === "string") {
    try {
      return JSON.parse(body);
    } catch (error) {
      throw new Error(`${label}: response body was not valid JSON.`);
    }
  }

  return body;
}

function getHeader(headers, name) {
  const key = Object.keys(headers || {}).find(function (headerName) {
    return headerName.toLowerCase() === name.toLowerCase();
  });

  return key ? String(headers[key]) : "";
}

function preview(value) {
  if (value === undefined) {
    return "<undefined>";
  }

  if (typeof value === "string") {
    return value.slice(0, 500);
  }

  try {
    return JSON.stringify(value).slice(0, 500);
  } catch (error) {
    return String(value);
  }
}

function getResponsePayload(response, label) {
  const rawBody =
    response && response.body !== undefined
      ? response.body
      : response && response.data !== undefined
        ? response.data
        : undefined;

  if (rawBody === undefined) {
    const responseKeys =
      response && typeof response === "object"
        ? Object.keys(response).join(", ")
        : "<not an object>";

    throw new Error(
      `${label}: response payload is undefined; ` +
      `HTTP status=${response && response.status}; ` +
      `response keys=[${responseKeys}]; ` +
      `content-type=${getHeader(response && response.headers, "content-type") || "<missing>"}; ` +
      `content-length=${getHeader(response && response.headers, "content-length") || "<missing>"}; ` +
      `GitHub request id=${getHeader(response && response.headers, "x-github-request-id") || "<missing>"}; ` +
      `body=${preview(response && response.body)}; ` +
      `data=${preview(response && response.data)}`
    );
  }

  return parseBody(rawBody, label);
}

function responseBodyText(response) {
  const rawBody =
    response && response.body !== undefined
      ? response.body
      : response && response.data !== undefined
        ? response.data
        : undefined;

  return typeof rawBody === "string" ? rawBody : preview(rawBody);
}

function isRateLimitError(error) {
  const status = Number(
    error && (error.status || (error.response && error.response.status))
  );
  const headers =
    error && error.headers
      ? error.headers
      : error && error.response
        ? error.response.headers
        : {};
  const remaining = getHeader(headers, "x-ratelimit-remaining");
  const text = String(error && error.message ? error.message : error);

  return (
    status === 429 ||
    (status === 403 && remaining === "0") ||
    /rate limit|secondary rate limit|abuse detection/i.test(text)
  );
}

function rateLimitDelayMs(error, attempt) {
  const headers =
    error && error.headers
      ? error.headers
      : error && error.response
        ? error.response.headers
        : {};

  const retryAfter = Number(getHeader(headers, "retry-after"));
  if (Number.isFinite(retryAfter) && retryAfter > 0) {
    return retryAfter * 1000 + 1000;
  }

  const resetSeconds = Number(getHeader(headers, "x-ratelimit-reset"));
  if (Number.isFinite(resetSeconds) && resetSeconds > 0) {
    const untilResetMs = resetSeconds * 1000 - Date.now();
    if (untilResetMs > 0) {
      return untilResetMs + 1000;
    }
  }

  // Secondary limits often do not provide a reset time. Wait at least a minute.
  return Math.max(60000, attempt * 10000);
}

const rawToken = bru.getEnvVar("github_token");
const token = typeof rawToken === "string"
  ? rawToken.trim().replace(/^Bearer\s+/i, "")
  : "";

if (!token) {
  throw new Error("github_token is empty or unavailable.");
}

const requestHeaders = {
  Accept: "application/vnd.github+json",
  "X-GitHub-Api-Version": "2022-11-28",
  Authorization: `Bearer ${token}`
};

async function sendWithRetry(request, label) {
  for (let attempt = 1; attempt <= maxRetryAttempts; attempt++) {
    try {
      const response = await bru.sendRequest(request);
      const status = Number(response && response.status);

      if (status >= 400) {
        const bodyText = responseBodyText(response);
        const httpError = new Error(
          `GitHub returned HTTP ${status}: ${bodyText}`
        );
        httpError.status = status;
        httpError.headers = response.headers || {};
        throw httpError;
      }

      return response;
    } catch (error) {
      const message = String(
        error && error.message ? error.message : error
      );
      const status = Number(
        error && (error.status || (error.response && error.response.status))
      );

      const isConnectionError =
        /ECONNRESET|ECONNREFUSED|ETIMEDOUT|EAI_AGAIN|socket hang up/i
          .test(message);
      const isServerError = status >= 500 && status <= 599;
      const rateLimited = isRateLimitError(error);
      const retryable = isConnectionError || isServerError || rateLimited;

      if (!retryable || attempt === maxRetryAttempts) {
        throw new Error(`${label}, attempt ${attempt}: ${message}`);
      }

      const delayMs = rateLimited
        ? rateLimitDelayMs(error, attempt)
        : 1000 * attempt;

      console.log(
        `${label}: temporary ${rateLimited ? "rate-limit" : "request"} error ` +
        `on attempt ${attempt}; retrying in ${Math.ceil(delayMs / 1000)} seconds.`
      );

      await bru.sleep(delayMs);
    }
  }

  throw new Error(`${label}: request failed after all retry attempts.`);
}

function expandPartitionLabel(label) {
  if (typeof label !== "string") {
    throw new Error(`Partition label must be a string: ${JSON.stringify(label)}`);
  }

  const yearMatch = label.match(/^(\d{4})$/);
  if (yearMatch) {
    return {
      label: label,
      from: `${yearMatch[1]}-01-01`,
      to: `${yearMatch[1]}-12-31`
    };
  }

  const monthMatch = label.match(/^(\d{4})-(\d{2})$/);
  if (monthMatch) {
    const year = Number(monthMatch[1]);
    const month = Number(monthMatch[2]);

    if (month < 1 || month > 12) {
      throw new Error(`Invalid month in partition label: ${label}`);
    }

    const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
    return {
      label: label,
      from: `${monthMatch[1]}-${monthMatch[2]}-01`,
      to: `${monthMatch[1]}-${monthMatch[2]}-${String(lastDay).padStart(2, "0")}`
    };
  }

  throw new Error(
    `Invalid partition label "${label}". Use YYYY for a year or YYYY-MM for a month.`
  );
}

const rawPartitions = bru.getEnvVar("date_partitions");
let partitionLabels;

if (Array.isArray(rawPartitions)) {
  partitionLabels = rawPartitions;
} else if (typeof rawPartitions === "string") {
  try {
    partitionLabels = JSON.parse(rawPartitions);
  } catch (error) {
    throw new Error("date_partitions must contain a JSON array of labels.");
  }
} else {
  throw new Error("date_partitions is empty or is not a JSON array.");
}

if (!Array.isArray(partitionLabels) || partitionLabels.length === 0) {
  throw new Error("date_partitions must be a non-empty JSON array.");
}

const partitions = partitionLabels.map(function (label) {
  return expandPartitionLabel(label);
});
const sortedPartitions = partitions.slice().sort(function (a, b) {
  return a.from.localeCompare(b.from);
});

for (let i = 1; i < sortedPartitions.length; i++) {
  if (sortedPartitions[i].from <= sortedPartitions[i - 1].to) {
    throw new Error(
      `Date partitions overlap: ${sortedPartitions[i - 1].label} and ` +
      `${sortedPartitions[i].label}. Use non-overlapping ranges.`
    );
  }
}

async function fetchSearchPage(createdFrom, createdTo, page) {
  const searchQuery = [
    "language:Java",
    `created:${createdFrom}..${createdTo}`,
    "pushed:>=2023-01-01",
    "stars:>=20",
    "size:>=10240",
    "fork:false",
    "archived:false"
  ].join(" ");

  const searchUrl =
    "https://api.github.com/search/repositories" +
    `?q=${encodeURIComponent(searchQuery)}` +
    "&sort=updated&order=desc&per_page=100" +
    `&page=${page}`;

  const response = await sendWithRetry(
    {
      method: "GET",
      url: searchUrl,
      headers: requestHeaders
    },
    `Repository search page ${page} for ${createdFrom}..${createdTo}`
  );

  const body = getResponsePayload(response, `Repository search page ${page}`);

  if (!body || !Array.isArray(body.items)) {
    throw new Error(
      `Repository search page ${page} for ${createdFrom}..${createdTo} ` +
      "does not contain an items array."
    );
  }

  if (body.incomplete_results === true) {
    throw new Error(
      `GitHub marked search results incomplete for ${createdFrom}..${createdTo}. ` +
      "Use smaller date partitions and rerun."
    );
  }

  return body;
}

const windows = [
  {
    key: "commits_2017_2019",
    since: "2016-01-01T00:00:00Z",
    until: "2019-12-31T23:59:59Z"
  },
  {
    key: "commits_2020_2023",
    since: "2020-01-01T00:00:00Z",
    until: "2023-12-31T23:59:59Z"
  }
];

async function countCommits(repo, window) {
  const label = `${repo.full_name} (${window.key})`;

  const commitsUrl =
    `https://api.github.com/repos/${repo.full_name}/commits` +
    `?since=${encodeURIComponent(window.since)}` +
    `&until=${encodeURIComponent(window.until)}` +
    "&per_page=1";

  const response = await sendWithRetry(
    {
      method: "GET",
      url: commitsUrl,
      headers: requestHeaders
    },
    label
  );

  const commits = getResponsePayload(response, label);

  if (!Array.isArray(commits)) {
    throw new Error(
      `${label}: expected a commits array; ` +
      `HTTP status=${response && response.status}; ` +
      `content-type=${getHeader(response && response.headers, "content-type") || "<missing>"}; ` +
      `content-length=${getHeader(response && response.headers, "content-length") || "<missing>"}; ` +
      `GitHub request id=${getHeader(response && response.headers, "x-github-request-id") || "<missing>"}; ` +
      `response=${preview(commits)}`
    );
  }

  let count = commits.length;
  const link = getHeader(response && response.headers, "link");
  const lastLink = link.match(/<([^>]+)>;\s*rel="?last"?/i);

  if (lastLink) {
    const pageMatch = lastLink[1].match(/[?&]page=(\d+)/i);
    if (!pageMatch) {
      throw new Error(`${label}: could not read the last page number.`);
    }
    count = Number(pageMatch[1]);
  } else if (/rel="?next"?/i.test(link)) {
    throw new Error(
      `${label}: more pages exist, but GitHub did not provide a last-page link.`
    );
  }

  return count;
}

function makePartitionKeys(createdFrom, createdTo) {
  const partitionTag = `${createdFrom}_${createdTo}`.replace(/-/g, "");
  return {
    filteredKey: `filtered_repos_${partitionTag}`,
    failedKey: `failed_repo_checks_${partitionTag}`
  };
}

const partitionErrors = [];
bru.setEnvVar("partition_errors", JSON.stringify(partitionErrors));

async function processPartition(partition) {
  const createdFrom = partition.from;
  const createdTo = partition.to;
  const keys = makePartitionKeys(createdFrom, createdTo);
  const filteredKey = keys.filteredKey;
  const failedKey = keys.failedKey;

  const filtered = [];
  const failedChecks = [];
  let belowFirstWindow = 0;
  let belowSecondWindow = 0;

  function saveProgress() {
    bru.setEnvVar(filteredKey, JSON.stringify(filtered));
    bru.setEnvVar(failedKey, JSON.stringify(failedChecks));
  }

  saveProgress();
  console.log(`Starting partition ${createdFrom}..${createdTo}.`);

  const search = await fetchSearchPage(createdFrom, createdTo, 1);
  const totalCount = Number(search.total_count);

  if (!Number.isFinite(totalCount)) {
    throw new Error(
      `Could not read total_count for ${createdFrom}..${createdTo}.`
    );
  }

  if (totalCount > 1000) {
    throw new Error(
      `Partition ${createdFrom}..${createdTo} has ${totalCount} search results, ` +
      "exceeding GitHub's 1,000-result search limit. Split this partition further."
    );
  }

  const repositories = [];
  const seenRepositories = {};

  function addRepositories(items) {
    for (const repo of items) {
      if (repo && repo.full_name && !seenRepositories[repo.full_name]) {
        seenRepositories[repo.full_name] = true;
        repositories.push(repo);
      }
    }
  }

  addRepositories(search.items);

  const pageCount = Math.ceil(totalCount / 100);
  for (let page = 2; page <= pageCount; page++) {
    const pageBody = await fetchSearchPage(createdFrom, createdTo, page);
    addRepositories(pageBody.items);
  }

  if (repositories.length !== totalCount) {
    throw new Error(
      `Expected ${totalCount} unique repositories for ${createdFrom}..${createdTo} ` +
      `but fetched ${repositories.length}. Search results may have changed during ` +
      "pagination; rerun this partition."
    );
  }

  console.log(
    `Fetched ${repositories.length} repositories for ${createdFrom}..${createdTo}.`
  );

  for (let i = 0; i < repositories.length; i++) {
    const repo = repositories[i];
    const counts = {};
    let currentWindow = "unknown";

    try {
      for (const window of windows) {
        currentWindow = window.key;
        const count = await countCommits(repo, window);
        counts[window.key] = count;

        if (count < minCommits) {
          if (window.key === windows[0].key) {
            belowFirstWindow++;
          } else {
            belowSecondWindow++;
          }
          break;
        }
      }

      const meetsBothThresholds = windows.every(function (window) {
        return (
          counts[window.key] !== undefined &&
          counts[window.key] >= minCommits
        );
      });

      if (meetsBothThresholds) {
        filtered.push({
          full_name: repo.full_name,
          html_url: repo.html_url,
          ...counts
        });
      }
    } catch (error) {
      const message = String(
        error && error.message ? error.message : error
      );

      failedChecks.push({
        full_name: repo.full_name,
        window: currentWindow,
        error: message,
        counts_so_far: counts
      });

      saveProgress();

      if (isRateLimitError(error)) {
        throw new Error(
          `Rate limit could not be cleared while checking ${repo.full_name}. ` +
          `Progress is saved in "${filteredKey}" and "${failedKey}". ${message}`
        );
      }
    }

    saveProgress();

    console.log(
      `Processed ${i + 1}/${repositories.length}: ${repo.full_name}; ` +
      `matches=${filtered.length}; failed checks=${failedChecks.length}`
    );
  }

  console.log(`Filtered repositories for ${createdFrom}..${createdTo}:`);
  console.log(JSON.stringify(filtered, null, 2));
  console.log(`Failed checks for ${createdFrom}..${createdTo}:`);
  console.log(JSON.stringify(failedChecks, null, 2));
  console.log(
    `Partition ${createdFrom}..${createdTo}: ` +
    `below threshold in 2017–2019=${belowFirstWindow}; ` +
    `below threshold in 2020–2023=${belowSecondWindow}; ` +
    `matched both=${filtered.length}; failed checks=${failedChecks.length}.`
  );
  console.log(`Results saved in Bruno as "${filteredKey}".`);
  console.log(`Failures saved in Bruno as "${failedKey}".`);
}

for (const partition of partitions) {
  try {
    await processPartition(partition);
  } catch (error) {
    const message = String(
      error && error.message ? error.message : error
    );

    partitionErrors.push({
      label: partition.label,
      from: partition.from,
      to: partition.to,
      error: message
    });
    bru.setEnvVar("partition_errors", JSON.stringify(partitionErrors));

    console.log(
      `Partition ${partition.label} (${partition.from}..${partition.to}) failed: ${message}`
    );

    // Stop rather than silently continue if GitHub is still rate-limiting.
    if (isRateLimitError(error)) {
      throw error;
    }
  }
}

console.log("All configured date partitions have been processed.");
console.log("Partition errors:");
console.log(JSON.stringify(partitionErrors, null, 2));
console.log("Partition error details are saved in Bruno as \"partition_errors\".");