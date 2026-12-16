# 0003 One engine; a run is a process that writes files; web page and agents read them

Status: Proposed
Date: 2026-12-16

## Context
People want a UI to pick screens and options, watch a run and read reports. Agents need to start a long run, wait for it and read structured results. Strata must stay light (ADR 0002): no web framework, no background service.

## Decision
- One engine, reached only through the command layer.
- A run is its own process. It writes `events.ndjson` (live) and `results.json` (final) into its run folder.
- The command line prints those events for people, or as JSON lines with `--json` for agents. `run --detach`, `status`, `wait` and `stop` work on the run folder.
- The web page (`strata ui`) is one HTML file served by the standard library on `127.0.0.1` with a token. It starts runs through the command layer and shows the same event stream.

## Consequences
- Closing the browser or the terminal never stops a run, and nothing has to be installed or kept running.
- The web page cannot do anything an agent cannot, so there is one behaviour to test.
- The event and result schemas become a contract: they carry a version number and change only with a migration note.
- No MCP server for now. Agents already run commands; an MCP server is added later only if the command line proves not enough.

## Alternatives considered
- **Terminal menu only** (spec draft 1): the product owner asked for a real UI.
- **Web app with a framework (React, FastAPI)**: breaks "standard library only" and adds a build step.
- **Desktop app**: heavy, and one more thing to install on macOS and Windows.
- **A long-running server that owns the runs**: a crash of the server would kill runs, and agents would need the server up.
- **MCP server first**: more code than the command line for the same reach today.
