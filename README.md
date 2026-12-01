# Errands

The chat tools a deployment can mount: the portal's chat, a course, a research chat, the testbench.  Each errand is a service on the box with its MCP tools, the prompt sections for a mode that carries them, and what it sends out of the building.  Each deployment turns on the errands it wants, and the tools within each.  (xram's ruling, 2026-12-01.  The testbench was where these were built; it now mounts them like any other deployment.)

| Errand | Tools | Service | What leaves the building |
|---|---|---|---|
| **web** ([web/](web/README.md)) | `web_search`, `read_page`, `weather` | `errands-web`, `errands-web-egress`, `errands-searxng` | search words to public engines, from the box's address and no name; the pages a person's own search returned, fetched through the egress proxy; a ZIP area's rough location to the National Weather Service (and with a key, a town's name to OpenWeather) |
| **compute** ([compute/](compute/README.md)) | `run_python` | `errands-compute`, and `errands-scripts` for the program store | nothing: the sandbox has no route out.  With the store on, each program is kept 7 days for the person it ran for |
| **images** | next | | |
| **the prompt refiner** | next | | |

## On a box

1. Clone it beside the platform: `git clone <the errands repository> errands`.  The compose file's paths are `./errands/...`, resolved from the platform's directory.
2. In the box's `site/compose.yml`, include it the way the other modules are:

   ```yaml
   include:
     - path: ./errands/compose.yml
       project_directory: .
   ```

3. `env.snippet` into the box's `.env`, and the profiles of the errands some deployment mounts into `COMPOSE_PROFILES`: `errands-web`, `errands-compute`, `errands-scripts`.
4. `docker compose up -d`, then each service's `/health`.

An errand nobody mounts needs no profile.  A deployment that mounts one that isn't running starts without it (its `depends_on` says `required: false`), and its mode stays off.

## Mounting an errand

A deployment mounts an errand in its own compose and its own render.  Nothing in this repository names a deployment.

- **The network.**  Each errand's network is internal (`errands-web`, `errands-compute`).  The deployment's compose declares the same network, `internal: true`, and puts its chat on it, so the chat can reach the service and the service can reach nothing it didn't already.  Declaring it in both files is how compose's `include` merges one network; it must match.
- **The URL.**  `http://errands-web:8080/mcp`, `http://errands-compute:8080/mcp`.  No trailing slash: the server answers one with a 307 that LibreChat won't follow.  The host goes in `mcpSettings.allowedDomains` and `host:port` in `allowedAddresses`.
- **Which tools.**  `X-Errands-Tools: web_search,read_page` in the server's `headers` offers those and refuses the rest: a box with search and no weather.  Unset, all of the errand's tools.  This is a choice, not a wall: anything on the network could name any tool.  A tool a box must never run is one the box doesn't configure (`weather` outside the US without `ERRANDS_OPENWEATHER_KEY`).
- **Who's asking.**  `X-User-Email: "{{LIBRECHAT_USER_EMAIL}}"`, filled by the chat, never the model.  `web` always needs it: a result's id opens only for the person whose search returned it.  `compute` gets it only when the deployment keeps programs for the hub.
- **The prompt.**  `prompts/` holds each errand's sections, for the deployment's render to read: `search.txt` (a search mode's whole prompt), `compute.txt` (a maths-and-graphs mode's), `run-python.txt` (run_python's sections, where a prompt says `[RUN_PYTHON]`), and `with-python.txt` (the lead-in when a mode that isn't about maths carries run_python too).  They take the kit's placeholders (`[ASSISTANT_NAME]`, `[INSTITUTION_NAME]`, `[WHERE_THE_PROGRAM_RUNS]`), which the render fills.
- **The notice.**  The table above is what the deployment's privacy notice has to say, in its own words.
- **The edge.**  A deployment whose chat mounts `web` needs the edge's image wall (`no_remote_images`) on its host first: a page the model reads can ask for an image whose address carries the conversation out.

The testbench is the worked example: its `compose.yml` and `render.js` mount both errands.  A course or the portal chat would mount one the same way, through the registrar's render or the box's `site/`; that isn't built yet.

## Tests

With no network: `python -m pytest web/tests compute/tests`.  The compute tests run real workers, so they need Landlock at ABI 6 too.
