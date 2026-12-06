// Open-loop load with k6, an established load-testing tool (revision 4).
//
// The fourth review asked how far the results depend on our own open-loop
// generator (workloads/openloop.py). This script sends the same schedule with
// k6's ramping-arrival-rate executor, which starts iterations at the given
// rate whether or not earlier ones have finished. The schedule comes from
// workloads/shapes.py: experiment/run_experiments.py writes one target rate
// per second to SCHEDULE (JSON list), so all three generators use one source.
// The request is the same as in the other generators: GET <ENDPOINT> with
// "Connection: close" (and no connection reuse), 10 s timeout, the worker
// URLs used in turn.
//
// One line per request goes to stdout:
//   REQ,<start ms since epoch>,<latency ms>,<status>,<error code>
// where the latency is the wall time from just before the request to just
// after the response, including connection set-up, as in the other
// generators. The runner turns these lines into requests.csv.
//
// Environment: SCHEDULE, TARGET_HOST (comma-separated URLs), ENDPOINT,
// MAX_VUS (default 3000, more than the peak rate times the timeout).

import http from 'k6/http';
import exec from 'k6/execution';
import { SharedArray } from 'k6/data';

// One copy of the schedule shared by all VUs (saves memory with thousands of VUs).
const rates = new SharedArray('rates', () => JSON.parse(open(__ENV.SCHEDULE)));
const targets = __ENV.TARGET_HOST.split(',').map((u) => u.trim()).filter((u) => u);
const endpoint = __ENV.ENDPOINT || '/work';
const maxVUs = parseInt(__ENV.MAX_VUS || '3000', 10);
// VUs created before the run: k6 adds further VUs too slowly for a step
// from 45 to 270 requests per second (the pilot dropped 2.4% of the
// iterations with 400 pre-allocated), so most are created in advance.
const preVUs = parseInt(__ENV.PREALLOC_VUS || '2200', 10);

// One 1 s stage per second towards the next second's rate; k6 interpolates
// linearly within a stage, so a step change (a burst) is spread over 1 s.
const stages = [];
for (let s = 0; s < rates.length; s++) {
  const next = s + 1 < rates.length ? rates[s + 1] : rates[s];
  stages.push({ duration: '1s', target: next });
}

export const options = {
  scenarios: {
    schedule: {
      executor: 'ramping-arrival-rate',
      startRate: rates[0],
      timeUnit: '1s',
      preAllocatedVUs: Math.min(maxVUs, preVUs),
      maxVUs: maxVUs,
      stages: stages,
      gracefulStop: '10s',
    },
  },
  noConnectionReuse: true,
  discardResponseBodies: true,
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'max'],
};

export default function () {
  const i = exec.scenario.iterationInTest;
  if (i === 0) {
    // Start of the schedule (ms since epoch), written to requests.csv.start.
    console.log(`START,${exec.scenario.startTime}`);
  }
  const url = targets[i % targets.length] + endpoint;
  const t0 = Date.now();
  const res = http.get(url, { headers: { Connection: 'close' }, timeout: '10s' });
  const t1 = Date.now();
  console.log(`REQ,${t0},${t1 - t0},${res.status},${res.error_code || 0}`);
}
