# Quality by default

Nobody has to ask for this. Five areas, for the planner, the builder, the reviewer and a session that does all three. Take only the areas the change touches; a small fix gets one line at most, and "none" is a fine answer. The product's size, speed targets and private data are in `AGENTS.md`; where a line there is empty, propose a value in plain words among the Intent's guesses.

| Area | Ask | Do by default | Proof |
|---|---|---|---|
| **Design** | Does this table, constant or routine exist already? Who else will need it? | Search for its values and its verbs before adding one; use or move the one that is there. Pass values between parts, not text another part parses. Share through public names. | The search you ran; one test on the one copy. |
| **Growth** | What gets longer over a year: rows, users, files, log lines? What happens at the stated size, and at ten times it? | Limit or page every list, also inside an answer. No query, call or scan inside a loop over something that grows; an index for each new filter and sort. | A test that counts the work (queries, calls, comparisons, bytes) at N and 10N. |
| **Failures** | What if the call fails, hangs or answers nothing; if this runs twice, or two at once; if the process is killed halfway? | Check the status, not only the output: no answer is not an empty answer. A time limit on every outside call. Write whole or not at all. Clean up on every way out the platform has (kill, closed window, lost connection), not only the polite one. | A test that makes it fail there and looks at what is left. |
| **Security** | Who may do this, and who sees the result? Where does outside text end up? What is the worst this action can do? | Check permission and ownership where the data is read, not in the screen. Pass outside text as a parameter, never into a query, command, path or page. Keep private data out of logs, reports, errors and URLs. Judge an action by what it does, not by its label. | A test with another user's data; one with hostile text; for a filter of private data, one sample of every form the product meets. |
| **Speed** | Which main flow does this sit in, and what is its target? | Do work once, only when needed, and side by side when parts do not depend on each other. Wait for a signal, not a fixed time. | Counted work in a test; real seconds only in `SPEED_CMD` or the real run. |

**List first, then read the code.** Code shows what someone thought of, never what they missed. Before reading or writing the code for one of these, write the list from the product's world, then check each item:
- something that runs or leaves a change behind: every way it can end (done, error, interrupt, `kill`, closed window or terminal, lost connection, power) and what each leaves;
- a filter, mask or check on data: every kind it must stop (name, email, phone, card, token, one-time code, id) in every form the product's users write it.

**Count, don't time.** A test that measures seconds fails by chance on a busy machine.

**Not "for later".** Plan for the size the product states, write one line on where the design stops holding ("fine to about 100,000 orders per customer"), and add no layer, cache or service for a load nobody stated.

## What stops a step

A security problem, possible data loss or a missed speed target. Each needs a concrete case: who does what, and what leaks, is lost or is too slow. A speed target is missed when it is written in `AGENTS.md` or the Contract and a count, `SPEED_CMD` or a real run shows it. Everything else in this guide is advice: a `should` finding. (A test the Contract names is a promise: when it is missing, that blocks as it always did.)
