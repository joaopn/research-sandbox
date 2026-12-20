# The web: off (set by RS for this project)

Claude Code's own web search and page fetch are off in this project, for this session and every subagent (pi has none), and its agent is not connected to RS's search service, so there is no way to search the web or read a page here.

- **When the work needs the web,** say so to the user, leave that part open, and go on with the rest. The user connects the search service under Services → MCP, once it is turned on under Services → Search. Do not reach the web another way: no searching or page reading from the shell, and none through a subagent you define.
- Git, package installs and the services this project is set up to use are not the web in this sense: use them as always.
