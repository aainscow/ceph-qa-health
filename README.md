# ceph-qa-health

Is Ceph's teuthology testing getting more reliable or less? This repository answers that with a
page of charts, rebuilt every day by a GitHub Action and served by GitHub Pages. There is no
server to run and nothing to pay for.

Only official QA batches count: runs whose branch an issue in the tracker's QA project
(https://tracker.ceph.com/projects/ceph-qa) names in its "QA Runs" or "Git Branch" field, its
subject or its description. "QA Runs" alone is not enough: when a batch is rebuilt, the field is
overwritten with the new branch and the earlier one survives only in the subject or description.
The issue's "QA Release" field says which release the batch tests. The list is read from the
tracker each day into `data/qa-trackers.json`.

Runs with fewer than 100 jobs are left out, and so are reruns: a later run of the same branch
with under half the jobs of an earlier one, as when only the failed jobs are run again.

The page shows, for each population of runs (RADOS suite runs on main, with crimson-osd jobs
apart, on tentacle and on umbrella):

- **Jobs passing per run**, with the median of the last 7 runs.
- **What fails, run by run**: failed and dead jobs split by the problems seen in the most runs.
- **Which problems keep coming back**: one row per problem, one column per week, shaded by the
  share of that week's runs it hit. A row that fades out is a problem going away.
- **Did the fixes work?**: for each fix, how many runs hit the problem in the 6 weeks before it
  merged, and how many since.

## Where the data comes from

Everything is read from the public teuthology archive, https://qa-proxy.ceph.com/teuthology/:

- the run index, to find runs whose names match a population in `config.yaml`;
- each finished run's `scrape.log`, for its total number of jobs;
- each job's `summary.yaml`, for its status, description and failure reason.

The archive prunes the directories of passed jobs after a few weeks but keeps the failed ones,
so for older runs the pass count is the run's total minus its failed and dead jobs.
Fetched runs are kept in `data/runs/`, so each run is read once.

Failure reasons are reduced to a **signature** (host names, ids, hashes, times and numbers
taken out) so that the same problem matches across runs; see `collector/signature.py`.

### qa_triage labels (optional)

If the [qa_triage](https://github.com/ceph/ceph/pull/73070) library is available, jobs it has
triaged are labelled with their tracker, the label is carried over to other jobs with the same
signature when the signature points to one problem, and every qa_triage problem with a fix on
main is followed in the fixes table. In the Action this needs a read-only deploy key for the
qa_triage repository, stored as the `QA_TRIAGE_DEPLOY_KEY` secret; without it the page uses
signatures only.

## Caveats

- The runs are integration batches: some failures come from the pull requests under test. The
  problems that recur across many runs, which are the ones that make every batch red, stand out
  in the heatmap and the tables.
- A fix's "since" column counts runs dated after the merge; a batch built from an older branch
  can still show the problem for a few days.
- Signatures are heuristics. Two problems can share one, and one problem can appear under two.

## Running it locally

```
pip install pyyaml
python collector/collect.py              # fetch new finished runs into data/runs/
python collector/build.py [--qa-triage path/to/qa-triage/library]
python -m http.server -d site            # or open site/ with any static file server
```

## Configuration

`config.yaml` lists the populations (a regular expression on run names, a minimum number of
jobs and a start date) and the fixes to follow (a regular expression on the failure reason or
the job description, the tracker and the fixing pull request).
