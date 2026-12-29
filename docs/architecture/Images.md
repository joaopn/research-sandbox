---
title: Images
parent: Architecture
nav_order: 12
---
# Images

Everything RS runs from its own code runs from a container image. RS builds them on the machine when it runs from a checkout, and downloads them when it was [installed without one](../user-guide/install-without-checkout.md). There are 18 of them. One file at the root of the repository, `rs-images.json`, lists them in build order, with the Dockerfile and the build folder of each.

The programs agents work with (Claude Code, pi, the editor, the Reader) are not in the images. RS [downloads them separately](../user-guide/after-updating.md) and gives them to each project. Shared services made by others, such as Gitea and Aldine, run from their makers' images and are not in this list either.

## The set

| Image | What runs from it | Built on |
|---|---|---|
| `rs-minimal-base` | RS's own helper containers, such as those that build the downloads | Miniconda |
| `rs-substrate-base` | Nothing; it adds the inner Docker for the next image | `rs-minimal-base` |
| `rs-sandbox-dind` | Projects with an inner Docker | `rs-substrate-base` |
| `rs-minimal` | Single-container projects | `rs-minimal-base` |
| `rs-ext-base` | Nothing; the base of the box images | Miniconda |
| `rs-sandbox-box` | [Boxes](Boxes.md) | `rs-ext-base` |
| `rs-sandbox-box-browser` | Boxes with a browser | `rs-sandbox-box` |
| `rs-research-viewer` | The [Research tab](Lab-workflow.md)'s page, and the readers of stopped lab projects | Miniconda |
| `rs-router` | The [router](Networking-and-egress.md) | Alpine Linux |
| `rs-mcpgw` | The [MCP gateway](MCP-servers.md) | Python on Alpine Linux |
| `rs-mcp-runner` | MCP servers RS runs from an npm or PyPI package | Python on Debian |
| `rs-webui` | The [web interface](Browser-and-broker.md) | Python on Debian |
| `rs-broker` | [RS's own container](Browser-and-broker.md): the `research` commands and the broker, with RS's code and what its images are built from inside | Python on Debian |
| `rs-search` | The [runner](Runner.md) | `rs-sandbox-dind` |
| `rs-search-agent` | The agent of a search or a security review | Python on Debian |
| `rs-search-browser` | The browser of a [search](Search.md) | Python on Debian |
| `rs-search-stealth` | The second browser of a search, for sites that turn the first away. The browser itself is not in the image: RS [downloads it](Search.md#the-browser-tiers) when it is switched on | Python on Debian |
| `rs-search-vpn` | The VPN exits of searches | Alpine Linux |

Each is tagged `latest`. The versions of the programs inside them come from `versions.env`: an image gets the versions its Dockerfile asks for, and no others.

## How a checkout builds them

| Step | Builds |
|---|---|
| `research start` | `rs-broker`, the web interface's, the project and box images, their bases and the Research viewer's, when missing. The router, the MCP gateway and `rs-mcp-runner` every time, which takes seconds when nothing changed. The five `rs-search` images too, when the runner is turned on |
| `research start --rebuild` | The same, with `rs-broker`, the web interface's, the project and box images, their bases and the viewer's built again |
| **Rebuild all** (Host → Software) | The project and box images, their bases, the viewer's, the MCP gateway's and `rs-mcp-runner` |
| `research webui start --rebuild` | `rs-webui` |
| **Turn on**, **Restart** or **Update** under Services → Runner | The five `rs-search` images |
| Adding, editing or updating an MCP server from a package | `rs-mcp-runner`, when missing |
| `research images build` | All 18, or the ones named |

`research images build` and the build of `rs-broker` read the checkout. Every other step runs in RS's own container and builds from the tree in its image, so a change of the checkout reaches an image only through `research start --rebuild`, which builds `rs-broker` first.

`research images build` only builds. It starts and restarts nothing, and it needs no `.env` and no data folder, so it runs on a fresh clone with only Docker and Python. `research images list` prints the set. An image built on another one of the set needs that one on the machine: name both, or build all. After it builds `rs-broker`, the next `research start` restarts RS's own container. The images a start builds every time (the table above) are built from the tree in `rs-broker`, so one of them built alone from a changed checkout is replaced: build `rs-broker` too. A changed router gets a new container at that start, which cuts the open connections of running projects once.

It uses the versions the repository ships. A version you changed on this installation with **Refresh** (Host → Software) is used by all the other steps in the table and not by this command. To build with your own versions, use `research start --rebuild`.

## How an install without a checkout gets them

A published `rs-broker` image carries its version and the registry its set is in. That RS downloads images and does not build them:

| Step | Downloads |
|---|---|
| A start after the version changed, the first start included | All 18 |
| Any other start | The ones that are missing |
| **Turn on**, **Restart** or **Update** under Services → Runner | The five `rs-search` images, when missing |

A download that fails ends the start with an error that names the image. Nothing is built in its place.

A build that is asked for still runs, from the tree in the `rs-broker` image: `research start --rebuild`, `research images build`, **Rebuild all**, and `rs-mcp-runner` for an MCP server from a package. Its images stay until the version changes. A version you changed with **Refresh** reaches an image only through `research start --rebuild` or **Rebuild all**.

Host → Software shows the version, or that RS was built from a checkout.

## Publishing the set

Pushing a version tag (a tag starting with `v`) to the RS repository on GitHub makes GitHub build all 18 images and upload them to its container registry. Each is named `ghcr.io/<owner>/<image name>:<tag>`. The `rs-broker` image is given the tag and `ghcr.io/<owner>`, so that an RS started from it downloads the rest.

| Tag | Uploads | `latest` |
|---|---|---|
| A release, such as `v0.11.0` | All 18 under the tag | Moves to this version |
| Any other, such as `v0.11.0-rc1` | All 18 under the tag | Stays where it is |

A version that is already published is never replaced: the run stops before it builds. A run that was cut off can leave some images uploaded, and running it again is refused too. Push the next tag, or delete those versions in the packages' settings on GitHub and run it again.

GitHub may keep a new package private. Make it public once, by hand, in the package's settings on GitHub.

## Design decisions

**One file names the set.** RS's own builds and `research images build` read the same list, so an image has one Dockerfile and one build rule whichever step builds it. An image RS needs that the file does not list is an error, and so is a damaged file. The router is built by Docker Compose, whose own file names its folder as well: moving it means changing both files.

**One version for the whole set.** The images are made from one checkout and belong together; RS does not track a version for each. An image built from a checkout carries no version number; a published one has the tag it was built from.

**A checkout always builds its images.** It never takes a ready-made copy of them from the internet, so what runs is what the checkout says, changes you made included. The cost is the first build, which takes about 15 to 20 minutes for all 18.

**Without a checkout, every image is downloaded.** All 18 come from one build, so the machine needs no build and what runs is what was published. The cost is that an image which cannot be downloaded stops the start.

**GitHub builds the published set, at a version tag.** The maintainer builds and uploads nothing from their own machine. RS stores no registry credential: the run signs in with the token GitHub gives it.

**A published version is not replaced.** A tag names one build for everyone who pulled it. The cost is that a cut-off run needs a new tag, or a clean-up by hand.

**amd64 only for now.** The images are built and tested on 64-bit Intel and AMD machines. Other processors are not supported yet.

**No agent and no editor inside an image.** They change far more often than the images do. As separate downloads they can be renewed in one step, without building an image. The cost is that a new installation fetches them before its first project.

**No stealth browser inside an image either.** With its fonts it was two thirds of the largest image, and only searches that use it need it. It is downloaded when the operator [switches it on](Search.md#the-browser-tiers), so the images carry neither the browser nor its fonts.
