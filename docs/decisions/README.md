# Decisions

One file per decision: `NNNN-short-name.md` with Status (Proposed, Accepted, Superseded by NNNN), Date, Context, Decision, Consequences, Alternatives considered. Never rewrite an accepted ADR; write a new one that supersedes it.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-agent-setup.md) | Agents work from one contract, guided not enforced, with a lead that routes and escalates | Accepted |
| [0002](0002-python-stdlib-wraps-device-tools.md) | Python, standard library only, wrapping the tools already on the device | Proposed |
| [0003](0003-one-engine-three-faces.md) | One engine; a run is a process that writes files; the web page and agents read them | Proposed |
| [0004](0004-strata-writes-input-monkey-injects.md) | Strata writes the input as an event list; Monkey's script runner injects it | Proposed |
| [0005](0005-optional-knowledge-sources.md) | Tag ids and Codesoul are optional knowledge sources for the profile and findings | Proposed |
