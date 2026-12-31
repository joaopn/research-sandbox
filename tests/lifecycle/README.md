# Lifecycle tests

Tests of project create, stop, start and update, and of the session that opens
a project's tabs in the web interface, run against a real RS. They create and
change real projects, so they never run against a Docker daemon that holds
anything else: one command stands up a throwaway Docker-in-Docker environment,
builds this tree's images inside it, starts RS there and runs the tests inside
it.

## Running

From the repository root:

    python3 tests/lifecycle/run.py

The run ends with pytest's counts and exits with pytest's status. It creates
one project of each type (`sandbox`, `sandbox-dind`, `lab`), without the
editor, and two small `sandbox` projects for the tab session's tests. Two
options change that:

- `--editor` creates the project of each type with the editor. Use it for a
  change that pertains to the editor: its deploy script, its download, the
  switch that turns it on and off, its tab.
- `--only PART` runs the tests of one project type (`sandbox`, `sandbox-dind`
  or `lab`), or the tab session's (`tab-session`).

A run does not pull the agent download: `research.py start --rebuild` fetches
it when it is absent and renews it when it is out of date. A change to the
code that builds the agent download runs `research agent pull` itself.

To remove the environment and everything it keeps between runs:

    python3 tests/lifecycle/run.py down

Running `pytest tests/lifecycle` directly stops at once with a message: the
tests refuse every Docker daemon except the environment's own, which carries
the label `research-sandbox.lifecycle-tests=daemon`.

## What it needs

- Python 3 and git on the machine you run it from (the runner uses Python's
  standard library only).
- A Docker daemon that allows privileged containers (`docker run
  --privileged`). The environment's inner daemon runs with `runc`; projects
  inside it run in RS's privileged mode.
- Network access: the first run pulls `docker:29.5.3-dind` and every base
  image RS builds from and downloads the Claude Code and editor bundles, and
  each run downloads the reader bundle. Docker Hub limits anonymous pulls; a
  day of first runs on one address can hit it (`429 Too Many Requests`).

## What a run does

1. Builds the environment's image (`docker:29.5.3-dind` plus Python, pytest
   and a uid-1000 user named `research`, who runs RS inside as on a real host).
2. Replaces the container `rs-lifecycle-tests` with a fresh one on the two
   kept volumes, and waits for its Docker daemon.
3. Removes the containers (RS's own, `rs-broker`, first), volumes and networks
   an earlier run left in that daemon, with Docker's own commands. Images
   stay: they are the build cache.
4. Copies the tree's files (tracked, plus new files git does not ignore) into
   the container, with a `.env` made from `.env.example` whose data folder
   (`RS_DATA`) is inside the container. The kept volume is mounted at the
   cache folder's default place, `cache/` in the data folder.
5. Runs `research.py start --rebuild` there, which brings up RS's own container
   and, from it, the router and the web UI; their ports are published inside
   the environment only. Then runs `research.py reader pull`, then
   `pytest tests/lifecycle` inside (one part of it with `--only`).
6. Prints how long each step took and pytest's counts, and stops RS's own
   container, then the environment's. It stays, stopped, until the next run or
   `down`; `docker start rs-lifecycle-tests` and `docker exec -it
   rs-lifecycle-tests sh` give a look at what the run left.

Only one run (or `down`) at a time: a second one refuses while the first holds
the lock file `rs-lifecycle-tests.lock` in the system's temporary folder.

## What it creates on your Docker daemon

| Name | What | Kept between runs |
|---|---|---|
| `rs-lifecycle-tests` | the environment's container (privileged) | replaced at each run |
| `rs-lifecycle-tests-docker` | volume: the inner daemon's store (images, build cache) | yes |
| `rs-lifecycle-tests-rs-home` | volume: RS's cache folder inside (agent, editor and reader downloads) | yes |
| `rs-lifecycle-tests:29.5.3` | the environment's image | yes (`docker image rm` it by hand) |

The container and both volumes carry the label
`research-sandbox.lifecycle-tests=environment`; a run or `down` refuses to
touch an object of one of these names without it. Nothing else on your daemon
is touched, and no file or folder is ever deleted.

The inner daemon has its own address pools, so it never overlaps the networks
RS creates or the machine's own: its `docker0` is `10.221.0.1/16` and the
networks it creates come from `10.220.0.0/16`.

## How long it takes

Measured on the development machine (24 cores, Docker 29.5.3):

| Run | Total | `start --rebuild` | `reader pull` | tests |
|---|---|---|---|---|
| first run (empty volumes), before the tests; the agent download, then a step of its own, took 119 s of the total | 19 min (1141 s) | 1011 s | 8 s | none yet |
| later run (volumes kept), with the tests | 4.5 min (272 s) | 25 s | 27 s | 169 s |
| later run (volumes kept), `--only sandbox` | 70 s | 24 s | 30 s | 12 s |

In the tests' 3 minutes, the create of a project with its own Docker takes
about 40 s and its update with rebuild about 25 s; every other step takes 22 s
or less.
