# Lifecycle tests

Tests of project create, stop, start and update, run against a real RS. They
create and change real projects, so they never run against a Docker daemon
that holds anything else: one command stands up a throwaway Docker-in-Docker
environment, builds this tree's images inside it, starts RS there and runs the
tests inside it.

## Running

From the repository root:

    python3 tests/lifecycle/run.py

The run ends with pytest's counts and exits with pytest's status. To remove
the environment and everything it keeps between runs:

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
  image RS builds from, and each run downloads the Claude Code and reader
  bundles. Docker Hub limits anonymous pulls; a day of first runs on one
  address can hit it (`429 Too Many Requests`).

## What a run does

1. Builds the environment's image (`docker:29.5.3-dind` plus Python, pytest
   and a uid-1000 user named `research`, who runs RS inside as on a real host).
2. Replaces the container `rs-lifecycle-tests` with a fresh one on the two
   kept volumes, and waits for its Docker daemon.
3. Removes the containers, volumes and networks an earlier run left in that
   daemon, with Docker's own commands. Images stay: they are the build cache.
4. Copies the tree's files (tracked, plus new files git does not ignore) into
   the container, with a `.env` made from `.env.example` whose data folder
   (`RS_DATA`) is inside the container and whose cache folder (`RS_CACHE`) is
   the kept volume.
5. Runs `research.py start --rebuild`, `research.py agent pull` and
   `research.py reader pull` there, then `pytest tests/lifecycle` inside.
6. Prints how long each step took and pytest's counts, and stops the
   container. It stays, stopped, until the next run or `down`; `docker start
   rs-lifecycle-tests` and `docker exec -it rs-lifecycle-tests sh` give a look
   at what the run left.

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

| Run | Total | `start --rebuild` | `agent pull` | `reader pull` | tests |
|---|---|---|---|---|---|
| first run (empty volumes), before the tests | 19 min (1141 s) | 1011 s | 119 s | 8 s | none yet |
| later run (volumes kept), before the tests | 5.5 min (326 s) | 188 s | 125 s | 9 s | none yet |
| later run (volumes kept), with the tests | 8.5 min (511 s) | 17 s | 93 s | 12 s | 384 s |

In the tests' 6.5 minutes, the create of a project with its own Docker takes
about 65 s and the `lab` project's update with rebuild 53 s; every other step
takes 48 s or less.
