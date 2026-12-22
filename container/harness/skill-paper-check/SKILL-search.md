
## In this project: no bibliography lookup

This project blocks its agents' own web access: the web goes through RS's search service only. This replaces step 2 above and what the later steps say of its result:

- **Step 2:** skip it. Do not run `bibpass.py`, and do not look the bibliography entries up another way, the shell (`curl` and the scholarly indexes included) neither.
- **Step 4:** a helper's brief has no result of the bibliography pass; say there that the entry was not looked up. The helpers check each cited source through the search service. When you are not connected to it (you have no `search_submit` tool), tell the user once, under Claude Code and pi alike, that the helpers have no web: they judge from the copies already in their folders and mark the rest as not checkable. This replaces what step 4 says of helpers without the search service.
- **Step 7:** say also that the bibliography entries were not looked up, because this project's web access goes through the search service only.
