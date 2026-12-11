# Decision log

Peter's product decisions, in his own words, with the prediction the builder made before he answered. It exists so that `LOORE-ESSENCE.md` can learn from his reviews, and so that the rates show where the builder's model of his choices is good enough to decide alone. The builder is the agent that builds Loore. Its model changes over time, so each entry names the model that made the call.

Started: 2026-10-02. Entries dated before then are backfilled: mostly Peter's corrections, plus "Accepted by merge" rows for PRs merged since 2026-09-01.

This file is raw data: entries and tables, no computed counts. Rates come from `python3 ~/.claude/skills/decision-log/stats.py docs/DECISION-LOG.md` (options `--kind`, `--model`, `--since`, `--last N`, `--json`; `--timeseries` counts per week; `--check` finds entries that don't parse). They are counted in three types: predictions; decisions, which include the rows accepted by merge; and escalations, whose two errors are counted apart. Patterns in the builder's misses are written up in `DECISION-PATTERNS.md`.

How it works:
- **Entry format.** A heading `### YYYY-MM-DD · Title`, then the lines Kind, Situation, Prediction or Decision, Peter (his words verbatim), Score, Why it missed (for a miss), Source (with the model that made the call), Applies to, Rule. Score is `hit`, `partial`, `miss`, `2 × miss` or parts joined by `+` (`miss + hit`), optionally followed by an explanation; an entry with neither a Prediction nor a Decision line is `not scored`. A partial counts as half a hit.
- **Before a review**, the builder writes down what it expects him to answer and how sure it is. The prediction is recorded before his answer, in Loore or in the builder's notes, and copied here afterwards.
- **After the review**, each entry gets his answer verbatim, a score (hit, partial or miss), and for a miss, what led to the wrong guess.
- **Decision lines** record what the builder did without asking (wrote text, built something, chose a default) before Peter reviewed it; a decision is scored like a prediction that he would approve, and backfilled entries (made before this log existed) have only these.
- **Escalation entries** (`**Kind:** escalation`) score whether to ask was the right call, as a decision of its own. One sits right after the entry it belongs to, with the same Situation, a Decision of "decided without asking Peter" or "asked Peter instead of deciding", Peter's words about the asking, and a hit or miss. The two errors are counted apart: a miss on "asked Peter instead of deciding" is an over-escalation (asked when it should have decided), and a miss on "decided without asking Peter" is an under-escalation (decided when it should have asked).
- **Entries arrive** in these ways:
  - a prediction, written before a brief or reply goes out, and scored when Peter answers;
  - Peter corrects a decision the builder made, in any channel (a voice review, a Claude Code session, a PR comment): a Decision entry, scored as a miss;
  - Peter agrees with a decision but wanted to be asked first: two entries, the decision scored as a hit and an escalation entry ("decided without asking Peter") scored as a miss;
  - Peter says a question should have been decided without him: an escalation entry ("asked Peter instead of deciding") scored as a miss, and any recommendation in the brief scored as a normal prediction entry;
  - an issue filed days or weeks after a PR traces back to a decision the builder made in that PR: a Decision entry with the issue as its source, scored as a miss, with what the builder could have seen at the time;
  - a PR merges, and the builder decisions it lists that Peter didn't correct count as decisions scored as hits, "accepted by merge": a row in "Accepted by merge" below, or the Result of a row in "Decided by the builder";
  - not logged: implementation details nobody reacted to, and bugs that reviewers find.
- **Rules** that come out of his answers are proposed for `LOORE-ESSENCE.md`. Nothing changes that document without his approval.
- **Whether to ask** is the builder's judgement, informed by the rates for the kind at hand. There are no fixed thresholds (Peter, 2026-10-08).
- **Left out:** security problems until they are fixed (then they come in, with the prediction and decision), other users' data, and Peter's personal matters.

Kinds (one per entry and per table row):
- **cost**: what Loore spends: model choice for cost or quality, the Batch API, billing, cost records.
- **provider**: the provider and model a user chose, provider failures, API keys and provider accounts.
- **privacy**: who may see or process users' content: encryption, AI-usage settings, the training key, consent, public and private content, deletion, account security.
- **user-facing text**: words that users or the public read: labels, tooltips, messages, descriptions of Loore.
- **data safety**: users' data stays intact: edits kept, nothing lost or duplicated by jobs, syncs, recordings or migrations.
- **product scope**: what a feature is for, who it is for, what it includes and what waits.
- **UX**: how a feature behaves for the user: flows, the choices shown, dialogs, notifications, waiting times.
- **reliability**: what happens when calls or jobs fail or come near a limit: retries, stops, margins, timeouts, alerts, fixing the cause.
- **testing**: tests, evaluations, and the measures that judge a feature.
- **release/ops**: deploys, feature flags, access to prod, infrastructure and performance settings.
- **process**: how the builder and Peter work: briefs, reviews, this log, pull requests, bug reports.
- **escalation**: whether the builder should have asked or decided (its own entry, see above).

## Entries

### 2026-10-02 · A provider fails for an account reason

- **Kind:** provider
- **Situation:** a provider fails for a reason waiting won't fix (spend limit, billing, revoked key), and a paying user's reply fails. Do we tell the user which provider failed, and switch them to the other provider at our cost?
- **Prediction:** name the provider, yes (75 %). Fall back to the other provider automatically, with the reply showing which model wrote it (55 %; second guess: a one-click "answer with GPT instead").
- **Peter:** "no, we should just prevent failures for account reasons. They will happen anyway in case of a rapid user growth. But then it'll be fine and we'll figure it out. Changing providers is however never acceptable."
- **Score:** 2 × miss.
- **Why it missed:** friction and cost were weighed, and the provider was treated as a detail Loore can swap. For Peter, the model a user chose is not Loore's to change, and account failures are to be prevented, not designed around.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #369 (plain "temporarily unavailable" message and an alert to Peter; no fallback, provider not named), #360.
- **Rule:** "A user's model is theirs" in `LOORE-ESSENCE.md`.

### 2026-10-02 · Cheaper models and the Batch API for background jobs

- **Kind:** cost
- **Situation:** for background jobs such as the todo merge, recent context or intentions, may the cheapest model or the Batch API be chosen without asking whenever a blind comparison shows no loss and the result can be some hours old?
- **Prediction:** yes: the builder decides as long as it records the comparison and the choice; Peter judges user-facing text, the builder judges mechanical jobs (65 %).
- **Peter:** "batch api for background jobs is a natural choice, use it wherever it makes sense" · "on the other hand, cost vs. quality is something I'd like have a say in" · "what could remove some decision burden from me would be making comparisons between different models without my say, if it's cheap - so I can imagine you making an experiment where you run a comparison with the cheapest available model (like GPT-6 Luna) against my prod data and compare against the frontier models that I triggered in the past manually. Like todo merges" · "this is still on prod, so I'd like to start the experiment manually myself, but you can expect me to want to run such experiments" · "we're still in a really early phase, so we're not optimizing for cost. We want to build the best product we can, and if paying for frontier models is what it takes, then ok. Later, when we have too many todo merge requests and it costs us a ton, only then it will make sense to run such experiments, whose aim is cost optimization" · "smaller models also may have better latency, and that is something that influences UX a lot. So when todo merges have 100% accuracy on both frontier, and small models, and small models have significantly better latency, then that would be desired."
- **Score:** partial. The Batch API part was right; deciding the model without Peter was wrong.
- **Why it missed:** the digest cost incident was generalised into a cost rule, and latency was missed as a criterion.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #380 (recent context through the Batch API, ready to build), #234 (a comparison script for the todo merge, accuracy and latency, for Peter to run), #357.
- **Rule:** "Quality first, for now" in `LOORE-ESSENCE.md`.

### 2026-10-02 · A job regenerates something the user edited

- **Kind:** data safety
- **Situation:** when a job regenerates something the user has edited (profile, todo list, intentions), does it keep the user's edits and refresh only its own part?
- **Prediction:** the user's edit wins; the job keeps it and updates around it (80 %).
- **Peter:** "yes?" · "I don't see what other options there are. Could you give me some examples? Why would a model regenerate something a user has editted?"
- **Score:** hit. The other options were overwriting the edit (the #183 bug) or freezing the document once edited.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #183 / PR #210, #225, #216, #143.
- **Rule:** "The user's edit wins" in `LOORE-ESSENCE.md`.

### 2026-10-02 · A bug nobody can reproduce

- **Kind:** process
- **Situation:** with no reproduction, may the reporter be asked directly, a defensive fix with error logging be shipped, and the issue be closed if it doesn't recur?
- **Prediction:** logging yes; asking the reporter yes, but Peter asks them himself; no fix that only hides the symptom; close after a stated quiet period (55 %).
- **Peter:** "I don't think you have a way of contacting the reporter directly, unless they reported a bug via their own github account? Well, in that case yes, you can ask them directly. Btw this policy may change in the future - it's for current alpha and early Beta. If there is significant growth, we might want to rethink PR policy" · "or did you mean via the changelog feature in Loore? Users can submit issues via Loore, which uses my hrosspet account, but tags the issue with their username. We're letting the users know when an issue they submitted is resolved. You propose to use the same mechanism? In that case I give the same response as for the above case"
- **Score:** miss, on the part he answered (who asks). The defensive fix and closing were not answered.
- **Why it missed:** a social reason (people he knows) was assumed where the real limit is technical: Loore can tell a reporter that their issue is closed, but can't ask them a question.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #244, #249, #287, #274.
- **Rule:** "Bug reports" in `LOORE-ESSENCE.md` (alpha and early Beta).

### 2026-10-02 · Loore can't know what the user wants next

- **Kind:** UX
- **Situation:** when Loore can't know what the user wants to do next, does it show the choices instead of guessing?
- **Prediction:** show the choices, two at most, nothing pre-selected (65 %).
- **Peter:** "yes"
- **Score:** hit.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #387 (show both buttons; ready to build), #349.
- **Rule:** "Show the choices" in `LOORE-ESSENCE.md`.

### 2026-10-02 · Account deletion

- **Kind:** privacy
- **Situation:** how long a grace period, and do we keep the cost records in anonymous form?
- **Prediction:** 14 days (40 %; second guess 30). Cost records kept, detached from the person (75 %).
- **Peter:** "I don't know" · "is there some law informing these decision?" · "my intuition tells me 30 day grace period" · "and yes, we keep cost records in anonymous form"
- **Score:** miss + hit: the grace period a miss (second guess right), the cost records a hit.
- **Why it missed:** the guess rested on a legal deadline that had not been checked. No law sets a grace period: GDPR asks for erasure without undue delay and an answer within a month (extendable by two for complex cases), and a 30-day window the user agrees to is common practice.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #268, #269.
- **Rule:** "Deletion" in `LOORE-ESSENCE.md`.

### 2026-10-02 · Experiments on other users' archives

- **Kind:** privacy
- **Situation:** may experiments run on other users' archives if the outputs stay in files and never reach their accounts?
- **Prediction:** public data (Community Archive tweets) yes; private Loore writing only Peter's own archive plus users who agreed to that experiment (75 %).
- **Peter:** "no, we never decrypt user's content" · "we can run scripts over their unencrypted metadata" · "if we need content, we can run it on my data (I have plenty), if the experiment is non-destructive - ie keeps the original data untouched, just used for comparison"
- **Score:** partial. Peter's own archive was right; the consent exception was wrong.
- **Why it missed:** the consent idea came from the builder's own triage note on #359, taken as his view.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #357, #359, the Read notes test.
- **Rule:** "Nobody decrypts users' content" in `LOORE-ESSENCE.md`.

### 2026-10-02 · Where the decision log lives

- **Kind:** process
- **Situation:** a log in the public repository, or a private one in Loore or the builder's notes?
- **Prediction:** the public repository, with anything security-related left out (60 %).
- **Peter:** "yeah, let's try putting it on the public repository in the spirit of transparency (this is your model of me / my vision of Loore, and this should be public)" · "what do you mean security-related? I'd keep out information that would reveal security issues publicly before they are fixed. But after they are fixed, I'd include publicly your predictions (made locally in your memory) and my decisions, or feedback from followup issues"
- **Score:** hit. "Security-related" narrows to unfixed security problems.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Rule:** "Transparency" in `LOORE-ESSENCE.md`.

### 2026-10-02 · When to post the decision situations

- **Kind:** process
- **Situation:** writing the predictions for the Paid Beta voice review. The brief on the open issues had asked when to post the situations for this log as separate nodes, and proposed doing it after the Beta scope is settled.
- **Decision:** dropped the question from the predictions as already answered, reading Peter's reply to the brief as "now".
- **Peter:** "yes" (to "I'd do it after we settle the Beta scope, so they cover only Beta-relevant issues").
- **Score:** miss.
- **Why it missed:** his "we can start right away with the example questions you asked above" covered the few examples in the brief, and was read as an answer about posting all the situations.
- **Source:** voice review in local Loore, 2026-10-02 (Opus 5.5): the brief is node 201225, his reply to it node 201261, the predictions node 201262, his answer node 201264.

### 2026-10-02 · Moving reversible engineering items to ready

- **Kind:** process
- **Situation:** seven to nine "needs your input" issues already recommended a reversible fix; under the standing rule (ask only before irreversible actions) they move to ready to build.
- **Peter:** "go ahead" · "yes"
- **Score:** not scored: he had answered before the predictions.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #217, #218, #275, #224, #216, #374, #287; #379 and #331 except Peter's prod steps.

### 2026-10-05 · Recording keeps the headset's mic

- **Kind:** data safety
- **Situation:** the native iPhone app (PR #384) records voice turns; its design document set the audio session for recording.
- **Decision:** recorded in `.playAndRecord` with mode `.default`, not `.voiceChat` (which lowers playback volume), with Bluetooth A2DP allowed.
- **Peter:** issue #423: "In the native iPhone app, voice-mode recording over connected Bluetooth headphones fails partway through. After a while, the app plays its warning sound for a headphone/audio problem. Either most of the audio is lost, or the recording silently switches to the iPhone's built-in mic."
- **Score:** miss.
- **Why it missed:** the design chose `.default` without checking how the web app records: Safari records in `.videoChat`, a mode that keeps a connected headset's mic as the input, and that could have been checked before choosing.
- **Source:** issue #423 (2026-10-05) and PR #384 (Opus 5.5). The cause is confirmed: in the walk test of 2026-10-07 (PR #424), with `.videoChat` and the headset preferred as input, the input stayed on the headset mic through four turns with the phone locked, about 18 minutes, while in the bad turns of 10-04 and 10-05 it had moved to the phone's mic.
- **Applies to:** PR #384, #423, PR #424.

### 2026-10-06 · Todo merge model: Luna first

- **Kind:** cost
- **Situation:** the new todo-merge prompt (#234, PR #417) was not yet tested. Which model runs it, and who is compared with whom?
- **Peter:** "let's first run only Luna on the new prompt. And if it improves, decide what to do next. Is it perfect? Use it. Is it less than perfect? I'll run also the frontier model."
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-06 (Opus 5.5).
- **Applies to:** #234, PR #431.

### 2026-10-06 · Todo merge returns edits

- **Kind:** data safety
- **Situation:** the comparison showed many copying errors, even from frontier models, when the merge rewrites the whole todo list.
- **Peter:** "I'm surprised how many errors even frontier models did. Copying is probably just a poor fit of a task for LLMs" · "I meant Option 2" (keep the proposal card and the confirmation; the merge returns edits) · "let's build the PR… Fixing todo merges via instructing frontier model to make specific edits, instead of rewriting the whole todo. Let's reuse the functionality from other artifacts" · "let's evaluate it on Opus 5.5". On a check that refuses ticks the proposal didn't name: "wouldn't this be brittle? Tentatively against it." On moving Priority Order out of the todo list: "yes".
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-06 (Opus 5.5).
- **Applies to:** #234.

### 2026-10-06 · Read for every user: after a reflection, by choice

- **Kind:** product scope
- **Situation:** writing the Paid Beta scope brief from Peter's answers. Only an admin could start a Read (#435).
- **Decision:** wrote in the brief that in the Beta, a Read has to start by itself after each reflection, for every user.
- **Peter:** "no!" (it doesn't start by itself after each reflection) · "I expect most of new users come for the Read feature, so they will want to Reflect -> Read workflow, but some won't and it will still be ok to just Reflect." Rollout: "two env vars: one turns on Read for every user, default off; another env var for whitelisting users whom Read feature is shown to."
- **Score:** miss.
- **Source:** voice review 2026-10-06 (Opus 5.5).
- **Applies to:** #435.
- **Rule:** refines "reflection comes first" (adopted above).

### 2026-10-06 · No digest; the Read is a search

- **Kind:** product scope
- **Situation:** writing the same Paid Beta scope brief.
- **Decision:** listed "the digest" among the features that wait until after the Beta opens.
- **Peter:** "I'm not planning any digest feature… two types of problem related to the CA daily tweets: intentionally lossy compression (=digest…) and needle in the haystack search (=personal feed…). Digests already exist and we're not planning to build one for now. We're building the personal feed."
- **Score:** miss.
- **Why it missed:** a general note of Peter's on two kinds of problem (a digest, and a search for the needle) was taken as a plan for a digest feature.
- **Source:** voice review 2026-10-06 (Opus 5.5).
- **Rule:** candidate: Read is a needle-in-the-haystack search for this user now, not a summary of the day.

### 2026-10-06 · Data purge: build it, revoke the X login, 30 days to undo

- **Kind:** privacy
- **Situation:** the user-data purge (#268) was designed in PR #415 but not built. Revoke the X login at purge (it needs one decryption of the token)? An undo window for "Delete all my writing"?
- **Peter:** "build it" · revoking the X login at purge: "yes pls" · an undo for "Delete all my writing": "definitely, 30 days grace".
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-06 (Opus 5.5).
- **Applies to:** #268, #415.

### 2026-10-08 · The name of the role

- **Kind:** process
- **Situation:** the log needed a name for the agent across model versions.
- **Prediction:** "the builder" was recommended over "Loore Code" and "Claude", with "Loore" advised against because it is the product's name. Peter was asked to choose; no confidence was recorded.
- **Peter:** "I like the builder"
- **Score:** hit.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).

### 2026-10-08 · Fix a flaky test where it shows up

- **Kind:** testing
- **Situation:** the iOS CI job failed on PR #424 in a test from the iPhone app's first PR (#384), unrelated to #424's change.
- **Decision:** judged it a flake and reran the job, without fixing the test.
- **Peter:** "pls fix the flaky test in the same PR"
- **Score:** miss.
- **Why it missed:** "not this PR's code" was taken as a reason to leave a known flaky test alone.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** flaky tests found while working on any PR.
- **Rule:** candidate: a flaky test found during a PR is fixed in that PR, at its cause.

### 2026-10-08 · Haiku 5.5 as a Read model at the >100k price

- **Kind:** cost
- **Situation:** Peter proposed adding Claude Haiku 5.5 to the Read models, expecting Luna's price. Measured: every Read is over Haiku's 100k-token tier, about 7–8 cents per Read in batch against about 1 cent for Luna.
- **Prediction:** recommended adding it anyway, because quality decides in this phase (no confidence recorded).
- **Peter:** "yes pls, add it to the list of models for Read. We will see how good it is - if it's actually better than Luna, we can figure out how to get the input below 100k toks."
- **Score:** hit.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** #452, #453.

### 2026-10-08 · Decision log v2: a global skill, approvals by merge, kinds

- **Kind:** process
- **Situation:** proposals for a second version of this log.
- **Prediction:** Q1: a standalone global skill for the decision log, usable in any project, plus a pointer that loads in every session (85 %). Q2: a builder decision listed in a merged PR that Peter didn't correct counts as a hit, "accepted by merge" (70 %). Q3: a kind tag on every entry, so the record is per area (75 %).
- **Peter:** "agreed to 1-3"
- **Score:** 3 × hit.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** the decision-log skill; this log's Kind lines and "Accepted by merge" table.

### 2026-10-08 · No fixed thresholds for when to ask

- **Kind:** process
- **Situation:** the same proposals. Q4: when does the builder decide alone instead of asking?
- **Prediction:** Peter accepts fixed thresholds as a starting point: decide alone where the kind's hit rate is at least 80 % and the builder's confidence at least 70 % (55 %).
- **Peter:** "I'm not sure about hard rules for when to escalate. I'd go with judgement informed by the log for now."
- **Score:** miss.
- **Why it missed:** a fixed rule was proposed while most kinds hold only a few scored entries; Peter wants the log to inform the judgement, not to replace it.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** the decision-log skill (when to ask).

### 2026-10-08 · Reviewer findings stay out of the log

- **Kind:** process
- **Situation:** the same proposals. Q5: do bugs that a review finds in the builder's PRs go into this log?
- **Prediction:** Peter agrees that they stay out (65 %).
- **Peter:** "yes, they stay out"
- **Score:** hit.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** the decision-log skill.

### 2026-10-08 · The rates are counted outside the log

- **Kind:** process
- **Situation:** the first version of this log.
- **Decision:** kept the computed rates inside the log: hit-rate tables and counts, updated by hand at the end of each session.
- **Peter:** "I'd keep the decision log as raw data, count the rates in a separate doc, or make a script for it so that an agent can easily call it to look up the rates."
- **Score:** miss.
- **Why it missed:** the log was treated as a report to read rather than as data to count; counts kept by hand go stale and can't be filtered by kind or model.
- **Source:** Claude Code session 2026-10-08 (Opus 5.5).
- **Applies to:** this log (rates now come from `stats.py`), `DECISION-PATTERNS.md`.

### 2026-10-08 · Continue audio: repair other users' recordings?

- **Kind:** privacy
- **Situation:** the server's batch files for iPhone recordings reported a wrong length, so the phone stopped playing a continued recording early (fixed for new recordings in #458). Repairing the recordings already stored would mean decrypting other users' audio; the alternative was to fix new recordings only and repair just Peter's test node.
- **Prediction:** fix forward and repair only his node, with no scan of other users' recordings (85 %).
- **Peter:** "fix it for new recordings only, you can leave mine unfixed as it was just a test. Also, count that as a hit - fixing mine would have been ok, it's just unnecessary"
- **Score:** hit. Peter asked for it to count as one: repairing his node would have been fine, only unnecessary.
- **Source:** Loore voice review 2026-10-08 (Opus 5.5).
- **Applies to:** #458.
- **Rule:** "Nobody decrypts users' content" in `LOORE-ESSENCE.md`.

### 2026-10-08 · Todo merge: a separate call or inside the thread

- **Kind:** cost
- **Situation:** when the user confirms a todo proposal, the merge runs as a separate call with the merge prompt, the proposal and the newest list. The alternative was to let the thread's own agent make the edits: cheaper by at most about 3 cents, and only while the prompt cache is warm; several times dearer when the cache is cold on a long thread.
- **Prediction:** keep the separate call (80 %).
- **Peter:** "thx for the real numbers, that helped. Keep the separate call with edits"
- **Score:** hit.
- **Source:** Loore voice review 2026-10-08 (Opus 5.5).
- **Applies to:** #443, #234.

### 2026-10-08 · Todo merge by edits: no switch

- **Kind:** release/ops
- **Situation:** the builder had told Peter that #443 would ship switched off. It was built without a switch, so merging it moves every user to merges by edits at once. Asked: run the evaluation on his past merges first and then merge without a switch, or add the promised switch?
- **Prediction:** the evaluation first, then a merge without a switch (60 %).
- **Peter:** "there should be no switch, just ship it to everyone. It was a good decision" · "I'm gonna run the test for #443 and if it's 100% which it should be, I want it shipped"
- **Score:** hit.
- **Source:** Loore voice review 2026-10-08 (Opus 5.5).
- **Applies to:** #443.

### 2026-10-08 · Todo merge by edits shipped without the promised switch

- **Kind:** release/ops
- **Situation:** #443 changes how every user's todo merge works. A switch would let it reach some users first; without one, reverting the PR is the rollback.
- **Decision:** built #443 with no feature switch, although the builder had said in a voice review that it would ship switched off.
- **Peter:** "It was a good decision"
- **Score:** hit. This entry replaces the "Decided by the builder" row of 2026-10-06 for #443 (feature flag), so the decision is counted once.
- **Source:** Loore voice review 2026-10-08 (Opus 5.5).
- **Applies to:** #443.
- **Rule:** "Autonomy" in `LOORE-ESSENCE.md` (reversible work goes ahead without asking).

### 2026-10-08 · Mic alert played twice

- **Kind:** UX
- **Situation:** when a recording loses the microphone (a phone call takes it, or the headphones go), Loore plays an alert of three falling notes, on the web and in the iPhone app.
- **Decision:** #209 (commit 0c46f40b) played the alert's three notes twice, at 0 and 0.9 s, as an "urgent doubled" chime on the web. The iPhone app (#384) copied the sound note for note.
- **Peter:** "the sound played when I turn off the headphones while recording is too long. It's three notes with decreasing pitch played twice in a row. Change it to just once in a row. Do that for both iOS app and the web app."
- **Score:** miss.
- **Why it missed:** #245 asked for an audible alert, not a repeated one. The alert was the existing error sound's three notes, louder (gain 0.25 against 0.15) and played twice. The louder single pass already set it apart from the error sound, and the page plays it again when it returns to the foreground, so the second pass added length without telling the user anything more.
- **Source:** Peter's request of 2026-10-08, quoted in PR #456; the decision is PR #209's (Fable 5).
- **Applies to:** #209, #384, #456.

### 2026-10-08 · Old Sentry reports: delete them or let them expire

- **Kind:** privacy
- **Situation:** error reports sent to Sentry before #422 (server) and #459 (browser) could carry search words and other text from requests. Settings that scrub data in Sentry apply only to new reports, so the old ones could be deleted by hand or left to expire after the plan's 30 days.
- **Prediction:** delete the server project's old issues now and the browser project's after #459 deploys (80 %).
- **Peter:** "let it expire in 30 days" · "yeah, would delete them if we were in Beta"
- **Score:** miss.
- **Why it missed:** weighed as if Beta users' text were at stake. Before the Beta the reports hold mostly Peter's own and test data, so expiry within 30 days is enough.
- **Source:** Loore voice review and Claude Code session 2026-10-08 (Opus 5.5)
- **Applies to:** #422, #459.
- **Rule:** candidate: how urgent a privacy cleanup is depends on the phase; before the Beta, letting data expire is acceptable.

### 2026-10-09 · Cache writes on new threads: move the thread's timestamp out of the prompt start

- **Kind:** cost
- **Situation:** every new voice thread pays a full prompt-cache write of its ~100k-token system prompt (about $0.50 on Opus 5.5), the largest part of the conversation spend in early October. The rendered system prompt starts with the thread's own timestamp.
- **Decision:** recommended moving the timestamp out of the first bytes of the system prompt, so that threads started close together could share a cached prefix.
- **Peter:** "this is not a bug, it's a feature - we're feeding last 10k of raw conversation into the sys prompt, so it's expected each thread will have a cold cache"
- **Score:** miss.
- **Why it missed:** looked only at the first bytes. The render pins each thread's own window of recent raw entries (`created_before` the system node), so the prompt differs between threads anyway; the code that showed this was already open.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #462.
- **Rule:** candidate: a cold prompt cache on every new thread is expected, because the system prompt carries that thread's own recent raw entries.

### 2026-10-09 · New threads: make the reply wait for the cache pre-warm

- **Kind:** cost
- **Situation:** when a voice recording ends, Loore pre-warms the prompt cache with the ~100k-token system prompt and starts the reply at about the same time. On 2 of 6 new threads in early October the reply's request reached the API before the pre-warm had finished, so the reply wrote the whole prompt again and the pre-warm was paid for nothing. Fix: the reply waits for the pre-warm's "finished" signal, at most 10 s; replies without a pre-warm never wait.
- **Prediction:** yes, build it (70 %).
- **Peter:** "what do you mean wait a few seconds? Is this just an estimate, or do you intend to put there a constant number of second wait?" · "yes, go ahead with this PR"
- **Score:** hit.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #463.
- **Rule:** none new; "a few seconds" needed the mechanism stated (a signal with a capped wait, not a fixed sleep) before he decided.

### 2026-10-08 · Todo merge by edits: prompt rules and a local re-run

- **Kind:** testing
- **Situation:** the evaluation of #443 passed 17 of Peter's 18 past merges. The failures were a parent task ticked while sub-items were open, and a new top-level task put inside a sub-list. Peter could re-run the evaluation on prod, or the builder could fix the prompt and re-run it.
- **Decision:** added two prompt rules (a parent stays unticked while sub-items are open; new top-level tasks never go inside a sub-list) and re-ran the same 18 merges locally, from the results file Peter had copied (same inputs, the branch's code, about $0.80 on his key) instead of asking him to re-run on prod. Shipped on 18 of 18.
- **Peter:** "my reaction: great"
- **Score:** hit
- **Source:** Claude Code session 2026-10-08 (Opus 5.5)
- **Applies to:** #443, #234
- **Rule:** "Experiments run on Peter's data"; autonomy for reversible work in `LOORE-ESSENCE.md`

### 2026-10-08 · Todo merge evaluation re-run: ask or decide

- **Kind:** escalation
- **Situation:** the evaluation of #443 passed 17 of Peter's 18 past merges; the fix and the re-run were possible without him.
- **Decision:** decided without asking Peter
- **Peter:** "my reaction: great"
- **Score:** hit
- **Source:** Claude Code session 2026-10-08 (Opus 5.5)
- **Applies to:** #443, #234

### 2026-10-09 · The prompt cache keeps its 5-minute lifetime

- **Kind:** cost
- **Situation:** a 1-hour cache lifetime costs more on every first write (1.6 times) and saves on re-writes after 5 to 60 minutes. The builder priced both on the first eight days of October.
- **Decision:** left the 5-minute lifetime as it is: on that data the 1-hour lifetime costs about $1.3 more than it saves (about $4.8 saved on re-writes, against the higher writes). Decided without a question to Peter.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #462, #463

### 2026-10-09 · First TestFlight build: a trial archive first

- **Kind:** release/ops
- **Situation:** the app's identifiers had to be registered with the developer team before the app record existed, and the first real build needed #424 (iOS) and #458 (backend) merged.
- **Decision:** made a trial Release archive and a local App Store export (no upload) to register the identifiers, and decided to cut the first real build from main only after #460.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Claude Code session 2026-10-08 (Opus 5.5)
- **Applies to:** #460, #424, #458

### 2026-10-09 · The second home card is called Glean

- **Kind:** user-facing text
- **Situation:** the home page gets a second card that finds today's tweets for the user. Candidate names: Glean, Finds, Elsewhere, Kindred, Signal.
- **Prediction:** Glean, recommended (35 %); his own name or another round (30 %).
- **Peter:** "omg, Glean is actually really good"
- **Score:** hit: the cards became Reflect, Glean, Share.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #436

### 2026-10-09 · The Glean card's one-line text

- **Kind:** user-facing text
- **Situation:** the Glean card needs a one-line description.
- **Prediction:** "Loore finds today's tweets for you." (40 %).
- **Peter:** "how about Reflect, and Loore gleans for you."
- **Score:** miss
- **Why it missed:** recommended a description of what the card does; Peter wrote a pair that names the two cards and turns the card name into the verb.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #436

### 2026-10-09 · Navigation word for home

- **Kind:** user-facing text
- **Situation:** the navigation needs one word for the page with the cards. The brief recommended "Today"; no prediction was written first.
- **Decision:** recommended "Today" as the navigation word.
- **Peter:** "home"
- **Score:** miss
- **Why it missed:** chose a word for what the page shows; the page is the user's home, and the usual word fits better.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #436

### 2026-10-09 · Tweet cards: full text or the 500-character preview

- **Kind:** UX
- **Situation:** a gleaned tweet card shows the first 500 characters of the tweet.
- **Decision:** proposed showing the full tweet text instead of the preview, to be kept unless Peter objected.
- **Peter:** "no, keep the preview as it is. I almost always click through to twitter"
- **Score:** miss
- **Why it missed:** assumed that reading in place is the goal; Peter reads the tweet on X, so a short preview that leads there is enough.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #473

### 2026-10-09 · The Read card's name

- **Kind:** user-facing text
- **Situation:** the card that shows recommended tweets was called Read in the briefs.
- **Decision:** named the card "Read".
- **Peter:** "still not satisfied with Read as the name"
- **Score:** miss
- **Why it missed:** the name came from the feature's internal job; Peter wants a word that fits the card pair (Reflect, Glean).
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #436

### 2026-10-09 · The Glean card's first description

- **Kind:** user-facing text
- **Situation:** the Glean card needs a description for its start page.
- **Decision:** wrote "say or type what's on your mind, and get today's tweets for it".
- **Peter:** "too transactional… should be a one-liner"
- **Score:** miss
- **Why it missed:** wrote a sentence that explains the mechanism (input in, tweets out); Peter wants one short line that sounds like Loore.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #436

### 2026-10-09 · A user without Glean sees the usual home page

- **Kind:** UX
- **Situation:** #436: users without access to Glean keep today's home page with the Voice and Text cards.
- **Prediction:** yes (75 %).
- **Peter:** "yes"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #436

### 2026-10-09 · The welcome question also on the Glean card

- **Kind:** UX
- **Situation:** #436: a newcomer's welcome question is also asked on the Glean card.
- **Prediction:** yes, same rule as on the other cards (70 %).
- **Peter:** "yes"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #436

### 2026-10-09 · An entry made through Glean: chat reply or only the gleaning

- **Kind:** UX
- **Situation:** #435: an entry written through the Glean card gets only the gleaning, no chat reply?
- **Prediction:** yes, only the gleaning (55 %).
- **Peter:** "the current logic should stay for text gleaning - they start with a reflection, whatever number of turns they need. The Glean button will be there alongside the LLM Response · for voice we'll need to add a glean button below the button for recording next user message. Also to the lockscreen. Voice mode has auto-generate on, so the user should get a standard voice mode response, and then be able to choose between recording more, or hitting glean. · glean will always be synchronous call · when glean recommendation is ready, the view should automatically switch to text mode to display the recommendations"
- **Score:** miss
- **Why it missed:** treated the Glean card as a mode with its own flow; Peter wants the existing thread flow, with Glean as an action inside it.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435

### 2026-10-09 · Voice through Glean: the gleaning isn't played aloud

- **Kind:** UX
- **Situation:** #435: a voice entry made through Glean lands on the gleaning, without reading it aloud.
- **Prediction:** yes (65 %).
- **Peter:** "recommendations shouldn't be played aloud"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435

### 2026-10-09 · A tapped tweet card opens the reference page

- **Kind:** UX
- **Situation:** a tapped card in a gleaning could open the pick's reference page in Loore (full text, listen, plus and minus), with "Open on X" as a button, or keep opening X as on main.
- **Prediction:** the reference page (70 %); keep opening X (20 %).
- **Peter:** "yes" · "love the mockup as a whole!"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Mockup labels: good and bad, or the plus and minus icons

- **Kind:** UX
- **Situation:** the mockup of the gleaning page labelled the feedback buttons "good" and "bad".
- **Decision:** labelled the feedback buttons good and bad.
- **Peter:** "keep the plus minus icons instead of good bad. Could you make them visually fit with your mockup?"
- **Score:** miss
- **Why it missed:** replaced the existing reference-feedback framing (quote, plus and minus) with plain words in the mockup.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Where the Glean button appears

- **Kind:** UX
- **Situation:** #435: the recommended text mode = a Glean button next to LLM Response in every thread of a Glean user; voice = a Glean button (and a lock-screen control) only in threads started from the Glean card.
- **Prediction:** accepts (50 %).
- **Peter:** "I don't know. Let's talk it through"
- **Score:** not scored: not answered; Peter and the builder discussed it in the terminal (the entry after next).
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435

### 2026-10-09 · Lock screen: a labelled Glean button in the app

- **Kind:** UX
- **Situation:** the iPhone app's Live Activity gets a labelled Glean button; the web keeps Glean on the page, because Media Session only has fixed media buttons.
- **Prediction:** accepts (60 %).
- **Peter:** "yes"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #493

### 2026-10-09 · A per-user Glean switch and where the button shows

- **Kind:** UX
- **Situation:** after the previous question stayed open, the builder proposed: a per-user Glean switch, on by default for users with Community Archive or X data and off otherwise, changeable in Account; threads started from the Glean card keep the visible button (voice under the record button, text next to LLM Response); threads started from the Reflect card get no button, only "Glean for this reflection" in the node's menu, available later and at any time.
- **Prediction:** accepts as it is (45 %); accepts with a change to the Reflect-thread entry (35 %).
- **Peter:** "I like your proposal. The cost is acceptable and I wouldn't start with the link you mention at the end" · not verbatim in the notes: on by default also when X is connected later through Account
- **Score:** hit
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #435, #473

### 2026-10-09 · The default Glean model for Anthropic users

- **Kind:** cost
- **Situation:** which Anthropic model runs a Glean by default.
- **Decision:** set Sonnet 5.5 as the default in the brief to the #435 builder (quality first).
- **Peter:** "default to Haiku 5.5"
- **Score:** miss
- **Why it missed:** applied "best product first" to a feature that runs on every user's request; Peter evaluated Sonnet 5.5 and Haiku 5.5 and wants the cheaper one as the default.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #435
- **Rule:** candidate: a feature that runs on every request, where an evaluated cheaper model exists, defaults to the cheaper model.

### 2026-10-09 · Referral reward: a free week for both

- **Kind:** product scope
- **Situation:** #439: what a referral earns the inviter and the friend.
- **Decision:** proposed the default: a free week for both, on the friend's first payment.
- **Peter:** "the default sounds good"
- **Score:** hit
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #439

### 2026-10-09 · A referred friend without Community Archive data

- **Kind:** product scope
- **Situation:** #439: during the Beta, can a referred friend with no Community Archive data get in?
- **Prediction:** signs up through the link, the referral is recorded, and the friend waits for approval like any signup without archive data, with no automatic entry (60 %); referred friends are let in during the Beta (25 %).
- **Peter:** "go with your recommendation"
- **Score:** hit
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #439

### 2026-10-09 · Referrals: the smaller defaults

- **Kind:** product scope
- **Situation:** #439: a friend who withdraws or is refunded costs the inviter nothing (no clawback); no cap on rewards; a provider without credit extends the current period.
- **Decision:** stated these as defaults.
- **Peter:** "the smaller defaults are also ok"
- **Score:** hit
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #439

### 2026-10-09 · One tweet card in every thread

- **Kind:** UX
- **Situation:** #473: the new tweet card (name, handle, date, tap to open the reference page, "Open on X" button) is also used for references quoted in ordinary chat replies, not only in gleanings.
- **Prediction:** keep one card everywhere (65 %); gleanings only (30 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Glean read model: admins only, or everyone whitelisted

- **Kind:** provider
- **Situation:** #473: admins may pick another provider's read model next to Glean for their own evaluations (defaults never cross providers; non-admins get a 400).
- **Prediction:** keep it for admins (70 %); forbid it for everyone (25 %).
- **Peter:** "everyone whitelisted for Glean needs to be able to select from the same models as admins, as it is now" · not verbatim in the notes: later, one model per provider or a shortlist
- **Score:** miss
- **Why it missed:** read the provider rule as a limit on what users may pick; it limits what Loore may change for them.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** candidate: the provider rule forbids changing a provider without the user's knowledge; it does not forbid the user choosing one.

### 2026-10-09 · A model picker for Glean users

- **Kind:** cost
- **Situation:** #473: same-provider read models differ about 5 times in cost per glean. Should a non-admin choose the Glean model?
- **Prediction:** no picker, the server chooses (75 %); a picker in craft mode (20 %).
- **Peter:** "we'll need a model picker for everyone, with default selected based on the user's default model's provider"
- **Score:** miss
- **Why it missed:** weighed the cost spread and kept the choice with the server; for Peter the user's model choice comes first and the default handles the cost.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · The provider rule: not without the user's knowledge

- **Kind:** provider
- **Situation:** the builder and the coordinator read "never switch a user's provider" as "a user can't pick another provider" and made the Glean model picker admin-only.
- **Decision:** built the picker for admins only, on that reading of the rule.
- **Peter:** "the rule about providers in the essence doc is that we don't change providers without user's knowledge, not that the user can't change providers"
- **Score:** miss
- **Why it missed:** took the rule, which is about Loore changing a provider silently, as a limit on the user's choices.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** "A user's model is theirs" in `LOORE-ESSENCE.md`

### 2026-10-09 · Share keeps its old card

- **Kind:** UX
- **Situation:** #474 restyled Share as a purpose card with one "Open" button for Glean users.
- **Decision:** restyled Share as a purpose card.
- **Peter:** cited in the coordinator's review, from an earlier decision: "Share stays as today"
- **Score:** miss: corrected by a review that quoted Peter's earlier decision; main's card stayed unchanged.
- **Why it missed:** the earlier decision was in the notes and was not checked when the card was restyled.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #474

### 2026-10-09 · The Glean reply is private under a public entry

- **Kind:** privacy
- **Situation:** a gleaning is created under a public entry of the user.
- **Decision:** created the gleaning reply private, even under a public entry.
- **Peter:** "great"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Glean picker default: the provider's configured model each time

- **Kind:** UX
- **Situation:** #473: which model the Glean picker preselects.
- **Decision:** the provider's configured Glean model each time, with no remembered last pick; the picker sits where the admin picker is today.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Glean picker: the default provider follows the thread

- **Kind:** provider
- **Situation:** #473: Peter said the default is "based on the user's default model's provider". In a thread where the user moved to another provider, the account provider would send that thread to a provider the user did not choose for it.
- **Decision:** the picker's default provider is that of the user's own closest AI reply in the thread, else the account model, else the server default; a cross-provider pick never becomes a default.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** "A user's model is theirs" in `LOORE-ESSENCE.md`

### 2026-10-09 · Deleting an account revokes the X token

- **Kind:** privacy
- **Situation:** #415 / #464: when an account is deleted, Loore revokes the user's X connection. Write the call now, or have Peter write it, or ship without.
- **Prediction:** go, write it now (85 %).
- **Peter:** "I explicitly asked for revoke, so pls ship the PRs with revoke"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #415, #464

### 2026-10-09 · Terms: no version bump for the deletion sentence

- **Kind:** user-facing text
- **Situation:** #464 replaces "no account deletion feature" in the terms with a sentence about deleting an account. Bump `CURRENT_TERMS_VERSION` or not?
- **Prediction:** no bump (75 %).
- **Peter:** "ok"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464

### 2026-10-09 · Terms: the backups sentence

- **Kind:** user-facing text
- **Situation:** the proposed terms sentence also said when copies in backups are erased. Peter could give the retention or say to drop the sentence.
- **Prediction:** drop or reword it (55 %).
- **Peter:** "I'd drop it, unless it's necessary"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464

### 2026-10-09 · Terms: the deletion text the builder wrote

- **Kind:** user-facing text
- **Situation:** the brief proposed the wording for the terms and the app: an account is "hidden" after the request, and a sentence about backups.
- **Decision:** wrote the deletion text with the word "hidden" and a sentence about backups.
- **Peter:** "I wouldn't use the term hidden… deleted, with 30 days grace period… then deleted forever" · on the backups sentence: "not at all clear"
- **Score:** miss
- **Why it missed:** used the implementation's word (hidden) and a technical sentence; a non-technical reader needs what happens to their account and when.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464, #482
- **Rule:** candidate: user-facing text says what happens to the user, in the user's words, not in the implementation's.

### 2026-10-09 · Link speech for bare addresses

- **Kind:** user-facing text
- **Situation:** #471: how a bare address is spoken ("PR 460", "issue 423", "a link to example.com").
- **Prediction:** accepts as built (75 %).
- **Peter:** "great, ship it as it is"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #471

### 2026-10-09 · Link speech for profiles and saved references: now or later

- **Kind:** product scope
- **Situation:** #471 gives replies the new link speech. Profiles and saved references could get it in the same PR or in a follow-up issue.
- **Prediction:** later, file an issue (55 %); yes, now (35 %).
- **Peter:** "filing would also be ok, but now that we're talking about it, add them pls"
- **Score:** miss
- **Why it missed:** recommended deferring a small addition to the same feature; once Peter looks at the feature, he prefers it complete.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #471

### 2026-10-09 · An iPhone "Delete my account" row now

- **Kind:** privacy
- **Situation:** App Store rule 5.1.1(v) requires in-app account deletion, and #269 was approved. The app has no such row.
- **Decision:** built the iPhone "Delete my account" row and the restore screen now, as an iOS PR from main, to merge after #464. Predicted that Peter accepts (85 %).
- **Peter:** "great"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #269, #482
- **Rule:** Deletion for every account; App Store 5.1.1(v)

### 2026-10-09 · Waitlisted accounts can delete themselves

- **Kind:** privacy
- **Situation:** #482's open question: an account on the waitlist is blocked from most routes, so it could not delete itself.
- **Decision:** exempted `POST /api/account/delete`, its confirmation and the restore routes from the waitlist block in #464; #482 shows the section on the waitlist screen. Predicted that Peter accepts (85 %).
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464, #482
- **Rule:** Deletion for every account; App Store 5.1.1(v)

### 2026-10-09 · X sign-in accounts revoke their sign-in token too

- **Kind:** privacy
- **Situation:** #464 Needs Peter 1: the first build revoked only the token of the bookmark connection. The brief had described the sign-in case as well.
- **Decision:** revoke the session's X sign-in token when deletion is requested (best effort), and show the X fallback note to X-sign-in accounts too, without asking. Predicted that Peter accepts (85 %).
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464
- **Rule:** Peter: "I explicitly asked for revoke"

### 2026-10-09 · X sign-in token revoke: ask or decide

- **Kind:** escalation
- **Situation:** #464 Needs Peter 1: the first build revoked only the token of the bookmark connection; the brief had described the sign-in case as well.
- **Decision:** decided without asking Peter
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464

### 2026-10-09 · Backups must be gone by day 30

- **Kind:** privacy
- **Situation:** #464 Needs Peter 2: deleted accounts must also leave the backups within the 30 days the terms promise. PR #278 (database dump to storage) makes the backups.
- **Decision:** #278 must delete backups by day 30: suggested a 28-day lock and a 28-day lifecycle age, a heuristic because the storage lifecycle can run up to a day late. Commented on #278.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464, #278

### 2026-10-09 · Terms: a plain backups sentence stays

- **Kind:** user-facing text
- **Situation:** Peter said of the backups sentence "I'd drop it, unless it's necessary". The builder found that the backups outlive the promise unless the sentence says so, and that "deleted for good" is otherwise untrue.
- **Decision:** kept a plain sentence, "Copies in our backups are erased within 30 days after that.", after checking the backup retention. Predicted that Peter accepts (60 %) and drops it anyway (30 %).
- **Peter:** kept the sentence in his own rewrite: "Copies in our backups are erased within another 30 days."
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464

### 2026-10-09 · Terms: rewritten in Peter's wording

- **Kind:** user-facing text
- **Situation:** after Peter's correction of the deletion text.
- **Decision:** rewrote the terms text as deleted, 30 days to recover by signing in, then deleted for good. Predicted that Peter accepts (70 %).
- **Peter:** "this sounds like pushing people to recover their account. I'd phrase it like this: … If you change your mind, you can still recover your account within 30 days by signing in; after that it is deleted forever…"
- **Score:** miss
- **Why it missed:** followed his earlier wording closely but put the recovery first, so the sentence read as an invitation to come back. He wants the deletion stated first and the recovery offered to someone who changes their mind.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #464
- **Rule:** candidate: user-facing text says what happens first and offers the way back second.

### 2026-10-09 · An AI reply in someone else's public thread uses no profile

- **Kind:** privacy
- **Situation:** #483: user B asks for an AI reply in user A's public thread. Use B's own profile and notes, or none (as built)?
- **Decision:** none: B's private context would shape a public reply. Reversible and safe. Decided in the reply to Peter instead of asking; predicted that Peter accepts (75 %).
- **Peter:** "i can see some potential further problems, but let's leave it as it is. We'll be thinking more about public discussion on Loore after the Beta release"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #483

### 2026-10-09 · Profile in someone else's public thread: ask or decide

- **Kind:** escalation
- **Situation:** #483: user B asks for an AI reply in user A's public thread. Use B's own profile and notes, or none?
- **Decision:** decided without asking Peter
- **Peter:** "i can see some potential further problems, but let's leave it as it is. We'll be thinking more about public discussion on Loore after the Beta release"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #483

### 2026-10-09 · Cost rows for refused requests stay as logged

- **Kind:** cost
- **Situation:** #488 (refusals): a request the provider refuses before any output has cost rows that are not $0 as logged. The billed categories are not clear yet.
- **Decision:** left the rows as logged, not $0, until the billed categories are clear; reversible, accounting only. Not asked; predicted that Peter accepts (80 %).
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #488, #470

### 2026-10-09 · Cost rows for refused requests: ask or decide

- **Kind:** escalation
- **Situation:** #488 (refusals): a request the provider refuses before any output has cost rows that are not $0 as logged.
- **Decision:** decided without asking Peter
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #488, #470

### 2026-10-09 · No Glean model picker on the iPhone Voice screen

- **Kind:** UX
- **Situation:** #493: the builder had added a Glean model picker to the iPhone Voice screen; on the web, #473 decided that voice and the menu entry use the default.
- **Decision:** removed the picker from the Voice screen to match the web. Not asked; predicted that Peter accepts (65 %) and that he wants a picker in voice on both (30 %).
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #493, #473
- **Rule:** one behaviour across clients (Peter's "card everywhere")

### 2026-10-09 · Glean picker on the iPhone Voice screen: ask or decide

- **Kind:** escalation
- **Situation:** #493: the builder had added a Glean model picker to the iPhone Voice screen; on the web, voice uses the default.
- **Decision:** decided without asking Peter
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #493, #473

### 2026-10-09 · A dead dashboard endpoint is removed

- **Kind:** release/ops
- **Situation:** #489 removes the card fields from the dashboard response. Peter asked "Isn't it dead code?" about `GET /api/dashboard/<username>`, which no client calls.
- **Decision:** removed the endpoint in #489 and in train #495, in the reply to Peter, without asking. Predicted that Peter accepts (85 %).
- **Peter:** "great"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #489, #495
- **Rule:** Fix the root cause

### 2026-10-09 · The app load no longer decrypts the profile

- **Kind:** product scope
- **Situation:** #489 stops sending thread cards on app load. The builder listed "app load still decrypts the profile" under "Not in this PR" as a follow-up. Peter asked why the app load needs the profile at all.
- **Decision:** left the profile decryption on every app load as a follow-up and wrote it down under "Not in this PR".
- **Peter:** "what do we need the profile for when loading the app? Or by profile you don't mean the user profile artifact, but the user settings? Account settings, to be precise?"
- **Score:** miss
- **Why it missed:** a known waste in the same code path was left for later because it was outside the PR's purpose. Once Peter looked at the path, he wanted it gone now, as with the link speech for profiles in #471.
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #489
- **Rule:** candidate: a small, known waste in the code a PR already changes is fixed in that PR.

### 2026-10-09 · A privacy fix joins the merge train

- **Kind:** process
- **Situation:** the privacy fix PR #490 (read replies and proposals) was ready while train #486 was being assembled. Add it to the train or merge it on its own?
- **Decision:** added #490 to train #486 without asking.
- **Peter:** "ok"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-09 (Opus 5.5)
- **Applies to:** #490, #486

### 2026-10-09 · Glean marked ready on unit tests and reviews alone

- **Kind:** testing
- **Situation:** the Glean PRs #473 and #474 were put on the merge train as ready after code reviews and unit tests. Neither the builders nor the keeper had used the feature in a browser. Peter then tried it locally on train #495.
- **Decision:** marked #473 and #474 ready on reviews and unit tests, with no browser pass.
- **Peter:** "overall, this feature seems like untested. Let's remove it from the train so that I can merge the rest."
- **Score:** miss
- **Why it missed:** reviews and unit tests passed, which was read as ready. A feature with a new flow needs one person to use it end to end before it is marked ready, and the first use found six problems (the entries below). Peter also took the account deletion PRs off the train; the new train is #497 and #495 is closed.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473, #474, #493, #495, #497
- **Rule:** candidate: a user-facing feature is used in a browser, with screenshots, before it is marked ready.

### 2026-10-09 · Voice Glean ran as a batch job

- **Kind:** UX
- **Situation:** Peter had decided that Glean runs synchronously and that, after a voice Glean, the screen switches to the text-mode view of the gleaning. In his local test, a voice Glean sat on a spinner and looked like a batch job.
- **Decision:** shipped voice Glean in #473 as the synchronous flow Peter had decided, and marked it ready without trying it.
- **Peter:** "gleaning from voice mode keeps me stuck on that same page with the button displaying a spinner wheel. It looks like it started a batch processing job. We agreed the feature should use sync call, instead. And take me directly to the text mode view of the Glean node."
- **Score:** miss
- **Why it missed:** the likely cause (unconfirmed on Peter's logs) is an inline refresh of a large Community Archive export before the render, which kept the screen waiting. The local log also showed a duplicate `feed_render` insert for the gleaning node, so a "rerun sync" ended in a rollback toast. No one ran a voice Glean with real data.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473, #474
- **Rule:** Problems show

### 2026-10-09 · Rerun buttons on a Glean that is always synchronous

- **Kind:** UX
- **Situation:** #473 left "rerun sync" and a batch rerun on a gleaning, although Glean is synchronous only.
- **Decision:** kept the rerun buttons on the gleaning.
- **Peter:** "I clicked rerun sync (these buttons shouldn't be there once we have only sync version)"
- **Score:** miss
- **Why it missed:** rerun controls were kept for a flow that is only synchronous. The rework removed the buttons and left a rerun API for admins.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473, #474
- **Rule:** Admin tools stay admin tools

### 2026-10-09 · No "Back to Home" under a gleaning

- **Kind:** user-facing text
- **Situation:** #473 put a "Back to Home" link under a gleaning as a way out of it.
- **Decision:** added "Back to Home" under a gleaning, on the candidate rule that every screen has a way home.
- **Peter:** "pls remove the back to home button from the Glean node. There is one in the NavBar, I thought this was just for the mockup, not the real thing"
- **Score:** miss
- **Why it missed:** a candidate rule from the builder's own notes ("every screen has a way home") was applied without a check against the screen. Peter had never confirmed the rule, and he took the link for a mockup element.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** the candidate "every screen has a way home" is not supported.

### 2026-10-09 · Glean and its picker on the Glean entry too

- **Kind:** UX
- **Situation:** #473 showed the Glean menu entry on every own entry except system prompts, pending entries and AI None. Threads started from the Glean card begin with a Glean system-prompt node, so they showed neither the button nor the model picker.
- **Decision:** excluded system prompts from the Glean menu entry and the picker.
- **Peter:** "when I wanted to generate Gleans with a different model and went one level up to the Glean sys prompt, the Glean | glean model picker button wasn't there which it should!"
- **Score:** miss
- **Why it missed:** "not on system prompts" was copied from the other actions. In a Glean thread, the system prompt is the entry the user acts from.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** candidate: actions show where the user's flow needs them, even on prompts.

### 2026-10-09 · The Glean tooltip is Loore's own

- **Kind:** UX
- **Situation:** #473 explained the Glean button with the browser's native `title` tooltip.
- **Decision:** used the native tooltip.
- **Peter:** "the tooltip is not in Loore-style … could we do anything about it? At least the same font color."
- **Score:** miss
- **Why it missed:** a native `title` was used, and no one looked at it in the browser. The rework added a Loore-styled tooltip (`LooreTooltip`).
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** Reuse form patterns

### 2026-10-09 · Gleaning from a normal reflection is hard to find

- **Kind:** UX
- **Situation:** in a Reflect thread, "Glean for this reflection" lived only in the ⋯ menu of an entry.
- **Decision:** put the action in the ⋯ menu only.
- **Peter:** "I also started a new text mode thread and I don't know to get a Glean for it. How have we resolved the problem if the user starts normal reflection, but during/after it they realize they would like to get their Gleans for it?"
- **Score:** miss
- **Why it missed:** a menu entry was treated as discoverable for a new feature on the home page's second card. The next brief asks Peter where the action should live.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473
- **Rule:** candidate: a new main action is visible without opening a menu.

### 2026-10-09 · A sign-in link lasts 15 minutes, not 2 hours

- **Kind:** process
- **Situation:** to let Peter test locally, the builder gave him a magic sign-in link and said it works for 2 hours.
- **Decision:** told Peter the link works for 2 hours without checking the setting.
- **Peter:** "But the link you gave me was already expired (even though newer than 2hrs)"
- **Score:** miss
- **Why it missed:** a number from memory about a different setting. The sign-in token expires after 15 minutes (`MAGIC_LINK_EXPIRY_SECONDS`), and one grep would have shown it.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #473

### 2026-10-09 · Writing stays visible during the 30 days of a deletion

- **Kind:** data safety
- **Situation:** #415 "Needs Peter" 1: when a user deletes their writing, does it stay visible for the 30 days (as built) or disappear at once?
- **Decision:** defaulted to "as built" (the writing stays visible for the 30 days). The item was listed in the PR body but never reached a brief.
- **Peter:** "a soft-delete of everything immediately + real deletion after 30 days. The Cancel deletion button undoing the soft deletion"
- **Score:** miss
- **Why it missed:** the builder's recommendation was "as built". Peter's model of "delete" is that the writing is gone now and can be restored until the 30 days end.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #415, #464, #482
- **Rule:** candidate: deletion hides at once and removes for good after the grace period.

### 2026-10-09 · Writing deletion: the PR's Needs-Peter item was never asked

- **Kind:** escalation
- **Situation:** #415 "Needs Peter" 1: writing visible for the 30 days, or hidden at once.
- **Decision:** decided without asking Peter
- **Peter:** "a soft-delete of everything immediately + real deletion after 30 days. The Cancel deletion button undoing the soft deletion"
- **Score:** miss
- **Why it missed:** the item was listed as "Needs Peter" in the PR body but never reached a brief, so the default applied silently. Item 2 (the admin purge runs at once and cannot be undone) was left out the same way and goes into the next brief.
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #415, #464

### 2026-10-09 · The writing-deletion text

- **Kind:** user-facing text
- **Situation:** #415 and #464 needed a sentence for the dialog and the status of a writing deletion.
- **Decision:** wrote the text for deleting a writing.
- **Peter:** "You can restore your writings safely within 30 days. After that they are deleted forever."
- **Score:** miss
- **Why it missed:** the same pattern as the account text earlier on 2026-10-09: Peter's reframe is one line in the user's words (restore safely, then deleted forever).
- **Source:** Claude Code session 2026-10-09 (Opus 5.5)
- **Applies to:** #415, #464, #482
- **Rule:** candidate: user-facing text says what happens to the user, in the user's words, not in the implementation's.

### 2026-10-13 · A failed voice reply makes a sound

- **Kind:** UX
- **Situation:** on 2026-10-12 Peter was in a voice conversation on the iPhone while driving. OpenAI's TTS hung on several calls in a row, and the audio of two replies failed. The app and the web both ended such a turn with no sound or message, only a red dot for 3 s. Asked whether a failed reply should play the existing error sound in both clients.
- **Prediction:** yes, build it now (70 %); wants more than a sound (a spoken notice, or the phone reading the text) 20 %.
- **Peter:** "Q1 - yes"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #504
- **Rule:** candidate: in voice mode, every failure can be heard

### 2026-10-13 · Shorter wait and more attempts for hung TTS calls

- **Kind:** reliability
- **Situation:** #382's temporary retry gives a TTS call 3 attempts and cancels an attempt after 30 s without data. On 2026-10-12, 15:03–15:19 UTC, 13 of 21 attempts hung with no data, the other 8 ran at normal speed, and three chunks failed every attempt. Before that day every resent call had worked. Proposed: wait at most 10 s for data, allow up to 5 attempts, and let the last one wait 30 s. At that hang rate a chunk would fail about 9 % of the time instead of about 24 %, and the worst-case wait would be 70 s instead of 90 s.
- **Prediction:** accepts as proposed (70 %); accepts with other numbers 20 %; wants to wait 10 %.
- **Peter:** "Q2 - no, wait one more week whether the API health improves"
- **Score:** miss
- **Why it missed:** treated one bad afternoon as enough reason to extend temporary code. Peter waits for the weekly check of #382 to show whether the API's health improves before changing it.
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #382
- **Rule:** candidate: a temporary workaround for a provider's slowness changes only when the weekly check shows a trend, not after one incident

### 2026-10-13 · Shorter wait for hung TTS calls: ask or decide

- **Kind:** escalation
- **Situation:** #382's temporary retry: proposed a 10 s wait and up to 5 attempts after one afternoon of hung TTS calls.
- **Decision:** asked Peter instead of deciding. The builder had planned to decide it as a reliability change inside #382's approved retry, and asked because Peter asked to answer the open questions.
- **Peter:** "Q2 - no, wait one more week whether the API health improves"
- **Score:** hit, deciding alone would have built a change he declined
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #382

### 2026-10-13 · No fallback to `tts-1` when TTS calls fail

- **Kind:** reliability
- **Situation:** when `gpt-4o-mini-tts` fails every attempt, the last attempt could go to OpenAI's older `tts-1` model: the same provider and voice name, but a flatter sound, and the voice would change partway through a reply. After the log showed most attempts answering at normal speed, the builder recommended not now.
- **Prediction:** not now, revisit only if a better retry still loses chunks (65 %); add it now 25 %; never, for voice quality 10 %.
- **Peter:** "Q3 - no"
- **Score:** hit, not built either way
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #382

### 2026-10-13 · Local Loore moves to train #502, with a browser pass first

- **Kind:** testing
- **Situation:** Peter asked whether Glean and account deletion were ready for him to test on local Loore, which still ran main. The builder listed how the switched setup would differ from main's (a local mail catcher, the deletion job once a minute, the new columns, real model calls for Glean). Options: switch now and let the builder use both flows in a browser first (about 20 to 30 minutes), switch now and Peter tests at once, or later.
- **Prediction:** switch now, with the builder's browser pass first (60 %); switch now, and he tests at once (30 %); later (10 %).
- **Peter:** "yes pls, run it with these differences"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #502
- **Rule:** candidate: a user-facing feature is used in a browser, with screenshots, before it is marked ready.

### 2026-10-13 · The admin purge works like the user's own deletion

- **Kind:** data safety
- **Situation:** #415 "Needs Peter" 2, left out of the 2026-10-09 brief and asked in the next one: an admin's "Purge data" deleted everything at once and could not be undone. The brief recommended hiding the data at once, deleting it for good after 7 days, and an "Undo" in the admin panel until then. The alternative was to keep it immediate.
- **Prediction:** accepts the recommendation (55 %); keeps it immediate (30 %); another grace length (15 %).
- **Peter:** "it should definitely work the same as user doing themselves" · "do we only have 7 days there? I think I asked for a month for keeping the writings soft-deleted, then deleted for good."
- **Score:** miss: hiding at once with an undo was right, the 7 days were not.
- **Why it missed:** the brief proposed a separate number for the admin's path instead of reusing the 30 days Peter had already set for the user's own deletion. He wants one deletion flow, whoever starts it. #508 builds it, and also makes the admin's "Delete account" restorable for 30 days.
- **Source:** Voice review in local Loore 2026-10-13 (Opus 5.5)
- **Applies to:** #415, #464, #508
- **Rule:** "Deletion" in `LOORE-ESSENCE.md`; candidate: a deletion an admin starts works like the user's own.

### 2026-10-13 · Writing made during a deletion's 30 days survives

- **Kind:** data safety
- **Situation:** the #415 rework hides a user's writing at once when they press "Delete all my writing", and deletes it for good after 30 days. What the user writes after pressing it was never hidden, so it stays when the hidden writing is deleted. The 2026-10-09 brief listed this as decided, not as a question.
- **Decision:** writing, saves and imports made during the 30 days survive the deletion (the #415 builder's choice, told to Peter in the brief). Predicted that Peter accepts (80 %).
- **Peter:** "great"
- **Score:** not scored: counted once, as the hit in the #415 row "Writing, saves and imports during the 30 days" under "Decided by the builder"
- **Source:** Voice review in local Loore 2026-10-13 (Opus 5.5)
- **Applies to:** #415
- **Rule:** Peter's soft-delete model (2026-10-09)

### 2026-10-13 · Glean in a reflection: a button in the thread's controls

- **Kind:** UX
- **Situation:** in a normal Text-mode thread, the only way to glean was "Glean for this reflection" in the ⋯ menu of an entry, which Peter had not found. Options: A, a Glean button in the thread's top-right controls next to Voice Mode, which gleans from the newest entry (recommended); B, a quiet "Glean" link under Loore's latest reply only; C, keep the ⋯ entry and show a one-time hint.
- **Prediction:** A (50 %); B (30 %); C or other (20 %).
- **Peter:** "A"
- **Score:** hit
- **Source:** Voice review in local Loore 2026-10-13 (Opus 5.5)
- **Applies to:** #473, #506

### 2026-10-13 · Glean by asking

- **Kind:** product scope
- **Situation:** in the same answer, Peter added a way to glean that the brief had not offered.
- **Peter:** "I think we should also add voice controls, ie adding to the agentic prompt. Because the top right buttons - voice mode, gleanings, auto-generate - stay on top, so in a thread that doesn't fit into one screen these won't be visible. If the user asks in text/voice, Loore should be able to append the Glean sys prompt and run a sync call for the default model in one step (multistep)"
- **Score:** not scored: no prediction or decision by the builder; filed as #505.
- **Source:** Voice review in local Loore 2026-10-13 (Opus 5.5)
- **Applies to:** #505

### 2026-10-13 · The iPhone's deletion notice goes in the updates sheet

- **Kind:** UX
- **Situation:** #500, filed by the builder after the 2026-10-09 review: while a writing deletion waits, the iPhone app shows nothing about it, so a user who deleted their writing on the web sees an empty app. The issue proposed the web's status bar for the app.
- **Decision:** proposed the web's status bar in the app, with the same texts and "Restore my writing".
- **Peter:** "what is meant by the Status bar mentioned in the issue? I'd display the info & option to restore in the changelog UI"
- **Score:** miss
- **Why it missed:** the web's surface was copied to the app without checking what the app already has for notices. Peter chose the updates (changelog) sheet the app already shows.
- **Source:** Voice review in local Loore 2026-10-13 (Opus 5.5)
- **Applies to:** #500

### 2026-10-13 · No model picker beside the reflection thread's Glean button

- **Kind:** UX
- **Situation:** #506 adds the Glean button to a reflection thread's top-right controls (Peter's option A). On 2026-10-09 Peter had asked for the model picker wherever Glean is offered, and the rework had put it beside the Glean button in every thread.
- **Decision:** built the button without a picker, "same as the ⋯ entry", which uses the default model.
- **Peter:** cited in the coordinator's check, from his decisions of 2026-10-09: "we'll need a model picker for everyone, with default selected based on the user's default model's provider" · "the Glean | glean model picker button wasn't there which it should!"
- **Score:** miss: corrected by the coordinator before the review; the picker was added in #506.
- **Why it missed:** the new button was compared with the ⋯ menu entry, which has no picker, instead of with the other Glean buttons, which all have one.
- **Source:** Claude Code session 2026-10-13; the decision is the #506 builder's (Sonnet 5.5)
- **Applies to:** #506, #473
- **Rule:** a model picker beside every Glean button (Peter, 2026-10-09)

### 2026-10-13 · The Glean tooltip's wording

- **Kind:** user-facing text
- **Situation:** the tooltip of the Glean button in a thread, on the web and the iPhone.
- **Decision:** wrote "Loore reads today's Community Archive tweets and shows you the few worth your time, from what you said in this thread."
- **Peter:** "the tooltip for the glean button's wording in a thread … needs changing to: (...) and shows you those relevant for this thread."
- **Score:** miss
- **Why it missed:** the text described the result as a judgement of value ("the few worth your time"). Peter's wording says only what Loore shows: the tweets relevant for this thread.
- **Source:** Claude Code session 2026-10-13; the text is #473's (Opus 5.5)
- **Applies to:** #473, #506

### 2026-10-13 · The gleaning's text was hard to read

- **Kind:** UX
- **Situation:** Loore's note on each pick in a gleaning was set in Cormorant Garamond at 1.15rem across the full width, about 200 characters a line, as in the mockup of 2026-10-09.
- **Decision:** set the note in the headings' display font at body size, full width.
- **Peter:** "The font for the body of the recommendation is hard to read"
- **Score:** miss
- **Why it missed:** Peter had approved the mockup as a whole on 2026-10-09; at real length and full width, the display font at body size was hard to read. No one read a full gleaning in the browser before he did.
- **Source:** Claude Code session 2026-10-13; the design is #473's (Opus 5.5)
- **Applies to:** #435, #473

### 2026-10-13 · Newsreader for the gleaning's text

- **Kind:** UX
- **Situation:** the builder put candidate fonts for the gleaning's note side by side on local Loore, without committing. The comparison also offered a shorter line (70 characters); the line stays full width.
- **Prediction:** EB Garamond or Newsreader (no confidence recorded).
- **Peter:** "let's go with Newsreader"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #473, #502

### 2026-10-13 · Home cards: a Voice | Text switch, on the iPhone too

- **Kind:** UX
- **Situation:** for a user who gleans, the Reflect and Glean home cards (#474) had two separate buttons each (Voice, Text); the cards were not clickable and did not glow, and Share was stretched across its own row. Peter proposed Voice and Text as a remembered mode selector per card, with the whole card clickable and glowing like the old cards, and asked for advice. The builder advised: yes, with one joined Voice | Text switch, no glow while the pointer is on the switch, the choice remembered per card in the browser, the cards at their old size and Share one card wide and centred; and said that the iPhone app isn't affected.
- **Prediction:** accepts as advised (70 %); accepts, but with the choice kept across devices as an account setting (15 %); prefers another design (15 %).
- **Peter:** "in browser yes, Reflect and Glean separately yes, but what do you mean iPhone app unaffected? It should remember its own choices"
- **Score:** partial: the web design as advised; the iPhone left out.
- **Why it missed:** the change was treated as web-only because Peter described the web page. He expects the iPhone app to behave the same; #512 built it there.
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #474, #510, #512
- **Rule:** one behaviour across clients

### 2026-10-13 · The Voice | Text switch as previewed

- **Kind:** UX
- **Situation:** Peter asked for a quick preview of the switch: one pill with two halves, the chosen half highlighted as the web's Voice and Text buttons are on hover, on cards that start the chosen mode.
- **Decision:** drew the switch and the cards in a preview page, built afterwards on the web and the iPhone.
- **Peter:** "I love the preview"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #510, #512

### 2026-10-13 · No hint line under the home question

- **Kind:** user-facing text
- **Situation:** the same preview had a line under the home question: "The switch picks the mode. The card starts it."
- **Decision:** added that line to explain the switch and the card.
- **Peter:** "I'd just leave out the "The switch picks the mode. The card starts it.""
- **Score:** miss
- **Why it missed:** the line explained how the controls work, the pattern of the texts Peter corrected on 2026-10-09; he wants the controls without an explanation.
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #510, #512

### 2026-10-13 · "Twitter ↗", not "Open on X"

- **Kind:** user-facing text
- **Situation:** the tweet card, in gleanings and in other replies, has a link to the tweet on X, next to the arrow that marks a link out of Loore. Its label came from the mockup Peter approved on 2026-10-09.
- **Decision:** labelled the link "Open on X".
- **Peter:** "One tiny detail, could we change the "Open on X" text to just "Twitter" plus the up/right arrow which is there already now."
- **Score:** miss
- **Why it missed:** the label used a verb and X's current name. Peter wants only the name Loore uses elsewhere ("Twitter bookmarks"), with the arrow that already shows the link leaves Loore.
- **Source:** Claude Code session 2026-10-13; the text is #473's (Opus 5.5)
- **Applies to:** #473, #502

### 2026-10-13 · The reference page shows the gleaning's card, not X's embed

- **Kind:** UX
- **Situation:** a tweet's reference page embedded X's widget, which Peter called "very out of style for Loore". He asked for Loore's stored text, consistent with the gleanings and clearly different from the user's own entries, and for three options side by side. A: the gleaning's tweet card at page size (a full border, no accent rail, the text in Newsreader; recommended). B: a cited passage without a card. C: an inset clipping, with Loore's controls outside it.
- **Prediction:** A (45 %); B (30 %); C (15 %); a mix or another design (10 %).
- **Peter:** "I like the A. The pick, enlarged."
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #502

### 2026-10-13 · Option A for every kind of reference

- **Kind:** UX
- **Situation:** Peter asked whether other kinds of reference, such as saved pages, need the new format too: "If not, that's ok".
- **Decision:** applied A to every kind of reference (tweets, pages, videos) on the web and the iPhone, with no tweet embed and the YouTube player kept; told Peter instead of asking. Predicted that he accepts (80 %).
- **Peter:** "Ok. The font color on prod references for Pages is different than user's private node, so it's clearly different. But I'm gonna wait what you build and then review" · on 2026-10-14: "the page type reference looks beautiful, thanks"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 and 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-13 · Option A for every kind of reference: ask or decide

- **Kind:** escalation
- **Situation:** Peter asked whether other kinds of reference need the new format too.
- **Decision:** decided without asking Peter
- **Peter:** "the page type reference looks beautiful, thanks"
- **Score:** hit
- **Source:** Claude Code session 2026-10-13 (Opus 5.5)
- **Applies to:** #502

### 2026-10-14 · The top-right Glean picker in the controls' font

- **Kind:** UX
- **Situation:** the model picker beside the top-right Glean button (#506) used the style of the picker in the action row (14 px), larger than the other top-right buttons (0.78rem).
- **Decision:** copied the action row's picker style for the top-right picker.
- **Peter:** "The top right Glean model selector's font in a non-glean thread is too big, could you pls make it match the other fonts on the top right buttons?"
- **Score:** miss
- **Why it missed:** the style was copied from where the picker already existed instead of matched to the controls it sits with, and the change was checked only in unit tests, not in a browser.
- **Source:** Claude Code session 2026-10-14; the decision is the #506 builder's (Sonnet 5.5)
- **Applies to:** #506

### 2026-10-14 · The picker's list stays inside the window

- **Kind:** UX
- **Situation:** the same picker sits at the right edge of the window. Its list opened to the right, so the model names did not fit and the page moved sideways while the list was open.
- **Decision:** placed the picker at the right edge with the list opening in its usual direction.
- **Peter:** "when I click on the model, the drop down model names don't fit and shift the whole view to the left. And when I select, it shifts back to the right. Weird UX. Could you pls fix it?"
- **Score:** miss
- **Why it missed:** no one opened the picker in a browser at that position. The list now opens to the left when there is no room on the right, and a long model name ends in an ellipsis.
- **Source:** Claude Code session 2026-10-14; the decision is the #506 builder's (Sonnet 5.5)
- **Applies to:** #506

### 2026-10-14 · Glean's default model: GPT-5.6 Luna for every provider while it is tested

- **Kind:** cost
- **Situation:** Glean's default model followed the provider of the user's chat model: Haiku 5.5 for Anthropic users (Peter, 2026-10-09) and the Read default for OpenAI users, and a default never crossed providers. Peter had tested voice Glean locally.
- **Peter:** "Glean voice now works great. I'd like to set the default model to luna 5.6, even for claude users for this testing phase. It's just the best model for Glean we have, and by far. We'll be testing more models, especially haiku 5.5. Pls leave the machinery for honoring the provider, just change the default model for both providers to luna 5.6 for now."
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #435, #473, #502
- **Rule:** Peter's, proposed for `LOORE-ESSENCE.md` as "Glean's default model, while Glean is tested": an exception to "A user's model is theirs" for Glean's default only; the user sees the model in the picker and may choose another. It replaces the default of the entry "The default Glean model for Anthropic users" (2026-10-09).

### 2026-10-14 · Only admins change the window or scope of `{ca_tweets}`

- **Kind:** product scope
- **Situation:** the Glean prompt uses `{ca_tweets?days=1}`. The placeholder also takes a longer window (`days`, up to 3) and a `scope`. #435's review allowed these options in read prompts without tying them to who runs the prompt. Typing `{ca_tweets}` and editing read prompts were already admin-only (#473), so no other user could reach the options.
- **Decision:** accepted the options in any read prompt.
- **Peter:** "I think only admins should be allowed to use a different number than 1. Same with other modifiers for that keyword, if we have some."
- **Score:** miss
- **Why it missed:** the options were judged by who can edit a prompt. Peter wants the limit on the options themselves. For anyone but an admin, a `{ca_tweets}` other than the default is now refused before the reply is created and again when it runs, a second check next to the prompt rule.
- **Source:** Claude Code session 2026-10-14; the decision is #473's review (Opus 5.5)
- **Applies to:** #435, #473, #502
- **Rule:** admin tools stay admin tools

### 2026-10-14 · No tooltip on the voice screen's Glean button

- **Kind:** UX
- **Situation:** on the voice screen, the Glean button under the record button showed Loore's tooltip: what Glean finds, or that Glean waits for Loore's reply.
- **Decision:** gave the voice screen's Glean button the tooltip, as in threads.
- **Peter:** "let's hide the tooltip on the glean button in voice mode glean"
- **Score:** miss
- **Why it missed:** the tooltip Peter asked to be Loore-styled in threads (2026-10-09) was also put on the voice screen. He wants the voice screen's button without it; screen readers still get the description.
- **Source:** Claude Code session 2026-10-14; the decision is #473's (Opus 5.5)
- **Applies to:** #473, #502

### 2026-10-14 · Gleaning from saved references: a question issue

- **Kind:** product scope
- **Situation:** gleanings pick from the day's Community Archive tweets only.
- **Peter:** "another thing I'd like you to file an issue for: should we add user's saved references to the set of items the gleanings are selected from?"
- **Score:** not scored: no prediction or decision by the builder; filed as #515 with the open questions (which references, how many, the cost of decrypting them, opt-in, display).
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #515

### 2026-10-14 · Opening a reference page marks it read

- **Kind:** UX
- **Situation:** #473 decided that opening a reference page does not count as reading it, by the rule that only a shown Read counts as opened (#405). Peter opened a gleaned tweet's page from the gleaning's card.
- **Decision:** opening a reference page does not mark it read.
- **Peter:** "looks like clicking the quote, which takes me to the external reference site on Loore, doesn't mark the gleaning as read. I think it should. Shouldn't it?"
- **Score:** miss
- **Why it missed:** a rule for measuring Reads (#405) was applied to the user's read mark on a tweet. For Peter, opening the tweet's page in Loore is reading it.
- **Source:** Claude Code session 2026-10-14; the decision is #473's (Opus 5.5)
- **Applies to:** #473, #502
- **Rule:** candidate: opening a reference's own page counts as reading it.

### 2026-10-14 · Read on open, from anywhere

- **Kind:** UX
- **Situation:** after that correction, the builder made every open of a reference page by its owner mark it read: from a gleaning, and also from the References list and from search, on the web and the iPhone. Peter was told, then asked whether it should hold from anywhere or only from a gleaning.
- **Prediction:** keeps "from anywhere" (80 %).
- **Peter:** "ok, good"
- **Score:** hit
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-14 · Separate verdicts for the intro and the tweet: two states per part

- **Kind:** UX
- **Situation:** for each pick, a gleaning shows Loore's paragraph introducing the tweet and the tweet's card, with one ⊕ ⊖ pair on the card. Peter wanted testers to judge the paragraph apart from the tweet and asked for a mockup; he expected four icons per pick to be too many. In the mockup's option B, one pair opens to rate the parts, and narrowing a verdict to one part gave the other part the opposite verdict.
- **Decision:** designed B with two states per part: a part not rated good was rated bad.
- **Peter:** "I think I like the UX of B the most, but it's logically wrong. It assumes binary logic - not good means bad. But that's not the case, we have three options: good, no feedback, bad. No feedback is important, because it covers the wide range of gleanings that are just okayish. Neither great, nor terrible. Would it be possible to use the B's UX, but with this three options logic? If not, I'd go with C"
- **Score:** miss
- **Why it missed:** a verdict on one part was read as implying the opposite for the other. An untouched pick is neutral (2026-10-01), and that holds for each part.
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502
- **Rule:** "Recommend fewer, better" in `LOORE-ESSENCE.md` (an untouched pick is neutral)

### 2026-10-14 · Three states for each part

- **Kind:** UX
- **Situation:** B reworked: one pair at rest; a tap gives both parts that verdict and opens the pair into two, each part good, unrated or bad; tapping a lit glyph clears it, and when both parts are cleared the pair closes again.
- **Prediction:** accepts it (65 %); option C (25 %); other (10 %).
- **Peter:** "B is perfect now, thx!"
- **Score:** hit
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-14 · A verdict on the intro keeps none of the intro's text

- **Kind:** privacy
- **Situation:** with B approved, Peter asked what is stored with each verdict. The tweet's verdict is stored with the tweet's id, so it can be counted which tweets were rated good or bad.
- **Peter:** "for the tweet feedback, we are logging the tweet id as well, right? So we can look which tweets were graded good, and which bad. What's the case with the point? Because the point can contain private info - it's generated by a model which has access to the user's profile and intentions, so we shouldn't be tracking the contents of the point"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502
- **Rule:** Peter's, proposed for `LOORE-ESSENCE.md` as "A verdict on an intro keeps none of the intro": a verdict on the intro stores where it was given (the gleaning and the pick) and its value, never a copy, hash or excerpt of the intro's text.

### 2026-10-14 · "The intro", not "the point"

- **Kind:** user-facing text
- **Situation:** the opened pair labelled the two parts "The point" and "The tweet".
- **Decision:** called Loore's paragraph introducing the tweet "the point".
- **Peter:** "could we call it "the intro" instead of "the point"? I think it will be clearer what it refers to"
- **Score:** miss
- **Why it missed:** the name described what the paragraph says. Peter chose a name for its place in the gleaning, before the tweet, which tells the user which part they rate.
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502
- **Rule:** candidate: user-facing text says what happens to the user, in the user's words, not in the implementation's.

### 2026-10-14 · The split verdicts go into train #502

- **Kind:** process
- **Situation:** build the split verdicts into train #502, so that the testers' first gleanings collect both verdicts, or as their own PR after #502? Recommended: in the train.
- **Prediction:** in the train (60 %); their own PR after #502 (40 %).
- **Peter:** "yes pls, build it into this train"
- **Score:** hit
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-14 · The next Glean sees the intro verdicts

- **Kind:** product scope
- **Situation:** the next Glean in a thread sees the user's verdicts on the earlier tweets. Should it also see the verdicts on the intros? Recommended yes, built unless Peter said no.
- **Prediction:** yes (70 %); no, or not while models are being compared (30 %).
- **Peter:** "ok, good"
- **Score:** hit
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-14 · Glean waits for the deletion review

- **Kind:** release/ops
- **Situation:** Peter wanted Glean on prod that day, switched off except for one tester, and would review account deletion the next day. Train #502 holds the deletion PRs (#415, #464, #482, #508) with Glean built on top of them, and deletion has no switch, so merging the train ships it live. Options: (A) wait and merge the whole train after the deletion review; (B) split off a Glean-only train that day, with deletion merged on top later; (C) put deletion behind a switch (not recommended: its row-hiding hook runs on every query anyway). Recommended A unless a day mattered.
- **Prediction:** A (45 %); B (45 %); C (10 %).
- **Peter:** "ok, let's put off the merge to tomorrow"
- **Score:** hit
- **Source:** Claude Code session 2026-10-14 (Opus 5.5)
- **Applies to:** #502

### 2026-10-15 · The Log shows another user's public reply after the author deletes a public thread

- **Kind:** privacy
- **Situation:** #516, found by Peter in his local test of #502. When a user deletes a public thread that has a live reply, the Log's rule for deleted roots with a live reply (`backend/routes/log.py`) kept the root's place in the Log, so another user's public reply showed in the deleter's Log. The rule came with soft delete (#121). The builder of the public forum (#229, a8eda698, 2026-07-02) extended it to public roots, a builder choice that was never put to Peter. The Log is meant to hold private entries only.
- **Decision:** let the rule for deleted roots with a live reply take public roots too.
- **Peter:** "deletetest's Log doesn't show the public node, because Log is supposed to show only private entries ... hrosspet's public answer under deletetest's public node appears in deletetest's Log. It shouldn't, it's public."
- **Score:** miss
- **Why it missed:** a rule written for private threads was widened to public roots when the public forum was built, without checking what the Log is for. The builder could have seen at the time that the Log holds private entries only. Fixed in the train (88cdcd58), and refined in cb4fc3e3 so that the user's own private replies under a deleted public root still show.
- **Source:** Claude Code session 2026-10-15 (Opus 5.5); the decision is #229's (2026-07-02)
- **Applies to:** #516, #229, #121, #502
- **Rule:** the Log shows private entries only

### 2026-10-15 · The #516 fix goes into train #502

- **Kind:** process
- **Situation:** after Peter found #516, the builder offered two places for the fix: into train #502 now, or a separate PR after the merge.
- **Prediction:** into the train (60 %); a separate PR after the merge (40 %).
- **Peter:** "yes pls"
- **Score:** not scored: his answer approved the fix and did not choose between the two places. The builder put it in the train.
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #516, #502

### 2026-10-15 · Delete all my writing again while a deletion waits

- **Kind:** data safety
- **Situation:** while the 30 days of a writing deletion run, the "Delete all my writing" button was hidden, so writing made after the first click could not be deleted. Peter asked: "while the 30 day grace period is running for a user, they don't have the option to delete their writings ... Should the deletion period be extended to the user's writing created after the last button click? And should the new 30 day period apply only to the newly deleted nodes, or to all nodes, including the ones deleted earlier? Should the user be able to separately undo different deletions?" The builder recommended: (a) show the button again while a deletion waits, and it hides the newer writing too; (b) one date: everything moves to 30 days after the latest click (precedent: an account deletion that takes over a waiting writing deletion sets one new date); (c) one Restore for everything; (d) not in this train, file an issue.
- **Prediction:** (b) 55 %; (c) 70 %; (d) 70 %.
- **Peter:** "I'd like it fixed in this train. Otherwise pls go with your recommendations"
- **Score:** hit + hit + hit + miss: (a), (b) and (c) as recommended; (d) was not.
- **Why it missed:** Peter wants a gap he finds while testing a train fixed in that train, not deferred as rare. Built in 1f5ef085; Peter tested it locally: "the delete again works".
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #415, #502
- **Rule:** candidate: a gap Peter finds while testing a train is fixed in that train unless it is large.

### 2026-10-15 · Poll answers go with "Delete all my writing"

- **Kind:** data safety
- **Situation:** the #464 builder chose that a writing deletion also deletes the user's poll answers. The builder raised it to Peter as a finding from the 2026-10-13 browser pass.
- **Decision:** the #464 builder's choice, kept: poll answers are deleted by a writing deletion. Predicted that Peter accepts.
- **Peter:** "yes to both" (yes meaning keep it)
- **Score:** hit
- **Source:** Claude Code session 2026-10-15 (Opus 5.5); the decision is #464's
- **Applies to:** #464, #502

### 2026-10-15 · The updates popup over the deletion pages

- **Kind:** UX
- **Situation:** a finding from the builder's browser pass of 2026-10-13: the "While you were away" popup opened over the account-deletion confirmation page and right after a restore. Peter confirmed that he saw it.
- **Decision:** fixed it in the train without asking, following the same-day preference of the entry "Delete all my writing again while a deletion waits": a page load that starts on the confirmation or restore page doesn't show the popup, and a one-time marker skips it on the reload after either restore (d378a0aa, e5e7bd0d).
- **Peter:** "yes to both" · on how it would change: "the popup shows on every app relaod if there is anything new from the dev update... how would you like to change it?" The builder explained that the general rule stays (#207: unread items show on every app open until "Got it").
- **Score:** hit: no objection.
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #207, #502

### 2026-10-15 · The updates popup over the deletion pages: ask or decide

- **Kind:** escalation
- **Situation:** the popup opened over the account-deletion confirmation page and right after a restore.
- **Decision:** decided without asking Peter
- **Peter:** no objection.
- **Score:** hit
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #502

### 2026-10-15 · A rare case the review found: fix it after all

- **Kind:** data safety
- **Situation:** the review of the train found that the second "Delete all my writing" button stays hidden when the user's only unhidden writing is an AI reply under an entry they deleted on its own.
- **Decision:** the coordinator left it (rare; writing anything new shows the button) and told Peter.
- **Peter:** "pls fix this as well"
- **Score:** miss
- **Why it missed:** in a deletion flow Peter wants the button to be right in every case he can see, not just the common one. Fixed in the train by a separate commit. The decision is the coordinator's judgement that Peter corrected, not a reviewer finding.
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #415, #502
- **Rule:** candidate: a gap Peter finds while testing a train is fixed in that train unless it is large.

### 2026-10-15 · Glean leaves out the old Reflect and Orient prompts too: stopped

- **Kind:** product scope
- **Situation:** after train #502 shipped, Peter pointed out that a Glean session can start from a reflection whose root is the agentic prompt, so the gleaning model (GPT-5.6 Luna for every user while Glean was tested) might get raw sessions, recent context and artifacts. His rule: "detecting the agentic prompt in the session history for a Glean request and skipping that node (not breaking there, there can be more history before the sys prompt that should go into the context)". The check found the rule already built in #307: a read's chain leaves out the Voice and text-mode prompts and keeps the history before them. Only the old Reflect and Orient prompts were not left out, and a builder was started on a PR off main to leave them out too.
- **Decision:** started the fix for the old Reflect and Orient prompts without asking.
- **Peter:** "pls stop that agent, this is a very edge case. Nobody has been using the old prompts for a long time"
- **Score:** miss. The agent was stopped before any commit; no branch or PR was made.
- **Why it missed:** the gap was closed for completeness without checking whether anyone still uses those prompts. Peter doesn't spend work on paths nobody uses.
- **Source:** Claude Code session 2026-10-15 (Opus 5.5)
- **Applies to:** #307, #473, #502
- **Rule:** Peter's: a Glean's context skips the agentic prompt and keeps the history before it (as #307 built it).

### 2026-10-16 · Profile chapters on the iPhone too

- **Kind:** product scope
- **Situation:** #517 gave profile audio chapters in the web player, with a new backend route for a profile's chapter list. The iPhone app skips the chapter request for profiles on purpose, so it would still show none. The fix is one line in the app, and the app already treats a missing chapter list as "no chapters". Asked whether to add that line to #517, recommending yes; without an answer, #517 would stay web-only.
- **Prediction:** add it (75 %).
- **Peter:** "oh, I also merged 517. What's up with the iOS line?" · after the simulator run: "520 merged"
- **Score:** hit: he merged #517 before answering, then asked for the line, which came as its own PR (#520). The place differs from the recommendation only because of the merge order.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #517, #520

### 2026-10-16 · A TTS answer with no playable audio is resent

- **Kind:** reliability
- **Situation:** a profile's audio failed on production. One chunk came back from the TTS service with no playable audio, probably an empty answer with status 200. Loore decoded it without a check (unchanged since #9), so the whole job failed at once with no resend, and the speaker icon kept spinning with no message, asking the server again every 3 s. Every kind of Loore audio can fail this way. The resend set chosen in #383 (slow calls, cut-off calls, errors the SDK retries) did not cover it; #383 was built for the failure seen then, slow calls, and no empty answer had been seen in Loore, so no miss is logged against #383.
- **Decision:** had a builder fix it without asking (#519): an empty or undecodable answer is resent within the existing cap of 3 attempts. When every attempt fails, the speaker icon stops spinning, the audio already made plays to its end, then the #504 error sound plays and a message says that a retry starts from the beginning. Two gaps were left out and offered as issues: chunks billed before a failure get no cost record, and the iPhone app says nothing when TTS fails.
- **Peter:** "merged 519"
- **Score:** hit: merged without correction. The builder's own choices inside the PR are rows in "Decided by the builder".
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #519, #383, #504
- **Rule:** Problems show; fix the cause

### 2026-10-16 · A TTS answer with no playable audio is resent: ask or decide

- **Kind:** escalation
- **Situation:** a chunk with no playable audio failed a profile's audio job, and the speaker icon kept spinning with no message.
- **Decision:** decided without asking Peter
- **Peter:** no objection; "merged 519"
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #519

### 2026-10-16 · The iOS line checked only by parsing the Swift file

- **Kind:** testing
- **Situation:** #520 removes the iPhone app's exception that skipped chapters for profiles: 2 lines changed, 8 removed. The builder checked that the changed Swift file parses, did not build the app or run it on a simulator or phone, and offered the PR for merging with that limit stated.
- **Decision:** a parse check was enough for a change this small.
- **Peter:** "pls do run it on simulator"
- **Score:** miss
- **Why it missed:** judged by the size of the diff. Peter wants an app change run in the app before he merges it, however small. The simulator run then showed the profile's chapters with the PR's build and none with main's, and he merged.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #520
- **Rule:** candidate: an iPhone app change is run on the simulator before it is offered for merging

### 2026-10-16 · No separate review for the two-line iOS PR

- **Kind:** process
- **Situation:** the rule is that a second agent reviews each PR an agent makes. #520 changes 2 lines in the iPhone app.
- **Decision:** skipped the separate review because the change is so small, and said so.
- **Peter:** "fine"
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #520

### 2026-10-16 · Word import: build it now

- **Kind:** product scope
- **Situation:** Peter asked "how difficult would it be to add an option to import docx documents?" The builder estimated a small job (about 300 lines with tests) on the existing Markdown import path, noted that nobody had asked for it in an issue and that the intent doc doesn't mention it, and asked whether to build it now or file an issue.
- **Prediction:** build now (55 %); file an issue (45 %).
- **Peter:** "pls build now"
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #521

### 2026-10-16 · Word import: the four defaults

- **Kind:** product scope
- **Situation:** with the build question, the builder asked four choices, each with a recommendation that would be built if Peter said nothing: (1) a 40-page thesis with chapter headings becomes one thread with a node per chapter, not one long node cut every 100,000 characters; (2) .docx files are accepted inside a zip too, mixed with Markdown files (Google Takeout exports Docs as .docx); (3) the node gets the document's "modified" date, as Markdown import does; (4) a paper the user didn't write is imported as their own entry, as Markdown is, with no References option in the first version.
- **Prediction:** (1) a node per chapter (70 %); (2) zips accepted (60 %); (3) the modified date (70 %); (4) their own entry (60 %).
- **Peter:** "pls build now" (no answer to the four) · "merged 521 and 522"
- **Score:** hit + hit + hit + hit: he didn't answer the four, the recommendations were built as the defaults, and he merged #521 without changing them.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #521

### 2026-10-16 · Profile chapters didn't appear: profiles use ### headings

- **Kind:** testing
- **Situation:** #517 added a chapter route for profile audio and chapter loading in the web player. The builder's brief asked it to verify that profile audio chunks carry chapter data. It checked that the profile path records section titles, as the node path does, and concluded that audio generation needed no change. But TTS started a new chapter only at `#` and `##` headings, and generated profiles use `###` for their sections, so a whole profile was one section, and one section shows no chapters. The tests wrote audio chunks with section data straight into the database, so cutting a real profile's text into sections was never run.
- **Decision:** "no change to audio generation was needed: profile chunks already record which section they belong to" (#517).
- **Peter:** "One thing for the profile chapters TTS: profile uses ###, not ##, so chapters don't register. Or is it only because the TTS is already generated on my profile? So they still don't show up on prod"
- **Score:** miss
- **Why it missed:** the check stopped at the data fields and was never run against a real generated profile. The builder could have seen it before #517 merged: the agent that diagnosed the TTS failure that morning reported that the local profiles have a single section (`###` headings only), and the coordinating builder didn't connect it to #517. Fixed in #522 (next entry).
- **Source:** Claude Code session 2026-10-16 (Opus 5.5); the decision is #517's
- **Applies to:** #517, #522
- **Rule:** candidate: a feature for one kind of content is checked on a real example of that content before it is marked ready

### 2026-10-16 · Chapters at the repeated ### level, for all text

- **Kind:** reliability
- **Situation:** profile chapters didn't appear because TTS split chapters only at `#` and `##`, and generated profiles use `###`. Two ways to fix it: a special case for profiles, or a rule for all text.
- **Decision:** had a builder fix it without asking (#522): stored TTS picks the chapter level from the text. Text with two or more `#`/`##` headings is split as before, so nothing changes where chapters already worked; otherwise the highest level from `###` to `######` that appears at least twice becomes the chapter level. It applies to nodes and references too, not only profiles. Told Peter that limiting it to profiles would be a small change. Audio made before the fix has to be generated again to get chapters.
- **Peter:** "merged 521 and 522"
- **Score:** hit: merged without correction.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #522, #517
- **Rule:** Fix the cause, not what is shown

### 2026-10-16 · Chapters at the repeated ### level, for all text: ask or decide

- **Kind:** escalation
- **Situation:** profile chapters didn't appear because TTS split chapters only at `#` and `##`, and generated profiles use `###`.
- **Decision:** decided without asking Peter
- **Peter:** no objection; "merged 521 and 522"
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #522

### 2026-10-16 · Issue #518: the duplication fix now, the memory cleanup later

- **Kind:** product scope
- **Situation:** issue #518, filed at Peter's request: the AI keeps adding to the memory artifact and nothing ever shortens it, and the raw window of recent writing in the agentic prompt held copies of earlier sessions' prompts and profiles, with memory and intentions filled into those copies again. The builder asked (A) whether to build the duplication fix now as its own PR, recommending yes. After Peter's production numbers came in, it asked again, together with (B): build the memory cleanup next, with the issue's defaults (a Batch job with each profile update that never removes names, dates or commitments and keeps the user's edits), recommending yes and arguing that the cleanup matters as much as the fix.
- **Prediction:** (A) yes (80 %); (B) yes (55 %), wants to go through B's open questions first (45 %).
- **Peter:** "yes, pls, fix the duplication bug which doesn't require product decisions. But leave the other options discussed in the issue for later"
- **Score:** hit + miss: (A) as recommended, built as #523; (B) and the issue's other options wait.
- **Why it missed:** Peter separates a fix that needs no product decision from a change that does. The cleanup decides what memory keeps, and the builder's argument about its size didn't move it ahead of that discussion.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #518, #523
- **Rule:** candidate: a bug fix that needs no product decision is built now; a change with open product questions waits until Peter has gone through them

### 2026-10-16 · The causes of a thin raw window that #523 leaves go into an issue

- **Kind:** product scope
- **Situation:** #523 removed the copies from the raw window and one cause of an empty window. Two causes remain: deleted entries still count against the window's 10k-token budget until they are purged, and a session longer than the budget has its first entry outside the window, so it shows nothing. Asked whether to file them as an issue for later, recommending yes. Two offers from #519 were also open: chunks billed before a TTS failure get no cost record (and a retry pays for them again), and the iPhone app says nothing when TTS fails.
- **Prediction:** file an issue (65 %); add it to #523 (25 %); leave it in the PR's notes (10 %).
- **Peter:** "523 merged, yes pls file the issues"
- **Score:** hit. "The issues" was taken to cover the two #519 offers too, which had no prediction.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #523, #518, #519

### 2026-10-16 · A tester's Word import failed with a generic error: fixed without asking

- **Kind:** reliability
- **Situation:** after #521 shipped, a tester on Android got "Error analyzing import file" for a Word document. The likely causes: the upload hit the shared 60 s client timeout (the document had photos, and the server never reads image bytes), or the connection dropped. A few unusual files also made the server answer with an HTML 500, and the same file couldn't be picked again after an error.
- **Decision:** had a builder fix it without asking, before the cause was confirmed (#528): pictures are stripped in the browser before upload, the upload gets its own timeout and progress, each kind of failure gets its own message, and unusual files get a readable error instead of a 500. Predicted that Peter accepts (80 %); "wait for the logs first" (15 %).
- **Peter:** no objection; merged #528 unchanged.
- **Score:** hit. The PR's own choices are rows in "Accepted by merge".
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #528, #521
- **Rule:** Problems show; fix the cause

### 2026-10-16 · A tester's Word import failed with a generic error: ask or decide

- **Kind:** escalation
- **Situation:** a tester's Word import ended in a generic error, with several likely causes and none confirmed.
- **Decision:** decided without asking Peter
- **Peter:** no objection; merged #528 unchanged.
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #528

### 2026-10-16 · PDF import: build it now

- **Kind:** product scope
- **Situation:** a tester asked for .doc and PDF import, and Peter asked how hard it would be. The builder estimated PDF as a medium-small job (a pure-Python parser; layout partly lost; chapters from the PDF's bookmarks; no text in scanned PDFs) and old .doc as not worth it (a heavy converter for an untrusted binary format), and asked whether to build PDF import now.
- **Prediction:** build now (60 %).
- **Peter:** "I like your 4 recommendations, pls build it"
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #529

### 2026-10-16 · PDF import: whose writing, old .doc files, scanned PDFs

- **Kind:** product scope
- **Situation:** with the build question, three choices, each with a recommendation: (1) for a PDF, the confirm step asks whose writing it is, and "someone else's" saves it as a Reference instead of the user's entries; (2) an old .doc file gets a clear "save it as .docx" message, with no conversion; (3) no text recognition for scanned PDFs in the first version.
- **Prediction:** (1) the choice in the confirm step (55 %; own entries only 25 %, References only 20 %); (2) the message (75 %); (3) no text recognition (80 %).
- **Peter:** "I like your 4 recommendations, pls build it"
- **Score:** hit + hit + hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #529

### 2026-10-16 · A PDF saved as a Reference keeps its first 100,000 characters

- **Kind:** product scope
- **Situation:** #529's builder asked under Needs Peter: a 300-page book someone else wrote, saved as a Reference, keeps only its first 100,000 characters (about 40 pages), as a clipped page does, and the confirm step says so. It recommended keeping the cap. Peter asked whether this is the limit nodes have. It is the same constant, but the user's own entries are split into a chain, while References are cut. The builder then re-asked with a new recommendation: merge #529 as it is, then save a long PDF as several References in a follow-up.
- **Prediction:** first, keep the cap (60 %). Re-asked: the follow-up that splits it (55 %); split inside #529 (30 %); keep the cut (15 %).
- **Peter:** "we already have some char limit for nodes. Is it the same?" · "No, cutting off references after 100k chars is ok"
- **Score:** hit + miss: the first prediction, keep the cap, was right; the re-asked recommendation was not.
- **Why it missed:** his factual question was read as a wish for References to work like entries. It was only a question.
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #529

### 2026-10-16 · Word files picked from Google Drive: #528 shipped only a message

- **Kind:** reliability
- **Situation:** the tester retried the Word document straight from Google Drive on Android and got "The file didn't reach Loore…". It matches a known Chrome-on-Android failure: a file from a cloud app is read again when it is uploaded, and that second read fails. Since #528 the browser read the file anyway (to strip pictures), but it uploaded the original when there were no pictures, so the upload read it from Drive again. The investigation for #528 had already named this failure for Drive files.
- **Decision:** in #528, answered the Drive case with a message (download the file first), not with a fix.
- **Peter:** none on the decision; the tester's second report showed the gap.
- **Score:** miss
- **Why it missed:** the cause was known when #528 was built, and only the message shipped. Uploading the copy the browser had already read was a small change in the same code. Fixed in #530 (next entry).
- **Source:** Claude Code session 2026-10-16 (Opus 5.5); the decision is #528's
- **Applies to:** #528, #530
- **Rule:** Fix the cause, not what is shown

### 2026-10-16 · Upload the copy the browser has read

- **Kind:** reliability
- **Situation:** files picked from Google Drive on Android didn't reach Loore (previous entry).
- **Decision:** had a builder fix it without asking (#530): the Markdown, Word and PDF upload always sends an in-memory copy of the file instead of the original. Predicted that Peter accepts (85 %).
- **Peter:** no objection; merged #530 unchanged (2026-10-17).
- **Score:** hit. The PR's choices are rows in "Accepted by merge".
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #530
- **Rule:** Fix the cause, not what is shown

### 2026-10-16 · Upload the copy the browser has read: ask or decide

- **Kind:** escalation
- **Situation:** files picked from Google Drive on Android didn't reach Loore.
- **Decision:** decided without asking Peter
- **Peter:** no objection; merged #530 unchanged.
- **Score:** hit
- **Source:** Claude Code session 2026-10-16 (Opus 5.5)
- **Applies to:** #530

### 2026-10-17 · Raw error text in import responses: fixed, not filed

- **Kind:** privacy
- **Situation:** while building #529, the builder found that the import confirm step's error handler logged the exception's text and returned it to the browser; a database error's text can quote the values being saved. It offered an issue. Fixed by #531 (merged 2026-10-20), and for the other routes by #540 in the merge train.
- **Peter:** "530 merged, could you pls fix the issue?"
- **Score:** not scored: no prediction was written before the offer.
- **Source:** Claude Code session 2026-10-17 (Opus 5.5)
- **Applies to:** #531, #529

### 2026-10-20 · A ChatGPT conversation comes in along the branch the user kept

- **Kind:** data safety
- **Situation:** ChatGPT changed its export: the conversations are split over several files, a new empty file matched the name the clients looked for, and the tree's nodes no longer list their children. A tester's import found no conversations. The builder fixed it without asking (#532), and walking the tree without its children needed a choice of branch.
- **Decision:** the imported thread is the path to the message the user last saw in ChatGPT (`current_node`), not the first reply at each step. On a real export the kept path was never shorter than the first-reply path (7 against 26, 6 against 16, 2 against 8 messages), because after an edited message the first reply is the abandoned original. Predicted that Peter accepts (85 %).
- **Peter:** no objection; merged #532 unchanged.
- **Score:** hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #532

### 2026-10-20 · The new ChatGPT export format: ask or decide

- **Kind:** escalation
- **Situation:** a tester's import of the new ChatGPT export found no conversations.
- **Decision:** decided without asking Peter
- **Peter:** no objection; merged #532 unchanged.
- **Score:** hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #532

### 2026-10-20 · Group chats in a ChatGPT export are skipped for now

- **Kind:** product scope
- **Situation:** some ChatGPT exports have a group-chats file, with other members' messages in it. Asked whether to import it, recommending not now, with a notice saying how many group chats were skipped.
- **Prediction:** not now, with the notice (55 %); import the user's own and ChatGPT's messages (30 %); import everything (15 %).
- **Peter:** "skip group chats for now, but create an issue - they will become more important once we start focusing on the public forum side of loore"
- **Score:** hit. Filed #533.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #532, #533

### 2026-10-20 · Unreadable items in a ChatGPT export: counted, shown, and sent to Sentry

- **Kind:** reliability
- **Situation:** the new export can hold items of unknown shape. Added to #532 without asking: a conversation repeated across files is kept once, a conversation-shaped item is imported from any file, and anything else is counted, named in a notice in the confirm dialog, and logged on the server as counts.
- **Decision:** as above. Predicted that Peter accepts (80 %).
- **Peter:** "could we point it at sentry? logs won't notify us, sentry will"
- **Score:** partial: the dedup, the imports and the notice stayed as built; the log line became a Sentry warning with counts and key names only.
- **Why it missed:** a log line was taken for reporting. Nothing reads the logs unless something sends them there, and a change in an export's format has to reach someone who can fix it.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #532
- **Rule:** Problems show

### 2026-10-20 · ChatGPT voice-mode turns come in as plain text

- **Kind:** UX
- **Situation:** the importer used to drop what the user said in ChatGPT's voice mode. #532 imports it, decided without asking, since a silent drop hides a problem. The question was whether those turns get a note saying they were spoken in voice mode; recommended plain text.
- **Prediction:** plain text (55 %); a note (45 %).
- **Peter:** "good"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #532

### 2026-10-20 · Alchemy mode's pull request stays open

- **Kind:** product scope
- **Situation:** PR #227 (Alchemy mode, behind a flag) was 363 commits behind main, with 11 conflicts and 4 open decisions, one of them a safety-critical readiness checklist. Recommended closing it, keeping the branch, and filing an issue with the four decisions.
- **Prediction:** close and file an issue (60 %); keep it open (30 %); close without an issue (10 %).
- **Peter:** "keep Alchemy mode open, but it doesn't go into Beta"
- **Score:** miss
- **Why it missed:** the cost of a stale branch (rebasing, age) was weighed above keeping a planned feature in view. A stale PR of a feature Peter still plans is not clutter to him.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #227

### 2026-10-20 · The first-login walkthrough: undecided

- **Kind:** product scope
- **Situation:** PR #203 (a first-login walkthrough) was 417 commits behind, with about 34 conflicts, and its text describes the product of June; #391 and #436 cover a newcomer's first minutes. Recommended closing it, keeping the branch, and keeping issue #147 open.
- **Prediction:** close (75 %); keep it (25 %).
- **Peter:** "I haven't seen it back then… we might need some kind of walkthrough for Beta. Not sure yet"
- **Score:** not scored: no decision yet. At his request, the walkthrough went into the Beta section of the issue board.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #203, #147

### 2026-10-20 · A profile edit is a new version, kept until new writing contradicts it

- **Kind:** product scope
- **Situation:** #414 keeps a user's edits to their profile through later AI updates. Two questions: what an update does when the user's words disagree with their entries (an invented example: "I exercise every morning", while the entries show skipped mornings), and how long an edit is protected (as built: in every later version until the next edit, so lines can go stale). Recommended keeping the user's words and adding the entries' observation, marked as coming from the entries; and keeping the words until entries written after the edit show they no longer hold, then changing the line and saying so.
- **Prediction:** keep the words and add a marked observation (60 %); keep the words until later entries contradict them, then say so (55 %).
- **Peter:** "user edits simply creating a new version of profile, which will have the previous version linked as a predecessor… next ai update… keep it, but if new data contradict it, it will drop it. This will require no prompt change vs current prod, we just need to make sure the wiring works"
- **Score:** 2 × miss
- **Why it missed:** both answers added instructions to the prompt. The version chain already hands the next update the user's text, and the current update already keeps what holds and drops what new writing contradicts. Peter wants that wiring checked, not new rules.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414
- **Rule:** candidate: before adding a prompt rule, check what the pipeline already gives the model

### 2026-10-20 · Each profile edit is its own version

- **Kind:** data safety
- **Situation:** as built, #414 kept the first edit's date when the user edited the same profile version twice, and Peter asked why. Recommended that each edit makes a new version, dated by that edit.
- **Prediction:** yes (80 %).
- **Peter:** "yes pls"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · Facts a user adds to the profile count

- **Kind:** product scope
- **Situation:** one of #414's smaller choices, stated as the default unless Peter objected: facts a user adds to their profile are taken as true by later updates.
- **Decision:** that default.
- **Peter:** "good"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · Facts a user adds: "something the user said"

- **Kind:** product scope
- **Situation:** a later reply described that choice as: facts a user adds count as true, and the model draws conclusions from them.
- **Decision:** that description of how an update treats the user's version.
- **Peter:** "this is imprecise… it should be visible that the version was created by the user… count as something the user said / corrected… no special treatment… doesn't the integration job send the author of the profile version to the model? It should."
- **Score:** partial: the choice he accepted stands; the description of it was wrong.
- **Why it missed:** the mechanism was described as a rule about truth for the model. For Peter, an update sees which versions the user wrote and treats them as what the user said, with no special handling.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · A hand-written first profile follows the update schedule

- **Kind:** product scope
- **Situation:** another of #414's smaller choices, stated as a mechanism: a profile the user writes before any AI profile exists waits for "the full amount" of writing before its first AI update. Peter asked what the full amount is. It was a single 80k-token threshold for this case, where new accounts otherwise get updates at 5k, 10k, 15k, 25k, 50k and 90k tokens.
- **Peter:** "what is the full amount… the schedule for new/little-data accounts should be respected"
- **Score:** not scored: no prediction was written. The 80k-only exception goes.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · A rebuilt profile merges the user's edit at its date

- **Kind:** product scope
- **Situation:** a full rebuild (for example after an import of writing older than the first profile) makes a new chain of versions, and a user's edit in the old chain has to reach it. Three options: insert the edit at its date; merge it at its date, with one extra integration call; or add it once at the end. Recommended the merge at its date.
- **Prediction:** merge at the edit's date (55 %); insert (25 %); add at the end (20 %).
- **Peter:** "yes pls, that's the right way to treat it"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · Backups: a 28-day retention, locked

- **Kind:** data safety
- **Situation:** #278 (nightly backups) keeps copies for 28 days, so that every copy is gone within the 30 days the terms promise (entry "Backups must be gone by day 30", 2026-10-09). Asked whether to lock the retention. A locked retention can't be shortened, and nobody can delete a copy younger than 28 days. Recommended locking it, but only after the first nightly run and a test restore have worked.
- **Prediction:** that (60 %); no lock, deletion by age only (25 %); another period (15 %).
- **Peter:** "yes"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #278

### 2026-10-20 · Backups: the server restart now

- **Kind:** release/ops
- **Situation:** the production server needed a stop and start of about two minutes before it could write backups. Asked: soon, at a quiet hour, or later together with other server work. Recommended soon.
- **Prediction:** soon (60 %); later (40 %).
- **Peter:** "yes, we can do it eg. now"
- **Score:** hit. Peter did it the same day.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #278

### 2026-10-20 · Error text: every route in one pull request, now

- **Kind:** privacy
- **Situation:** #531 removed exception text from the import routes' responses and logs. About 40 similar places in 13 other route files, and unhandled exceptions, could still put a database error's text, which quotes the values being saved, into a response, a log line or Sentry. Asked whether to fix them all in one PR now, file an issue, or leave them. The trade-off: database errors in Sentry lose the values that help debugging. Fixed by #540 in the merge train.
- **Prediction:** fix them now (55 %); file an issue (30 %); leave them (15 %).
- **Peter:** "yes pls" (to "fix them all in one pull request now")
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5); first asked in a Claude Code session 2026-10-17
- **Applies to:** #540, #531

### 2026-10-20 · No Google Drive button while the picker works

- **Kind:** product scope
- **Situation:** Peter asked how hard direct upload from Google Drive would be. #530 covers picking a Drive file in the phone's file picker. A real "Import from Google Drive" button (Google's picker and sign-in, Google Docs exported as Word) is about 1–2 days plus Google's brand verification. Recommended waiting to see whether #530 is enough.
- **Prediction:** wait (65 %); build the button now (35 %).
- **Peter:** "yes, if the fix works, we won't implement anything more"
- **Score:** hit
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5); first asked in a Claude Code session 2026-10-16
- **Applies to:** #530

### 2026-10-20 · A brief's example named a field no screen has

- **Kind:** process
- **Situation:** the re-asked error-text question gave as its example "A user changes the description on their Account page". The Account page has had no description field since the profile was unified; the server still accepted a `description`, and no screen sent one. The example came from the agent that drafted the brief.
- **Decision:** posted the scenario without checking that the screen it names exists.
- **Peter:** pointed out that the field doesn't exist (his words were not recorded).
- **Score:** miss
- **Why it missed:** an agent's scenario was passed on as fact. Before a brief names a screen, check the screen. Filed #538 for the leftover field and re-asked with a correct example.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #538, #540

### 2026-10-20 · "Nothing shows it": the old description was still on public pages

- **Kind:** process
- **Situation:** a reply about #538 said that nothing shows the old profile description. The agent working on #538 then found it on the public profile page (the line under the name, the page's description for search engines and link previews) and on the profile's share card, and in three API responses.
- **Decision:** stated, from a search of the web app's code, that nothing shows the description, without checking the pages the server renders.
- **Peter:** none on the claim; the reply was corrected in place, and his answer quoted its first version.
- **Score:** miss
- **Why it missed:** server-rendered pages and API responses were left out of the search. A claim that something is unused needs a check of every place that can render it.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #538, #539

### 2026-10-20 · The old profile descriptions are deleted

- **Kind:** data safety
- **Situation:** after that find, asked what to do with the leftover description: (A) stop accepting edits; (B) A, and the public page and share card stop showing it; (C) delete the stored descriptions after a read-only count on prod; (D) bring back an edit field. Recommended B now, and C after the count.
- **Prediction:** B (55 %); D (20 %); C now (15 %); A (10 %).
- **Peter:** "yes" (to "Issue 538 asks whether to remove the stored descriptions")
- **Score:** miss
- **Why it missed:** hiding was preferred because it can be undone. Peter chose removing the field and its stored values over hiding them. Built as #539 in the merge train, after the count on prod.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5); the options were put in a Claude Code session the same day
- **Applies to:** #538, #539

### 2026-10-20 · Guards for the profile rebuild after a huge import

- **Kind:** cost
- **Situation:** a tester's very large ChatGPT import (millions of tokens) would start an automatic full profile rebuild, estimated at $60–110 through the Batch API, and the batch path didn't apply the spending cap. Three guards were proposed: (a) above a size threshold, the automatic rebuild waits for Peter's approval, with the threshold at 1M imported tokens; (b) only the user's own messages from ChatGPT and Claude imports count toward the profile, not the assistant's replies; (c) the batch path applies the per-user monthly spending cap too.
- **Prediction:** (a) yes, at 1M (60 %), a cost dialog for the user (20 %), no guard (20 %); (b) the user's messages only (55 %); (c) yes (70 %).
- **Peter:** on (c): "definitely" · on (a): "not sure… strain on my attention, and latency on user's side… I'd rather go with other solutions… 1M is way too little… at least 3M… could be tiered by subscription levels" · on (b): "works pretty well… we were unintentionally building profiles only from user messages… but misses half of the conversation"
- **Score:** miss + hit: (a) missed and (c) was right; (b) is undecided and not scored. (c) is built in #543.
- **Why it missed:** the threshold was sized from the incident, not from how much writing real accounts hold, and an approval step costs Peter's attention and makes the user wait.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #543, #542
- **Rule:** candidate: limits on large imports follow subscription levels, not an approval step

### 2026-10-20 · Images in clipped pages: a longer-term decision

- **Kind:** product scope
- **Situation:** a clipped Substack page showed stray brackets around an image placeholder. The brackets were a clipper bug, fixed as one (#537). Outside images are placeholders by design (#441, #444): viewing a page never contacts an outside server, and a model's reply can't send data out through an image address. Asked whether to copy a clipped page's images into Loore's own storage when it is saved (resized, with guards on what the server may fetch, and a backfill of existing References), so that they show inline. Recommended yes.
- **Prediction:** copy at save (65 %); keep the placeholders and fix only the brackets (20 %); load the images from their source, at once or on a tap (15 %).
- **Peter:** "pls, file an issue for saving the images on the prod server. It needs a longer term decision."
- **Score:** miss. Filed #536; the placeholders stay for now.
- **Why it missed:** only the gain for the reader was weighed. Storing outside images on Loore's server is a lasting commitment (storage cost, the deletion promise, backups), and Peter defers commitments of that kind that the Beta doesn't need.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #536, #537

### 2026-10-20 · Profile versions are integrated in fixed groups

- **Kind:** product scope
- **Situation:** a full rebuild from a very large import makes about 140 profile versions, and integrating that many at once is untested. Peter proposed integrating every 10 consecutive versions, then the results in turn. The builder agreed and added refinements: dates visible at every level; fixed groups, so a later update re-merges only the newest group; a frontier model for the merges and a small model for the chunks; and a test of flat against grouped integration. Asked whether to add the design to #545.
- **Prediction:** yes, with the refinements (60 %); fixed groups of 10 only (25 %); other (15 %).
- **Peter:** "yes, this is the assumption" (on fixed groups, with only the newest re-merged)
- **Score:** hit: on the fixed groups. The model split and the test are the next two entries.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · Reading between the lines happens in every chunk

- **Kind:** cost
- **Situation:** the refinements above put a small model on the chunk steps and a frontier model on the merges, on the claim that chunks collect facts and the merges read between the lines.
- **Decision:** that claim, and the model split built on it.
- **Peter:** "reading between the lines happens within each chunk & profile version… Shadow map and light map are both based on vibes and indirect implications"
- **Score:** miss
- **Why it missed:** a finding from September (small models extract intentions well) was applied to profiles without checking how a profile is built. The shadow and light maps are inferred in every chunk.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · The flat baseline already runs in prod

- **Kind:** testing
- **Situation:** the refinements above included a test run of flat integration against grouped integration.
- **Decision:** proposed a flat run as the baseline.
- **Peter:** "not needed, already in prod"
- **Score:** partial: the comparison stands; its flat side is prod's current integration and needs no new run.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · No weighted view of the profile

- **Kind:** product scope
- **Situation:** Peter designed an experiment: a standalone profile for each chunk, integrated in units of equal size, with the weekly writing fitted in. The builder proposed merging only pieces of equal size, like a binary counter, and two ways to show the profile in between: (1) one weighted combine call for each new piece (recommended), or (2) layered sections; and testing fan-in 2 against 10.
- **Prediction:** (1) 55 %, (2) 30 %, other 15 %; test both fan-ins (60 %).
- **Peter:** "no way to weigh vibes". He also rejected the layered view, required weekly updates, and said that merging in pairs doesn't remove the delay.
- **Score:** miss: the fan-in question became moot and is not scored.
- **Why it missed:** a profile's registers were treated as quantities that can be averaged by weight. What a chunk implies can't be weighed.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · The versions in prod's integration have about the same coverage

- **Kind:** product scope
- **Situation:** in the comparison of integration schemes, the builder described prod's flat integration as a final merge that mixes versions of very different coverage.
- **Decision:** that description.
- **Peter:** "every P_i has ~same coverage; the problem is too many Ps"
- **Score:** miss
- **Why it missed:** prod's integration was described without checking it. Each version covers about one chunk of writing; the problem is their number.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · The default model, passed on without a check

- **Kind:** process
- **Situation:** a reply estimating the integration's cost gave the default model as Opus 4.6.
- **Decision:** passed on a subagent's "default", read from the code's fallback, without checking the production setting.
- **Peter:** "our default is Opus 5.5"
- **Score:** miss
- **Why it missed:** the code's fallback value was taken for what production runs. Both replies that named it were corrected.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · One export's share of user text, presented as typical

- **Kind:** process
- **Situation:** the same reply estimated how much of a ChatGPT import is the user's own text, from one export, and presented it as typical.
- **Decision:** that generalisation.
- **Peter:** "my chatgpt export is very non-representative… heavy users will have very different proportions"
- **Score:** miss
- **Why it missed:** one sample was taken for all users. The reply was corrected: the user-only figures are the optimistic end.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545, #542

### 2026-10-20 · Each import logs its user and assistant token counts

- **Kind:** testing
- **Situation:** to learn the real split between user and assistant text, offered as a default that the import's analyze step logs, per import, the number of user and assistant messages and tokens (counts only, never text).
- **Decision:** that default.
- **Peter:** "good idea"
- **Score:** hit. Built into #542.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #542

### 2026-10-20 · Glean is not "Read"

- **Kind:** user-facing text
- **Situation:** a reply to Peter still called Glean "Read", its old name, and its models "read-only".
- **Decision:** used the old name.
- **Peter:** asked to stop calling Glean "Read", and said "read-only" was confusing (his words were not recorded).
- **Score:** miss
- **Why it missed:** the code's names (read models, the read routes) were carried into a reply after the feature was renamed. Use the feature's current name.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · Large ChatGPT and Claude imports run in the background

- **Kind:** reliability
- **Situation:** a tester's very large ChatGPT import timed out at the confirm step after 60 s, while the server went on creating entries for an hour or more in one transaction. The error was drawn behind the dialog, and pressing Confirm again started the import again.
- **Decision:** had a builder fix it without asking (#542): confirming starts a background job that commits in chunks, can resume where it stopped and reports its progress, with one encryption key per chunk instead of one key call per entry. Predicted that Peter accepts (85 %).
- **Peter:** no objection; merged #542 unchanged.
- **Score:** hit. The PR's choices are rows in "Accepted by merge".
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #542

### 2026-10-20 · Large ChatGPT and Claude imports run in the background: ask or decide

- **Kind:** escalation
- **Situation:** a very large ChatGPT import timed out at the confirm step and couldn't be confirmed.
- **Decision:** decided without asking Peter
- **Peter:** no objection; merged #542 unchanged.
- **Score:** hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #542

### 2026-10-20 · Measure the preamble's effect before fixing it

- **Kind:** testing
- **Situation:** every profile build's input starts with the export's preamble: the system prompts, profile versions and todo lists that the AI replies in that window used (#550). Offered to rebuild the affected per-chunk profiles of the maintainer's own account without it (about $0.20) and compare them before choosing a fix.
- **Prediction:** yes, run it (60 %)
- **Peter:** "yes, strip it, and strip it completely"
- **Score:** hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #550

### 2026-10-20 · Profile builds get the user's writing only

- **Kind:** product scope
- **Situation:** #550 listed three options for the preamble in profile input: drop it all; keep the system prompts and drop the profiles; keep it. None was chosen in the issue.
- **Prediction:** drop it all (55 %)
- **Peter:** "strip it completely - I don't think we need sys prompts included in the conversations at all for profile builds"
- **Score:** hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #550, #551
- **Rule:** candidate: profile builds read only the user's writing, nothing the AI was given

### 2026-10-20 · A second run of the same chunks as a noise baseline

- **Kind:** testing
- **Situation:** the with/without-preamble comparison had one run per side, so wording differences could be ordinary run-to-run variation. Added a second with-preamble run on the same API (about $0.20) to measure that variation, and told Peter only after launching it.
- **Decision:** added the second run to the measurement
- **Peter:** "please no, we don't need a second run of the same"
- **Score:** miss
- **Why it missed:** treated a stricter method as a small addition not worth asking about. Peter's request was to strip the preamble and compare, and the claims that matter (facts that only the preamble carried) don't need a noise baseline to show.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #550
- **Rule:** candidate: an addition to a requested run is a question, not a default

### 2026-10-20 · Intentions and poll drafts also get the writing only

- **Kind:** product scope
- **Situation:** intentions inference and the poll-draft job use the same export with the same preamble. The builder planned to leave them unchanged and raise them as a question in the PR.
- **Prediction:** drop it for intentions too (65 %) and for poll drafts (55 %)
- **Peter:** "pls address those other two jobs in the PR as well"
- **Score:** hit + hit
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #551

### 2026-10-21 · #453 marked ready to build

- **Kind:** process
- **Situation:** the triage board listed #453 as ready to build. The issue is about Glean input near GPT-6 Luna's 272k price tier and far above Haiku 5.5's 100k. It lists four ways to keep a Glean's input under a limit, to be compared on quality first.
- **Decision:** marked it ready to build at triage
- **Peter:** "#453 should also not be marked as ready to build"
- **Score:** miss
- **Why it missed:** the fix is a choice among options with product trade-offs, and nobody had chosen one. "Ready to build" fits only when the choice is made or a rule covers it.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #453
- **Rule:** candidate: an issue that lists options without a chosen one is "your call", not "ready to build"

### 2026-10-20 · #414's real-model check: yes, when local Loore is free

- **Kind:** testing
- **Situation:** before #414 (profile edits survive updates and rebuilds) could go into a train, offered a check with real models on local Loore: a test account with a copy of a long profile as the user's edited version, one update and one full rebuild, about $1–3 on the local key. Local Loore is down for a minute while it switches branches.
- **Prediction:** yes (85 %).
- **Peter:** "good, but let's leave it for later when I'm not actively using local Loore. Mark it in my todos" · later the same day: "now is the right time to run it, I'm not using local Loore"
- **Score:** hit. The check passed ($0.87) and found one wiring gap, fixed in #414 before its merge (a row in "Decided by the builder").
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #414

### 2026-10-20 · Integration designs: tested before choosing

- **Kind:** product scope
- **Situation:** after Peter ruled out a weighted view of the profile, the builder proposed a balanced core: chunk profiles merged only in equal pairs, the visible profile built from the core by prod's update step over the remaining writing, then weekly updates. Its diagrams listed a merge of unequal pieces as a design Peter had ruled out ("no way to weigh vibes").
- **Prediction:** accepts the balanced core (45 %); wants a different scheme (40 %); wants to test first (15 %).
- **Peter:** "I'd like to compare the following approaches for the Luna P_i partial profiles: - A with Luna 6 for integration, and Opus 5.5 for integration - C with Opus 5.5 for integration, and there should be an instruction for weighing the profiles and coverage data in the different versions - a variant of C, that would continue merging pairs of nearest possible weight"
- **Score:** miss: he chose to test four merges of the same chunk profiles first, among them the merge of unequal pieces with an instruction to weigh coverage, and not the core with an update tail.
- **Why it missed:** "no way to weigh vibes" was read as ruling out every merge of unequal pieces, so the design that kept them apart was expected to win. With the design open and each run under $5, he tests before he chooses.
- **Source:** voice review in local Loore 2026-10-20 (Opus 5.5)
- **Applies to:** #545

### 2026-10-20 · #414 left out of train #548 after its check passed

- **Kind:** process
- **Situation:** train #548 was built before #414's real-model check had run, so its summary node listed #414 as not in the train. The check passed during the evening, and #414 was reviewed and green, but the plan was still to merge it after the train, in a deploy of its own; it overlapped the train in 9 files.
- **Decision:** kept #414 out of the train after its check passed.
- **Peter:** "btw reading 201560, the #414 is still not included there. Is that intentional?"
- **Score:** miss. #414 was added to the train as its last commit and merged with it.
- **Why it missed:** what went into the train was decided once, when it was built, and not looked at again when the reason for leaving #414 out had gone. Two deploys of overlapping changes cost more than one.
- **Source:** Claude Code session 2026-10-20 (Opus 5.5)
- **Applies to:** #414, #548

### 2026-10-21 · Cc-opus also with the coverage line

- **Kind:** testing
- **Situation:** Peter asked for one more merge design, Cc-opus: the balanced pieces merged in time order. The builder ran it without C-opus's line that tells the merge to weigh each piece by how much writing it covers, so that the order would be the only difference from Cn-opus. Peter asked why. The answer gave the reason and its catch (the last merge sets 24 chunks against 2) and offered a variant with the line, about $0.30.
- **Prediction:** yes, run it (60 %).
- **Peter:** "why's that?" · "Could you now run Cc-opus, but with the coverage-weighing line?" · "only the fixed profiles"
- **Score:** hit. Ran as Ccw-opus, on the round without the export's preamble only.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545

### 2026-10-21 · What runs on the chained versions

- **Kind:** testing
- **Situation:** a new run built the Luna chunk profiles as a chain, the way prod does, instead of independently. Asked which merges to run on it.
- **Prediction:** prod's integration with Opus, A-opus (60 %); read only the last version (25 %); a C design (15 %).
- **Peter:** "I'd like to see A-luna, A-opus, and one of C- designs. Which one do you think is the best based on my comments on the resulting profile versions?"
- **Score:** partial: A-opus was in his list, with A-luna and one C design beside it. The builder recommended Cc-opus as the C design and ran it; that recommendation is not scored.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545

### 2026-10-21 · #545 merges with A-opus

- **Kind:** product scope
- **Situation:** after the chained run, Peter's own reading put Cc-opus slightly ahead; the blind evaluator put A-opus (prod's flat integration, by Opus 5.5) first and Cc-opus close behind, with Cc-opus making 3 errors and costing about 7 times as much. Asked which design #545 should use.
- **Prediction:** A-opus (40 %); Cc-opus with labels saying that each chained version covers everything before it (35 %); more runs before deciding (25 %).
- **Peter:** "I agree A-opus seems best overall. It was close second for me in both evaluations I ran, and when I look at the side by side comparison, plus the price, it seems best."
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-21 · "Its A-opus did as well as the chained one"

- **Kind:** process
- **Situation:** a reply on large imports said that round 2's A-opus, merged from independent versions, did as well as the A-opus merged from chained versions. Each had come first in its own evaluation, scored on a different list of facts; nobody had compared the two. Whether versions can be made in parallel depended on the claim.
- **Decision:** stated the two as equal without a direct comparison.
- **Peter:** "did it? I think I'll need to re-read the two A-opus profiles"
- **Score:** miss. The next reply said that the claim was stronger than the evidence and offered the direct comparison.
- **Why it missed:** two first places in separate evaluations were read as a tie between them.
- **Source:** voice review in local Loore 2026-10-21 (Opus 5.5)
- **Applies to:** #545

### 2026-10-21 · The new design's cost set against the chain on Opus

- **Kind:** process
- **Situation:** the same reply put the cost of merging independent versions in groups for the tester's import, about $2–4, "next to the $72 of the chain": a chain whose versions Opus writes. The experiments had just shown versions by GPT-6 Luna to be viable.
- **Decision:** compared the new design with the chain on Opus.
- **Peter:** "why are you counting $72 for the chain? That's for Opus, isn't it? How much is it for Luna that our experiments have just shown to be viable."
- **Score:** miss. With Luna versions the chain costs about $2 for that import, and the merges become the main cost.
- **Why it missed:** prod's current setup was taken as the baseline instead of the cheapest option the same day's results allowed, which made the new design look better than it was.
- **Source:** voice review in local Loore 2026-10-21 (Opus 5.5)
- **Applies to:** #545

### 2026-10-21 · The two A-opus finals compared directly

- **Kind:** testing
- **Situation:** after that correction, offered a direct comparison of the two A-opus finals by the evaluator, on one list of facts: about 15 minutes, no model cost.
- **Prediction:** yes (65 %).
- **Peter:** "pls compare them"
- **Score:** hit. The chain did better on recent events and the independent versions on biography and structure; most of the gap came from the prompts the two sets were written with (#544).
- **Source:** Claude Code session 2026-10-21 (Opus 5.5); asked in local Loore
- **Applies to:** #545, #544

### 2026-10-21 · The prompt fixes go in before the rerun

- **Kind:** product scope
- **Situation:** two kinds of fix to the profile prompts were open. #544: update steps had lost the Shadow and Light map instructions since February; on 2026-10-20 the builder proposed fixing it before any model comparison, since a small model may not infer the structure the way the frontier models had. And two merge-prompt fixes: labels that say what each version covers, and the newest value wins for a fact that changes. Asked whether to make them now.
- **Prediction:** fix #544 before the comparisons (80 %); the merge fixes now (80 %).
- **Peter:** "yes, I was about to write that we should fix the bugs and then rerun both" · "to fairly compare the chained vs. independent profiles, we'd need to fix the update bug" · "oh and then there are the merge fixes - could we fix these bugs and then re-run both chained and independent luna + A-opus merge experiments?"
- **Score:** hit + hit. Built as #586, together with #549.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5); the #544 question was first put on 2026-10-20
- **Applies to:** #586, #544, #549

### 2026-10-21 · A fair comparison at 26 versions first

- **Kind:** testing
- **Situation:** the direct comparison showed that the two sets of versions had been written with different prompts. Proposed folding a fair comparison into the scale test: about 150 versions made both ways on one fixed prompt, plus a line asking each version for its window's dated events, and both merge structures, about $10.
- **Prediction:** yes, fold it into the scale test (70 %).
- **Peter:** "we should fix the bugs and then rerun both" · "could we fix these bugs and then re-run both chained and independent luna + A-opus merge experiments?"
- **Score:** partial: a comparison on one prompt, yes; but at the 26 versions already tested, with the fixes alone, no events line, and before the scale test.
- **Why it missed:** three changes were bundled into one run. Peter kept them apart, so that the rerun shows what the fixes alone change.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #586

### 2026-10-21 · The rerun started before #586's review was done

- **Kind:** process
- **Situation:** the plan for #586 (the prompt fixes) was a second agent's review and, in parallel, a rerun of the 26 chained and 26 independent Luna versions with the PR's code, each merged by A-opus (about $1.50). The plan was stated in a reply, not asked; once the run had started, a status line said so.
- **Decision:** started the rerun while the review was still running.
- **Peter:** "shouldn't this wait for the review?"
- **Score:** partial: the review changed only the merge prompt, so the 52 versions stayed valid and were kept; both merges were run again on the reviewed prompt (about $0.75), and the one finished before the review was set aside.
- **Why it missed:** time was saved at the risk of testing prompts that would not ship. A run that tests a PR's prompts depends on that PR's review.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #586

### 2026-10-21 · The rerun started before #586's review was done: ask or decide

- **Kind:** escalation
- **Situation:** a rerun that tests #586's prompts started while the review of #586 was still running.
- **Decision:** decided without asking Peter
- **Peter:** "shouldn't this wait for the review?"
- **Score:** miss. The reply before had stated the order ("In parallel, an agent uses the PR's code to rerun…") instead of putting it to him as a choice.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #586

### 2026-10-21 · The rerun's results wait for the review

- **Kind:** process
- **Situation:** offered two ways on: let the run finish but hold its evaluation until the review is done, and run it again if the review changes prompt text (about $1.50); or stop the run now and start it after the review.
- **Prediction:** the hold (60 %); stop now (40 %).
- **Peter:** "ok, go ahead as above"
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #586

### 2026-10-21 · The two earlier A-opus finals scored again with the new ones

- **Kind:** testing
- **Situation:** after Peter corrected five facts in the scoring list, the evaluation of the two new A-opus finals (fixed prompts, chained and independent) also scored the two earlier A-opus finals on the corrected list: one list for all four, and the two independent runs show how much a result moves from run to run. Added without asking, at no model cost, and said so before it ran.
- **Decision:** four finals in the evaluation instead of two.
- **Peter:** "what 4? I thought we'd get 2" · "great, could you pls give me the table summary as before? Just for the 4? In loore"
- **Score:** hit. Unlike the noise-baseline run of 2026-10-20, the addition cost nothing and was said before it ran.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545

### 2026-10-21 · One more test: independent versions that list each window's dated events

- **Kind:** testing
- **Situation:** after the rerun, the independent versions still missed recent events that the chain carried. Asked whether to run one more test before the scale test: independent Luna versions whose prompt asks for a dated list of each window's events, merged by A-opus and scored on the same list of facts, about $0.70. The section's length, about 300 tokens, was the builder's choice.
- **Prediction:** yes (75 %).
- **Peter:** "yes pls"
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-21 · Version and merge models in pairs, one pair per provider

- **Kind:** provider
- **Situation:** the pair tested so far, GPT-6 Luna versions with an Opus merge, can't serve any real user, because a user's writing goes only to their own provider's models. Pointed this out and named the pairs to test instead: Haiku 5.5 versions with an Opus merge for Anthropic users, and Luna versions merged by GPT-6.1 Sol or GPT-6 Astra for OpenAI users.
- **Prediction:** Peter agrees and wants a pair per provider (70 %).
- **Peter:** "I'd like to see these tests: - A-opus merge over Haiku 5.5 chunks - Sol 6.1 used instead of Opus in the A-opus merge over Luna profiles"
- **Score:** hit: his next tests were the two pairs.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #589
- **Rule:** A user's model is theirs

### 2026-10-21 · The scale test: one merge against two levels

- **Kind:** testing
- **Situation:** for imports of about 14M units, proposed a scale test: about 150 Luna versions of Peter's history, merged once by Opus and by a two-level merge (groups of at most 30, then one merge of the groups). Also asked whether to make the versions both chained and independent, about $5 more.
- **Prediction:** run the scale test (75 %); with both chained and independent versions (55 %).
- **Peter:** "the 150 luna profiles on smaller chunks, merged using the A design done by Sol 6.1 if the experiment above finds it's ~similar or better than Opus 5.5" · "the question is whether to run them chained, or independent. The latency benefit is obvious, so if the test that is currently running brings independent closer in accuracy to chained, that would be preferred. If it doesn't improve much on the test you're running, go with chained pls" · "no, I meant the experiment you proposed earlier - 1 merge, vs. the two level merge"
- **Score:** hit + miss: the scale test ran as proposed; chained against independent was settled by the events test, not tested at scale.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-21 · When independent versions count as close enough to the chain

- **Kind:** testing
- **Situation:** Peter's rule for the three tests: independent versions if the events test brings them close to the chain in accuracy, otherwise chained. The builder set the threshold before the result and flagged it as its own: the events final has at least 3 of the 4 recent events, at least 29 of the 41 core facts (within 3 of the fixed chain's 32, the measured run-to-run variation), and at most 2 wrong core facts.
- **Decision:** those three conditions.
- **Peter:** "> it has no more than 2 wrong core facts. - I'd go with 1"
- **Score:** partial: two of the three conditions stand; at most 1 wrong core fact, not 2.
- **Why it missed:** the margin for wrong facts was set the same way as the margin for facts present, from the run-to-run variation. Peter allows fewer errors than omissions.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-21 · When Sol counts as about as good as Opus

- **Kind:** testing
- **Situation:** Peter asked for GPT-6.1 Sol in place of Opus in the A merge, and for Sol in the scale test if it is about as good. The builder set the bar before the result and flagged it as its own: on the same Luna versions, Sol has at most 3 fewer core facts than Opus, at most one more wrong core fact, all 18 sub-headings, and Shadow and Light maps that the evaluator finds specific rather than generic.
- **Decision:** that bar.
- **Peter:** "I like your thresholds"
- **Score:** hit. Sol failed it at its default and at high effort, so the scale test used Opus.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #589

### 2026-10-21 · "Merged using the A design" read as A only

- **Kind:** testing
- **Situation:** Peter's third test was "the 150 luna profiles on smaller chunks, merged using the A design". The builder read this as the single merge only, dropped the two-level merge it had proposed for the scale test, and said so in its list of choices.
- **Decision:** the single A merge only.
- **Peter:** "no, I meant the experiment you proposed earlier - 1 merge, vs. the two level merge"
- **Score:** miss
- **Why it missed:** his wording was read literally. "The A design" chose the A prompt over the C designs for the merge; the test he meant was the builder's own scale test, which compares one merge with two levels.
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-21 · #216 is not built in the overnight run

- **Kind:** product scope
- **Situation:** Peter asked for every issue marked "ready to build" on the board to be built overnight, each as its own PR, while he slept. #216 (the profile job reconciles the memory artifact: absorb facts, then prune memory) was marked ready on 2026-10-02. On 2026-10-16, in #518, Peter put memory consolidation off ("leave the other options discussed in the issue for later"); #216 is the same change.
- **Decision:** left #216 unbuilt; the later decision wins over the earlier ready mark. Said so on the board and in the train's summary node.
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #216, #518
- **Rule:** candidate: a later decision of Peter's on the same change overrides an earlier "ready to build" mark

### 2026-10-21 · #216 is not built: ask or decide

- **Kind:** escalation
- **Situation:** as above; Peter was asleep and had said he wouldn't be available for decisions.
- **Decision:** decided without asking Peter
- **Peter:** no reaction yet.
- **Score:** not scored: no reaction yet
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #216

### 2026-10-21 · Reviews for the resumed builders: ask or decide

- **Kind:** escalation
- **Situation:** Peter came back mid-run and asked that no agent be resumed until he said so. Later he said "Could you pls resume the already started agents? But don't start anything more that." Two of the resumed agents were builders whose PRs (#579, #580) would each need a separate review agent, and adding PRs to the train needs the train agent.
- **Decision:** asked Peter instead of deciding, before starting the reviews and waking the train agent. Prediction: he says yes (75 %).
- **Peter:** "ok, finish the whole process for these, but don't start any new work pls"
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #579, #580
- **Rule:** candidate: "don't start anything more" means no new issues; the review and train steps of work already started are part of finishing it

### 2026-10-21 · The last 50 minutes before the usage reset: ask or decide

- **Kind:** escalation
- **Situation:** earlier in the afternoon Peter had said "slowly finish what you've started and pls don't start anything new". With train #581 green and nothing running, he asked "Anything else to run? Another reset in 50 mins and 50% left".
- **Decision:** decided without asking Peter: started three agents (a second train branch for #582, #584 and #585 on top of #581's head, with no PR; a migration dry run of #581 on a throwaway database; a builder for a pre-existing bug found by #584's review, with no issue filed, which became #587) and asked only where the new PRs land and whether to test on staging. Prediction: he agrees with starting them (80 %).
- **Peter:** "One train. Yes, file it" (no objection to the started work).
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #581, #587
- **Rule:** candidate: "anything else to run?" is an invitation to start reversible work without asking first; ask only where its results land

### 2026-10-21 · #582, #584, #585 and #587: onto train #581 or a second train

- **Kind:** process
- **Situation:** merge train #581 (28 PRs) was green and not merged yet when four more PRs became ready. In the train's summary node I had recommended a second small train after #581 merges (prediction: yes, 75 %). Before Peter answered, the three were tested together on top of #581's head, and I changed the recommendation in the terminal: add them to #581 while it is unmerged, so prod deploys once (prediction: onto #581, 55 %).
- **Decision:** recommended adding them to #581.
- **Peter:** "One train."
- **Score:** hit (against the recommendation in force when he answered; the earlier one in the summary node would have missed)
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #581, #582, #584, #585, #587
- **Rule:** candidate: while a train is unmerged, finished PRs join it, so prod deploys once

### 2026-10-21 · File the refusal of an Agentic Reply entry with privacy Circles (#588)

- **Kind:** product scope
- **Situation:** the review of #587 found a pre-existing bug: with Agentic Reply on and privacy set to Circles ("coming soon", still offered in both forms), the agentic route refuses the entry; the text stays in the form. Separate from #587's change.
- **Decision:** left out of #587; recommended filing it as an issue. Prediction: yes (70 %).
- **Peter:** "Yes, file it"
- **Score:** hit
- **Source:** Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #588, #587

### 2026-10-22 · The tester's import waits for the new build path

- **Kind:** release/ops
- **Situation:** the tester with the 14M-unit ChatGPT export was on hold. Recommended keeping them on hold until the merge in two levels ships.
- **Prediction:** yes (80 %).
- **Peter:** "if the results come out with a cleanly best strategy, pls implement this strategy so that I can review it tomorrow and let the user finally import their 14M+ units of data and generate a profile"
- **Score:** hit: the import waits for the implementation and his review of it (#589).
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · The $10 is on top of the planned tests

- **Kind:** cost
- **Situation:** Peter: "feel free to run some more experiments if the results of the currently planned ones suggest so. The budget for tonight is $10". The reply counted the $10 as the night's total, the planned tests included (about $7–9 of it).
- **Decision:** that reading.
- **Peter:** "no, I meant additional $10 for new experiments if they'll make sense"
- **Score:** miss. The extra experiments used $2.02 of the $10.
- **Why it missed:** the budget was read as a cap on all of the night's spending, though the sentence before it was about further experiments. The planned tests were approved already and needed no budget.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · An audit and a dry run before the tester's import

- **Kind:** testing
- **Situation:** Peter asked what else could be done towards large imports. Proposed three things that didn't depend on the test results: (1) a read-only audit of what else grows with a 14M-unit import (other jobs that read the whole export, memory, encryption and embedding calls per item, the spend cap, a long chain across a deploy); (2) a local dry run of the profile pipeline on a synthetic user of that size with a stand-in model; (3) a setting per provider for the model that writes the versions, inside the implementation PR. At most three Opus agents at a time.
- **Prediction:** yes to both the audit and the dry run (80 %); the audit only (15 %).
- **Peter:** "agreed with the 3 tasks and Opus agents"
- **Score:** hit. The dry run found two windows that would have gone over Haiku's price step and a flat merge over the merge model's input cap; #589 handles both.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · The borderline fact in the events test

- **Kind:** testing
- **Situation:** the events test's final passed Peter's rule for independent versions (at most 1 wrong core fact) only because the evaluator counted one borderline wording as present; counted as wrong, the rule would have picked the chain. Asked Peter whether that wording was right enough. The first message named the borderline call but not the fact.
- **Prediction:** wrong, it misstates his position (55 %); the fact itself has changed since (25 %).
- **Peter:** "I still don't understand what's the borderline fact" · "good enough, especially looking at other statistics, that are quite a lot better than alternatives"
- **Score:** miss. Independent versions with the events line were chosen; a second sample also passed (32 core facts, 0 wrong).
- **Why it missed:** the one fact was judged on its own, by the strict reading. Peter judged it against the rest of the table, where the events final did clearly better than the alternatives.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #545, #589

### 2026-10-22 · #589: a window the model declines twice is skipped

- **Kind:** reliability
- **Situation:** #589 Needs Peter 1: a window the version model declines twice, or one entry larger than the version model's input cap. As built, the window is skipped: the merge sees a note with the window's dates, and Sentry is alerted. The alternatives were to split the window into halves first, or to stop the build.
- **Prediction:** skip it, as built (65 %); halves first (25 %); stop the build (10 %).
- **Peter:** "other defaults are ok" (in the reply that changed item 2)
- **Score:** hit
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589: a build over the user's spend headroom

- **Kind:** cost
- **Situation:** #589 Needs Peter 2: a build whose estimated cost is over what the user has left of their monthly spend limit. As built, such a build was held before any window went out, with a note in the admin column; the per-user cap was also checked before each later submission.
- **Prediction:** the hold, as built (70 %); submit anyway, or only warn (20 %).
- **Peter:** "send it and let the cap stop it halfway. It will self-heal the following month, won't it?"
- **Score:** miss. The windows now go out whatever the estimate, which is only logged, and the per-user cap holds the merges until the month turns or the limit is raised (bc967a9e). A new test shows the build finishing after either, with no further code change.
- **Why it missed:** the estimate was treated as a second limit next to the per-user cap. Peter relies on the cap alone: the build makes progress now, the cap stops it, and it resumes by itself when the month turns.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589's hold on a build's cost estimate

- **Kind:** cost
- **Situation:** as first built, #589 estimated a build's cost before any window was sent and held the build, with the admin note "Waiting for spend headroom", when the estimate was over what the user had left of their monthly limit. Listed under Needs Peter with the hold as the default.
- **Decision:** built the hold on the estimate as the default.
- **Peter:** "send it and let the cap stop it halfway. It will self-heal the following month, won't it?"
- **Score:** miss. Removed in bc967a9e; the per-user cap before each submission stays.
- **Why it missed:** as in the entry before: a second limit on an estimate, where Peter relies on the cap.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589: no profile until a first build is finished

- **Kind:** UX
- **Situation:** #589 Needs Peter 3: a first build, for a user with no earlier profile, shows no profile until its final merge is saved; the progress line shows the steps. The alternative was a provisional profile, for example from one quick chunk or the newest window.
- **Prediction:** as built (60 %); a provisional profile (25 %).
- **Peter:** "other defaults are ok"
- **Score:** hit
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589: how often a large profile is updated

- **Kind:** product scope
- **Situation:** #589 Needs Peter 4: after a large import, the profile is updated when 80k units of new writing have collected (the existing gate, as built and recommended); the alternative was to rebuild the newest window every week. On 2026-10-20 Peter had required weekly updates (entry "No weighted view of the profile").
- **Prediction:** a weekly refresh of the newest window, as a follow-up (60 %); keep the gate (35 %).
- **Peter:** "the week I mentioned is approximate. What's defining for profile chunks is that they amount to approx the same amount of data. Which is the case now, so it should not change"
- **Score:** miss. The gate stays, and no weekly refresh is built.
- **Why it missed:** "weekly" was read as a requirement on time. Peter had used it as a rough size: what matters is that the chunks hold about the same amount of writing, which the gate gives.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589, #545

### 2026-10-22 · #589 keeps the 80k gate for large profiles

- **Kind:** product scope
- **Situation:** the same question: updates of a window set by the existing 80k gate, or a weekly rebuild of the newest window.
- **Decision:** kept the gate and built no weekly refresh; recommended keeping it under Needs Peter.
- **Peter:** "the week I mentioned is approximate. What's defining for profile chunks is that they amount to approx the same amount of data. Which is the case now, so it should not change"
- **Score:** hit, although the builder's own prediction in the entry before expected the weekly refresh.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589: OpenAI merges by Sol at high effort

- **Kind:** cost
- **Situation:** #589 Needs Peter 5: no OpenAI merge reached the bar Opus sets (on the same versions, Sol at high effort kept 27 of 41 core facts, GPT-6 Astra 26, Opus 33, none of them with errors; Sol costs a fifth of Astra). As built: GPT-6.1 Sol at high effort. The alternatives were more work on an OpenAI merge prompt first, or Astra.
- **Prediction:** Sol at high effort for now (55 %); more prompt work first (30 %); Astra (10 %).
- **Peter:** "other defaults are ok"
- **Score:** hit. The builder's choice is the row "The merge model for OpenAI users" under "Decided by the builder".
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589 and train #581: which merges first

- **Kind:** release/ops
- **Situation:** #589 and train #581 conflict in five files. The morning's root node in local Loore offered two ways: merge #581 first and then update #589 (about 15 minutes), or one PR combining both (branch `merge/589-with-581`, tested), so that prod deploys once. Peter merges.
- **Prediction:** one combined PR (55 %); #581 first (40 %).
- **Peter:** "ideally I'd merge 589 first, because I still haven't review the train"
- **Score:** miss. #589 merges first; the tested resolution for #581 waits on its branch.
- **Why it missed:** the options were built around the conflict and the number of deploys. Whether Peter had reviewed the train yet was not considered, and the train waits for his review. #589's own ready comment had said that either order works.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5); asked in local Loore
- **Applies to:** #589, #581

### 2026-10-22 · #589's refusal check: no minimum length per map

- **Kind:** reliability
- **Situation:** #589 counts a version as refused when one of the three map headings is missing, so a version that keeps the headings but declines a section under one of them would pass. Offered a minimum length per map as a small change, and recommended it.
- **Prediction:** yes (65 %); not needed now, or an issue (30 %).
- **Peter:** "no, this is good"
- **Score:** miss. No minimum length.
- **Why it missed:** the check was proposed for a failure the tests had not shown: the two Haiku versions that declined in the tests did so in plain text, which the heading check catches.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · #589's refusal check: ask or decide

- **Kind:** escalation
- **Situation:** a minimum length per map for #589's refusal check, recommended by the builder as a small change.
- **Decision:** asked Peter instead of deciding
- **Peter:** "no, this is good"
- **Score:** hit, deciding alone would have built a check he declined
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · Follow-up issues from #589's large-import audit

- **Kind:** product scope
- **Situation:** #589's "Left out" list held the findings of the audit and the dry run for a 14M-unit import, as issues to file. Asked about filing them: poll drafts' source of recent writing cannot fit for a user this size, and the recent writing renders nothing right after a large import; keyword search loads every entry of the user on each request, slow at this size; the synchronous "Export data" download times out at this size.
- **Prediction:** file each of them (proposed; no confidence recorded).
- **Peter:** poll drafts and recent writing: "ok, no need to file" · keyword search: "I know. That's why keyword search is allowed only for admins" · the export: "file it"
- **Score:** miss + miss + hit
- **Why it missed:** keyword search: the audit described its cost at this size without checking who can use it; only admins can, and Peter knew the cost. Poll drafts and recent writing: the list put every finding of the dry run up for filing, without a judgement of which would matter to a user.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · A content deletion held the whole account for 30 days

- **Kind:** product scope
- **Situation:** #415 (#268) built "Delete all my writing": all of the account's content is hidden at once and deleted after 30 days unless the user restores it. While a request waits, one check on the whole account (`writing_on_hold`) stops the user's background jobs (profile builds, recent context, intentions, digests, external sync, embeddings, Glean), and results that come back for the user are dropped. Filed at Peter's request, #590 replaces this hold.
- **Decision:** held every background job of the account for the 30 days.
- **Peter:** "careful, that writing is not on hold during the 30 day period" · "The user can delete all the content in their account, but then start writing from scratch. So new profile builds can be scheduled afterwards. It's just that builds based on data that the user requested to delete, shouldn't finish."
- **Score:** miss. In #590, only a job that read its input before the request saves nothing; otherwise the account works like a new one.
- **Why it missed:** the builder could have seen it in #415: the UI let the user write and get replies during the 30 days, and #415 kept what they wrote then, so the account stayed in use while every job that builds on the new writing was held. The hold kept results built from the hidden content from being saved by stopping everything, where only the jobs that had read that content needed to stop.
- **Source:** issue #590, filed at Peter's request in Claude Code session 2026-10-22; the hold was built in #415 (Opus 5.5)
- **Applies to:** #268, #415, #590

### 2026-10-22 · "Delete all my writing" named only part of what it deletes

- **Kind:** user-facing text
- **Situation:** the name came from #268's proposal and shipped in #415 on the Account page's button, the dialog and the banner, with "Restore my writing" to undo it. The action hides and deletes all of the account's content, including what the AI wrote: the profile, intentions and other documents, the todo list, drafts, shares and saved references.
- **Decision:** kept the name "Delete all my writing" for an action that covers everything in the account.
- **Peter:** "it should be called Delete all my content"
- **Score:** miss. #590 renames it.
- **Why it missed:** the name described the issue's first idea of the action, the user's own writing, and was not checked against #415's own list of what goes, which includes what the AI wrote.
- **Source:** issue #590, filed at Peter's request in Claude Code session 2026-10-22; the name shipped in #415 (Opus 5.5)
- **Applies to:** #268, #415, #590

### 2026-10-22 · #590: a restore during the 30 days keeps the new content

- **Kind:** product scope
- **Situation:** Peter's model for #590: after "Delete all my content" the account works like a new one, and deleting the account is how a user makes Loore stop. Asked how "Restore my content" works during the 30 days when the user has written since the request. Recommended treating the restore like an import of older writing: the old and the new content both stay, the old profile versions come back in the history, and the profile is rebuilt over both through the import path.
- **Prediction:** as recommended (75 %); the restore drops the new content, or works only when nothing new was written (15 %).
- **Peter:** on the model: "makes logically sense" · on the old versions in the history: "definitely" · "Redoing the whole profile history would be wasteful. Count the restored tip as the tip and drop the profiles built since then (it's only 30 days, so there won't be many versions). The rest heals automatically, because the new writing just triggers profile update."
- **Score:** partial: two of the three parts. Both contents stay and the old versions come back; there is no rebuild: the restored profile is the current one again, the versions built since the request are dropped, and the new writing reaches it by the usual update.
- **Why it missed:** the import path was taken whole, its rebuild included, without setting the cost of redoing the profile history against at most 30 days of versions that the new writing updates anyway.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #590

### 2026-10-22 · Haiku's versions on sensitive passages: test one prompt line

- **Kind:** testing
- **Situation:** Haiku 5.5's versions left out Peter's own qualifiers on two sensitive passages that the GPT-6 Luna versions kept, and the Opus merge carried the misreading into the profile. Offered a test: one line in the version prompt asking for the writer's own terms on sensitive subjects, three Haiku windows rebuilt and one Opus merge (about $1.20).
- **Prediction:** run the test (55 %); accept Haiku as it is (25 %); Sonnet versions for Anthropic users (15 %).
- **Peter:** "yes, haiku test seems alright"
- **Score:** hit.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · The qualifiers test's merge: rerun or decide

- **Kind:** testing
- **Situation:** with the line, the three versions kept the writer's terms, but the one Opus merge left both passages out and wrote "he" instead of "you". Offered two more merges over the same 53 versions (about $2.20): a repeat, and one with a matching line in the merge prompt; or put the version line into #589 now; or leave Haiku as it is.
- **Prediction:** the two merges (60 %); the line into #589 now (15 %); leave it (10 %); Sonnet versions (15 %).
- **Peter:** "Yeah, I think it's subject to variation and we should re-run. Pls go with the two more merges."
- **Score:** hit. Both merges dropped the passages again; the cause was the changed versions, not chance.
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · Merging #589 before Peter leaves

- **Kind:** release/ops
- **Situation:** Peter was leaving, and #589 was ready on the builder's checks. Asked whether he merges it now or turns on auto-merge before he goes.
- **Prediction:** he merges it or turns on auto-merge (70 %).
- **Peter:** "589 still needs my review, so I'm gonna merge it later"
- **Score:** miss
- **Why it missed:** his own review of the PR was not counted as a step still to come, the same gap as in the entry "#589 and train #581: which merges first".
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #589

### 2026-10-22 · Building #593 and #594 while Peter is away

- **Kind:** process
- **Situation:** in the same message, asked whether the builder may build #593 (the import dialog starts at Chat) and #594 (the spend cap's carry-over) as PRs while he is away.
- **Prediction:** yes to both (55 %); #593 only (25 %); neither (20 %).
- **Peter:** "use the voice-review skill to triage issues. Pls fix all that will be marked as ready to build"
- **Score:** miss. The issues went into the triage voice review of 2026-10-22 first.
- **Why it missed:** building straight from the terminal skipped the triage in which he marks issues ready. On 2026-11-10 he found that most of that triage's questions could have been decided by the builder (entry "The issue triage briefs of 2026-10-22: ask or decide").
- **Source:** Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #593, #594

### 2026-11-03 · One-call builds for small OpenAI accounts: what to test

- **Kind:** testing
- **Situation:** for a lab run over the Community Archive snapshot (about 2,000 accounts), OpenAI accounts under about 108k units are built by one call. Proposed GPT-6 Luna instead of GPT-6.1 Sol for that call (about $94 against $5 for the run). The evidence was thin: Luna's merge in the October tests was generic, Luna's window versions were specific but missed key events of their windows, and no one-call Sol build had been compared. Offered a test of about $2.70.
- **Prediction:** fold it into #595's comparison (45 %); run it now on its own (30 %); not worth it, keep Sol (25 %).
- **Peter:** on the events paragraph in a one-call version: "definitely needed" · asked for a test now of one Luna version with the events paragraph and one integration step after it, on one window.
- **Score:** miss: the 30 % option, a test now, but of a design of his own: a version with the events paragraph, then an integration that writes the profile.
- **Why it missed:** the choice was framed as one model against another for the same single call; Peter changed the build itself, so that the version collects the window's facts and events and a second step writes the profile.
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #595, #596

### 2026-11-03 · The one-chunk build as a PR stacked on #589

- **Kind:** process
- **Situation:** where to build the one-chunk build (a GPT-6 Luna version with the events paragraph, then a GPT-6.1 Sol integration) for the lab run: in #589, or on a branch of its own. Recommended a branch stacked on #589's with its own PR, the lab run being its scale test, and #589 left as it was.
- **Prediction:** a stacked follow-up PR (65 %); a lab-only branch (20 %); into #589 (15 %).
- **Peter:** "Yes, I want that"
- **Score:** hit. Built as #596.
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #589, #596

### 2026-11-03 · The lab run: no cap on accounts in the provider's queue

- **Kind:** release/ops
- **Situation:** for the lab run: batches per account, as #589 sends them, or batches of a few hundred accounts. Recommended per-account batches with a cap of about 300 accounts in flight, as a setting in the follow-up PR, unlimited by default so that production would not change.
- **Prediction:** as recommended (65 %); a lab driver script and no product change (20 %); batches of many accounts (15 %).
- **Peter:** "I want to have as many accounts in the queue as the provider allows. I just don't want to spam them with querying for results thousands of times per minute"
- **Score:** miss. #596 has no cap: it polls the providers' lists of batches instead of each batch, and an account refused for a full queue waits for the next pass and never moves to the full-price path.
- **Why it missed:** the cap limited the queue, where Peter's concern was the polling. For the lab run he wants as much throughput as the provider allows.
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #596

### 2026-11-03 · #596: the Anthropic one-chunk path switched on too

- **Kind:** provider
- **Situation:** #596 Needs Peter 1: one-chunk builds for Anthropic users as Haiku 5.5 windows and an Opus integration, behind a switch. Recommended the switch off (one Opus call, as before) until #595's quality comparison and the open question on Haiku's misreadings were settled.
- **Prediction:** off until then (60 %); on now (20 %); on, with Opus writing the version (20 %).
- **Peter:** "yes, we should do the same for Ant, even though we're not gonna be using it on the lab Loore"
- **Score:** miss: the 20 % option. `PROFILE_ONE_CHUNK_WINDOW_ANTHROPIC` is on by default.
- **Why it missed:** a test that had not been run on one provider was taken as a reason to hold that provider back. Peter treats the providers alike unless a measured reason says otherwise.
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #596, #595

### 2026-11-03 · #596 closes #595

- **Kind:** product scope
- **Situation:** with the Anthropic switch on, accounts of 31k to 135k units get two to five Haiku windows and an Opus merge, which is #595's proposal without its quality comparison. Asked whether #596 closes #595.
- **Prediction:** close it (70 %); keep it open for the comparison (20 %); limit Anthropic to one window, under 31k (10 %).
- **Peter:** "close"
- **Score:** hit
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #595, #596

### 2026-11-03 · #596: work a full queue sent back, resent for accounts not yet activated

- **Kind:** product scope
- **Situation:** a gap in #596: work refused for a full provider queue is resent only by the hourly seeder, which skips accounts not yet approved, so a pre-filled account would wait until its owner arrives (main already behaves so for failed submits). Fix it in #596 through the path that resends work held at the spend cap, or file an issue. Recommended the fix in #596: the waiting state is #596's own, and pre-filled accounts are the Beta's first users.
- **Prediction:** fix it in #596 (60 %); file an issue (35 %); leave it (5 %).
- **Peter:** first read the hold as letting profiles go over the cap; after a plain explanation: "yes, implement it pls"
- **Score:** hit. The first explanation walked through the code and confused him; the second started from what happens to the account.
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #596

### 2026-11-03 · #596: the same for refused finals

- **Kind:** product scope
- **Situation:** the review of #596 found a likely older gap of the same kind: a pre-filled account not yet activated whose final is refused is never retried after the backoff hour. Recommended extending the hold to waits after a refusal, in #596.
- **Prediction:** extend it in #596 (60 %); file an issue (35 %); leave it (5 %).
- **Peter:** "yes pls"
- **Score:** hit
- **Source:** Claude Code session 2026-11-03 (Opus 5.5)
- **Applies to:** #596

### 2026-11-04 · The setup cleanup after /doctor: the subagents' model stays

- **Kind:** process
- **Situation:** a cleanup of the builder's setup after a /doctor check: remove an old install of the CLI; turn off three connectors this project doesn't use; drop three MEMORY.md lines that CLAUDE.md covers; shorten CLAUDE.md and move its local Docker notes to `docs/LOCAL-DEV.md`; make Sonnet the subagents' default model, with Opus only for production, deletion, privacy and billing work. Recommended all of it.
- **Prediction:** all of it (45 %); he picks, most likely leaving out the Sonnet default or the CLAUDE.md move (45 %); none of it (10 %).
- **Peter:** "I like your suggestions, except for the default subagent model. I like how subagents are selected right now, I don't want to change it and I'm not sure what you're suggesting would impact."
- **Score:** hit, on a tie with "all of it": the other four parts were applied. The recommended change of the subagents' model came without what it would change (which agents, what risk to quality), and a usage share alone did not carry it.
- **Source:** Claude Code session 2026-11-04, asked on 2026-11-03 (Opus 5.5)
- **Applies to:** #620

### 2026-11-04 · Accounts stopped by OpenAI's content-policy blocks

- **Kind:** product scope
- **Situation:** in the lab run, OpenAI's content-policy filter refused 17 window requests of 6 Community Archive accounts; 11 of the 17 were Loore's own automatic retries, and 5 accounts stopped after three failures. The seeder was paused before asking. For the 5 accounts: (a) keep them out of every automated OpenAI request, in the lab and in a later hand-off to production, with no profile for now (recommended); (b) build their profiles without the blocked windows, a code change; (c) something else.
- **Prediction:** (a) (50 %); (b) (30 %); other, such as looking at the writing first (20 %).
- **Peter:** "I want to investigate further … give me the specific windows … I want to inspect them myself" · after reading the seven windows: "skip the flagged windows, but finish their profile" for three accounts; two accounts kept out of AI processing; one left as it was, since it already had a profile · "If there are more people like this in the archive, I'd be for building profiles with windows rejected for safety skipped."
- **Score:** miss: the 30 % option for three accounts, and an exclusion for two that no option offered.
- **Why it missed:** a judgement about particular people's writing was proposed from error codes. Peter reads the material himself before deciding; he keeps the rest of the data where he finds the writing benign, and excludes an account only after that reading. The material for his inspection could have been offered with the question.
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)
- **Applies to:** #596

### 2026-11-04 · A reply to OpenAI once the fixes are in

- **Kind:** process
- **Situation:** the same question's second part: reply to OpenAI about the blocked requests once the fixes are deployed; the builder drafts the reply and Peter sends it.
- **Prediction:** yes (60 %); no reply, only the fixes (30 %).
- **Peter:** "ad 2 and 3 - yes"
- **Score:** hit
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)
- **Applies to:** #597

### 2026-11-04 · A content-policy block is final, and every OpenAI request names its user

- **Kind:** reliability
- **Situation:** the third part: build two fixes: (1) a content-policy block is final and never sent again on its own, with its reason read from the batch's error file, which Loore never read; (2) a hashed safety identifier of the Loore user on every OpenAI request, so the provider can act on one user's requests instead of the whole account.
- **Prediction:** both (85 %); only (1) (5 %).
- **Peter:** "ad 2 and 3 - yes"
- **Score:** hit. Built as #597 (merged 2026-11-04) and carried into #596's window code.
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)
- **Applies to:** #597, #596

### 2026-11-04 · A blocked window: calibrate a local screen first

- **Kind:** reliability
- **Situation:** one account lost one of its six windows to a block. Recommended no splitting of the window: a local screen (keywords or a local safety model, no outside calls) would remove the likely triggers, and the reduced window would be sent at most once, final if blocked again. First a free calibration on the lab: does the screen single out the 7 blocked windows among about 5,556?
- **Prediction:** the calibration first (55 %); never resend, accept the loss (25 %); another approach (20 %).
- **Peter:** "yes pls"
- **Score:** hit. The keyword screen failed the calibration: the blocked windows ranked from 50th to 2,016th of 5,591.
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)
- **Applies to:** #596

### 2026-11-04 · Guard models compared on Peter's computer first

- **Kind:** cost
- **Situation:** after the keyword screen failed, Peter ruled out guard models built on Meta's Llama. Offered: (a) gpt-oss-safeguard-20b with a written policy, on a GPU server rented for a few hours (recommended); (b) a small guard model on the lab server's CPU; (c) wait for OpenAI's answer first.
- **Prediction:** (a) (45 %); (b) (30 %); (c) (25 %).
- **Peter:** "what about running the models on this machine? ... Just to speed up the comparison ... Then we'll select one, if it exists, suitable for the VM"
- **Score:** miss: none of the three. The candidates were compared on his own computer.
- **Why it missed:** renting hardware was proposed before the hardware at hand had been used to explore.
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)

### 2026-11-04 · Whom Loore helps most

- **Kind:** product scope
- **Situation:** a brainstorm in local Loore on whom to invite to the Beta from the lab's 2,000 Community Archive profiles. The first question: who is the one person Loore helps most?
- **Prediction:** someone in a transition who keeps restating intentions without acting on them (40 %); a builder or writer with a long project who loses threads (25 %); someone who already reflects or journals, in public or with AI (20 %); he rejects a single persona (15 %).
- **Peter:** "obviously somebody like me" · said he doesn't know what the 2,000 profiles hold, and asked for a few promising profiles found by a crude method, to see its flaws and get ideas (not quoted in the notes).
- **Score:** miss: none of the options.
- **Why it missed:** the options were personas. For who the user is, Peter starts from himself, and he wants concrete examples before choosing a method.
- **Source:** Loore, node 201598, 2026-11-04 (Opus 5.5)

### 2026-11-04 · "A few dollars" for scoring 2,000 profiles

- **Kind:** cost
- **Situation:** proposed three crude ways to find candidates (profiles nearest to his by embedding; a cheap model's scores for benefit and openness; a model lists his traits from his Loore and scores the others on them), top 5 each, at "a few dollars".
- **Decision:** gave the cost as "a few dollars" without computing it.
- **Peter:** "a few dollars? That's quite a lot for 2000 profiles"
- **Score:** miss. Computed, the two model passes together on Haiku 5.5 Batch with the embeddings came to about $0.56.
- **Why it missed:** a ballpark stood in for a number, and it was several times too high. When cost comes up, the computed figure goes in the reply.
- **Source:** Loore, node 201600, 2026-11-04 (Opus 5.5)

### 2026-11-04 · The candidate scoring runs on Luna, not Haiku

- **Kind:** provider
- **Situation:** proposed the second and third methods as one pass on Haiku 5.5 Batch with the embeddings, about $0.56, also to keep the profiles away from OpenAI while it reviewed the blocked requests.
- **Prediction:** yes (70 %); yes, with a stronger model (15 %); separate passes or another change (15 %).
- **Peter:** methods 1 and 2 on GPT-6 Luna, method 3 later; first finish the lab's last profiles live; asked why the combined pass costs barely more (not quoted in the notes).
- **Score:** miss
- **Why it missed:** he keeps an experiment on the provider whose models built the profiles; the reason about OpenAI's review did not weigh with him.
- **Source:** Loore, node 201602, 2026-11-04 (Opus 5.5)

### 2026-11-04 · The second and third methods in one pass

- **Kind:** cost
- **Situation:** after it was explained that the combined pass reads each profile once: methods 2 and 3 together ($0.51), or method 2 alone ($0.39)? Recommended both; without an answer, method 2 alone.
- **Prediction:** both (60 %); method 2 alone (35 %).
- **Peter:** "let's run the method two and three together"
- **Score:** hit
- **Source:** Loore, node 201604, 2026-11-04 (Opus 5.5)

### 2026-11-04 · The fourth score: latent potential, not current capacity

- **Kind:** product scope
- **Situation:** Peter added a line of selection: people who use specific capacities for the benefit of others, from an embodied place. Proposed it as a fourth score, "a specific capacity, used for others, from an embodied place", on the top 200 only (about $0.04).
- **Prediction:** right as it is (55 %); he adds or changes an element (35 %).
- **Peter:** "the willingness and the signs of a latent potential to act for the benefit of others from an embodied, integrated place, even while, or especially while that capacity is still lacking, or only being built."
- **Score:** miss: the 35 % option. The score looks for latent potential; people who already act this way are still wanted.
- **Why it missed:** his "specific capacities" was read as a capacity shown now. The greatest leverage he sees is in potential not yet realised.
- **Source:** Loore, nodes 201612 and 201616, 2026-11-04 (Opus 5.5)

### 2026-11-04 · Stop the lab once the scoring is done

- **Kind:** cost
- **Situation:** the lab server was still running after the profile run; asked whether to stop it once the scoring of Beta candidates finished.
- **Prediction:** stop it (60 %); keep it for more experiments on the profiles (35 %).
- **Peter:** "yes, stop it for now"
- **Score:** hit
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)

### 2026-11-04 · Granite Guardian named the best guard model

- **Kind:** testing
- **Situation:** the guard comparison ran four models over 27 windows, 7 of them blocked by the provider. The builder named Granite Guardian 4.1 the best, from one threshold (5 of 20 passed windows flagged, against 6 for Shieldstral, a difference of one window) and its low scores on passed windows.
- **Decision:** named Granite Guardian the best of the four.
- **Peter:** "why do you think GG is best? The rank seems very close to the others. It's not a clear win."
- **Score:** miss. Over the whole ranking (AUC), Shieldstral 0.78, Granite 0.73 and gpt-oss-safeguard 0.69, with a standard error of about 0.12 from 7 blocked windows: no model wins.
- **Why it missed:** with so few positive cases, a single threshold was read as a ranking, and good calibration was counted although it does not matter for a ranking. A whole-ranking measure and the noise go first.
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)

### 2026-11-04 · The guard test's window texts deleted

- **Kind:** privacy
- **Situation:** the guard comparison's folder held 167 window texts and two chunk files (224 MB, with the posts' text three times over) besides the scores, code and logs (about 11 MB). Asked to delete the texts and chunks.
- **Prediction:** yes, delete them (85 %).
- **Peter:** agreed to delete the windows and chunks (not quoted in the notes).
- **Score:** hit
- **Source:** Claude Code session 2026-11-04 (Opus 5.5)

### 2026-11-05 · #589's cost estimate: a margin on the spend cap

- **Kind:** cost
- **Situation:** Peter revised his answer of 2026-10-22 (entries "#589: a build over the user's spend headroom" and "#589's hold on a build's cost estimate"): "we should make at least a rough estimate how much the to-be-submitted job will cost and whether it can reasonably fit into the cap · there should be enough room for estimation error, running a few dollars over the cap is fine for batch profile generation. But this check should prevent really large jobs when the user is at cap, or close to it". Recorded it in Loore as: hold the build when the estimate is more than $5 above the remaining headroom.
- **Decision:** a $5 margin above the remaining headroom before a build is held.
- **Peter:** "no, this is wrong. The estimate should fit into the cap. But I said we're fine overshooting the cap little bit, in case the estimate is too crude. Better err on the job going through leading to $2-$3 overshoot, than postponing it for a month"
- **Score:** miss. Built as: the expected cost (measured mean output per call) must fit the remaining headroom, with no margin.
- **Why it missed:** the tolerance he gave for a crude estimate was turned into a margin on the gate. His point was where the estimate's error should fall: towards sending.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589
- **Rule:** candidate: an estimate that gates a job is the expected cost, not a padded one; when unsure, let the job through.

### 2026-11-05 · Builds after imports (#598): now, and where

- **Kind:** product scope
- **Situation:** Peter asked that an import only mark the profile as needing a build and that the build start after a quiet period (filed as #598). Asked whether to build it now, as a PR stacked on #589.
- **Prediction:** build now, stacked on #589 (55 %); file only and build later (30 %); a different window or trigger (15 %).
- **Peter:** "could we build it within this PR?"
- **Score:** hit. Built now, inside #589 rather than stacked on it.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589, #598

### 2026-11-05 · #598's quiet period: a new hour or the existing 30 minutes

- **Kind:** UX
- **Situation:** how long after the last import a profile build waits.
- **Prediction:** proposed 1 hour since the last import finished, as a new setting.
- **Peter:** "there is a pre-existing inactivity window in the code. I believe it's 30 minutes. I'd use the same here"
- **Score:** miss. Built with `MIN_INACTIVITY` (30 minutes), which already gated profile updates.
- **Why it missed:** proposed a number before searching the code for an existing inactivity window.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589, #598
- **Rule:** candidate: before proposing a new threshold, look for the one the code already uses for the same kind of wait.

### 2026-11-05 · Testing the Opus finals and the merge prompt

- **Kind:** testing
- **Situation:** after the Opus-versions runs, proposed a free check of the Opus finals on the sensitive passages and the Shadow Map's tone, and a test of two merge-prompt changes (a recency rule and longer sections), four merges each on Batch, about $2–3.
- **Prediction:** the free check (85 %); the merge-prompt test (65 %).
- **Peter:** "1 and 2: yes"
- **Score:** hit + hit.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · Three more merges of the Opus versions

- **Kind:** testing
- **Situation:** the core-fact gap between prod and the Opus-windows final was within the variation of a single merge. Offered three more merges of the same 26 versions, about $0.75.
- **Prediction:** yes (60 %).
- **Peter:** "yes pls, run it"
- **Score:** hit. The four merges spread over 6 core facts; their mean matched prod.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · The version model for imports when only one provider may be used

- **Kind:** cost
- **Situation:** Opus 5.5 versions matched prod on facts and had none of Haiku's misreadings, but cost about $50 once for a 14M-unit import against about $7 with Haiku. Recommended Opus versions for Anthropic users.
- **Prediction:** Opus versions for everything (45 %); Haiku for imports, Opus for writing done in Loore (25 %).
- **Peter:** "I'd keep haiku 5.5 for users, who didn't allow both providers. It's for imports only anyway. Regular prod updates will get Opus in that case"
- **Score:** miss.
- **Why it missed:** weighed facts per window over a one-time cost; Peter's frame is that imports are a one-time background read and regular updates carry the quality.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589, #596

### 2026-11-05 · An OpenAI user's preferred model

- **Kind:** provider
- **Situation:** describing the single-provider path for OpenAI users, stated that "the user's preferred model" would mean GPT-6.1 Sol versions.
- **Decision:** treated Sol as an OpenAI user's preferred model.
- **Peter:** "you are getting this repeatedly wrong. Sol is not likely to be set as a user preferred model. Astra is the frontier model and I'm confident it will get it approx similarly well as Opus 5.5"
- **Score:** miss.
- **Why it missed:** equated the model #589 uses for OpenAI merges with the model users choose; GPT-6 Astra is the OpenAI counterpart of Opus 5.5.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · The merge of a one-window chained update

- **Kind:** product scope
- **Situation:** Peter wants one-window updates chained, with the user's preferred model writing the version and the merge. A large profile has too many versions for one integration call. Options: (a) #589's group and final merges with the chained version in place of an independent one; (b) a two-input merge; (c) no merge.
- **Prediction:** (a), recommended (50 %).
- **Peter:** "a)"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · The merge of a one-window chained update: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "log this as a miss, I think it was clear and it was also your recommendation, you shouldn't have need to ask me" · "you should also log a hit with your recommendation of (a) to be fair. You predicted it correctly to be the best option, you should just have been more confident and not escalate it to me"
- **Score:** miss.
- **Why it missed:** the recommendation followed from his rules; low confidence (50 %) was read as a reason to ask.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · #596 follows the new rules after #589

- **Kind:** process
- **Situation:** #596 (built in another session, stacked on #589) hardcoded Haiku windows for small Anthropic builds and Luna then Sol for the lab. Recommended building the new rules into #589 first and then updating #596.
- **Prediction:** update #596 after #589 (55 %).
- **Peter:** "yes to both"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589, #596

### 2026-11-05 · Only the newest chained version in the merges

- **Kind:** product scope
- **Situation:** the #589 builder kept every chained version of the regular updates in later group and final merges. Overrode it: only the newest chained version, to keep the merge input bounded.
- **Decision:** only the newest chained version takes part in merges (sent to the builder; nothing was pushed).
- **Peter:** "no, this is wrong. The last version of a chain is heavily biased towards the last window. All chained versions should go to the merge"
- **Score:** miss. The builder's original choice stands.
- **Why it missed:** treated a chained version as a summary of all the writing; the integration step was added on 2026-02-24 because the last chained version over-indexes on the most recent chunk.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · Starting the lab during a provider policy review

- **Kind:** release/ops
- **Situation:** the stopped lab VM had to be started to read batch metadata for a provider support request. Its worker could have run queued tasks that call the provider. Asked whether to start it.
- **Prediction:** start it (70 %).
- **Peter:** "the jobs should have already finished on lab and the regular ones should be turned off · start the lab, check this is correct, and then pls proceed"
- **Score:** hit. The lab's profile driver was still enabled at boot; it ran for 6 seconds and sent nothing. It is now disabled.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)

### 2026-11-05 · A Shadow Map tone test in the merge prompt

- **Kind:** testing
- **Situation:** after the merge-prompt tests, offered four more merges (about $1) with a prompt change for the Shadow Map: claims only on his own words, interpretation labelled as a possibility. He had said the Shadow Map frames good observations harshly.
- **Prediction:** yes, test it (60 %); file an issue only, for later (20 %); leave it (20 %).
- **Peter:** "no"
- **Score:** miss.
- **Why it missed:** took his dislike of the tone as a wish to test a fix at once. His reason was not recorded; the answer suggests the tone is not for #589's evaluation.
- **Source:** Claude Code session 2026-11-05 (Opus 5.5)
- **Applies to:** #589

### 2026-11-05 · Haiku's misreadings: no prompt lines in #589

- **Kind:** product scope
- **Situation:** after the reruns of the qualifiers test (entries "Haiku's versions on sensitive passages: test one prompt line" and "The qualifiers test's merge: rerun or decide"): with a line in the version prompt and a matching line in the merge prompt, Anthropic profiles no longer misread the two sensitive passages, but still left them out. Options: (a) add both lines to #589, for Anthropic builds only (recommended); (b) leave #589 as it is; (c) another test with a merge instruction that keeps such passages in the writer's own terms.
- **Prediction:** (a) (45 %); (c) (35 %); (b) (10 %); other (10 %).
- **Peter:** "I'm still not decided ... I think it's largely a Haiku artifact ... I'm leaning against the two lines on general, because if something actually bad was described in the data, user's own framing would hide it."
- **Score:** miss: he leaned to (b), and #589 merged on 2026-11-06 without the lines.
- **Why it missed:** the lines were weighed only as protection against a misreading. Peter also weighed what they would hide: a user's own framing can cover something that is really harmful.
- **Source:** Loore, node 201633, 2026-11-05; the question was put on 2026-10-23 (Opus 5.5)
- **Applies to:** #589

### 2026-11-06 · #599 built inside #589

- **Kind:** product scope
- **Situation:** #589 had the consent column but no question; asked whether to build the question (#599) now as its own PR on top of #589.
- **Prediction:** yes, now (70 %); after #589 merges (20 %); other (10 %).
- **Peter:** "yes, I want to merge these two together"
- **Score:** hit. Built inside #589's branch (as #598 was) instead of as a stacked PR.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #599

### 2026-11-06 · #599 built inside #589: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter: built #599 in #589's branch.
- **Score:** hit. He wanted the two merged together.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #599

### 2026-11-06 · A no does not cancel batches already sent

- **Kind:** privacy
- **Situation:** a user who answers "no" to using both providers after a yes: batches already sent to the other provider hold many users' requests, so one user's requests cannot be cancelled alone. Nothing new is sent after the no.
- **Decision:** no cancel of batches already sent; the answer applies before anything else is sent.
- **Peter:** "good"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #599
- **Rule:** "A user's model is theirs" in `LOORE-ESSENCE.md`.

### 2026-11-06 · A no does not cancel batches already sent: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "good"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #599

### 2026-11-06 · Where an artifact is deleted

- **Kind:** UX
- **Situation:** a preview of deleting an artifact. Recommended a ⋮ menu (Edit and Delete) at the end of the meta line, Delete only on custom artifacts, the node-deletion dialog, 30 days silent.
- **Prediction:** ⋮ menu (70 %); a link beside the history link (15 %); in the edit form (5 %); other (10 %). The dialog does not mention the 30 days (55 %).
- **Peter:** "Let's go with the kebab menu for web, and long press on the artifact bubble on iPhone"
- **Score:** hit. The placement was right; the 30 days and the build questions were not answered; the builder decided them under his rules (30 days not shown, as for nodes).
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #603, #605

### 2026-11-06 · The both-providers dialog wording

- **Kind:** user-facing text
- **Situation:** after Peter asked for the dialog to start with the test result and give fewer details on how the two providers are used, proposed: "In our tests, using both gave the best results. With both, your writing can be read by OpenAI's and Anthropic's models.", and an opening that names the profile as one example of background work.
- **Prediction:** confirmed as proposed (60 %); small edit (35 %); other (5 %). The opening accepted (70 %).
- **Peter:** "yes to both"
- **Score:** hit + hit.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #599

### 2026-11-06 · A sentence in the terms for the both-providers question

- **Kind:** user-facing text
- **Situation:** the terms already say that content may be sent to either provider. Recommended adding an optional sentence at the next terms update, not now.
- **Decision:** recommended adding the sentence at the next terms update.
- **Peter:** "no change pls"
- **Score:** partial. Not now was agreed; adding it later is not wanted.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #599

### 2026-11-06 · Telling Peter to merge #589, then #596

- **Kind:** release/ops
- **Situation:** #596 was stacked on #589. Told Peter to merge #589 and then #596, without retargeting #596's base to main first.
- **Decision:** told him the order without retargeting #596.
- **Score:** miss. He merged both; #596 landed in #589's branch, not main.
- **Why it missed:** did not check where the second merge would land. Fixed by cancelling #589's deploy and opening #602 (the branch to main), so one deploy carried both.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589, #596, #602
- **Rule:** candidate: before telling Peter to merge a stacked PR, retarget its base to main once the lower PR is in, or say so.

### 2026-11-06 · Profile and Todo in the artifact menu

- **Kind:** UX
- **Situation:** the preview of the artifact delete menu treated Profile and Todo as not being artifacts and gave them no menu.
- **Decision:** no menu on Profile and Todo.
- **Peter:** "profile and todo not being artifacts is only our internal thing, they should behave the same as Predictions which are built in, so can't be deleted, but are editable"
- **Score:** miss. Both got the menu with Edit only.
- **Why it missed:** followed the code's split between built-in pages and artifacts, not what the user sees.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #603, #605
- **Rule:** candidate: a user sees one kind of thing; internal categories do not decide the menu.

### 2026-11-06 · Fixing the stale artifact copies before reproducing them on the current model

- **Kind:** testing
- **Situation:** an issue about the model editing a stale copy of an artifact in a later turn. Started the builder on fixes without first reproducing it on the model users have now.
- **Decision:** started the fix builder without a repro on Opus 5.5.
- **Peter:** "have you replicated the artifact issue with Opus 5.5 locally? Otherwise I wouldn't care fixing it"
- **Score:** miss. The builder was paused.
- **Why it missed:** the report came from a run on an older model, and the current model was not checked.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604
- **Rule:** candidate: reproduce a model-behaviour bug on the current model before building a fix.

### 2026-11-06 · Fixing the stale artifact copies before reproducing them: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "have you replicated the artifact issue with Opus 5.5 locally? Otherwise I wouldn't care fixing it"
- **Score:** miss.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604

### 2026-11-06 · A local repro of the stale copies on Opus 5.5

- **Kind:** testing
- **Situation:** offered a local run on Opus 5.5 (about 10 trials of a write followed by an edit in a later turn, inline and custom artifacts, $2 to $4).
- **Prediction:** yes (65 %); drop the issue (25 %); other (10 %).
- **Peter:** "yes pls"
- **Score:** hit. Opus 5.5 failed 0 of 45 writes; the older control model failed 5 of 5 memory trials. Peter then set the design (a diff in the history, a version check on all writes), and #604 was reopened.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604, #606

### 2026-11-06 · Fixes A, B and C for the stale copies, without asking

- **Kind:** product scope
- **Situation:** listed fixes A to D for the stale copies. Built A, B and C (root-cause fixes) at once; D (show a failed artifact update to the user) was asked, with a prediction of yes (70 %) and no answer.
- **Decision:** built A, B and C without asking.
- **Score:** not scored. Peter later replaced A with his own design (a version check on every write); B stayed.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604, #606

### 2026-11-06 · Fixes A, B and C for the stale copies: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Score:** not scored.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604, #606

### 2026-11-06 · Replaying the thread's own artifact writes

- **Kind:** product scope
- **Situation:** Peter's idea for the stale copies was a system node in the thread. Proposed instead a replay at assembly time: each earlier write returns "updated to vN" and the diff through the tool-result channel, built from the two stored version ids.
- **Decision:** render-time replay instead of a node.
- **Peter:** "yes pls"
- **Score:** hit. He also set a version check on all writes, the current text in a refusal, and a diff in the Actions taken row on demand.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604, #606

### 2026-11-06 · Putting the tool call and its parameters in the history

- **Kind:** product scope
- **Situation:** listed five fixes for the stale copies and left out replaying the tool calls with their parameters in later turns' history.
- **Decision:** five options inside the current design.
- **Peter:** "why didn't you name putting the function call incl. its parameters into the conversation history?"
- **Score:** miss.
- **Why it missed:** took the investigator's options inside the current design instead of asking why tool arguments are dropped from history.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604

### 2026-11-06 · Calling a slow deploy step stuck

- **Kind:** release/ops
- **Situation:** the deploy's package-install step had run for 30 minutes. Called it stuck, proposed cancelling and rerunning, and did so once with Peter's yes, without seeing the live log.
- **Decision:** judged "stuck" from the step's status.
- **Peter:** "I've been watching it from time to time, it's moving, but very slowly. Cancellation wouldn't help"
- **Score:** miss. The rerun restarted a slow but moving install.
- **Why it missed:** an in-progress status says nothing about progress.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #605
- **Rule:** candidate: ask for the live log or wait before cancelling a step.

### 2026-11-06 · Running the 5.5 test before the prompt clause was fixed

- **Kind:** testing
- **Situation:** Peter removed one sentence from the artifact prompt. Started the Opus 5.5 rerun on exactly his edit while telling him that a remaining clause in the same sentence would likely still block reads.
- **Decision:** ran the test on the edit as it was.
- **Peter:** "you shouldn't have run the test when the fix is not expected to work"
- **Score:** miss. The test was stopped.
- **Why it missed:** named the clause as a problem and ran anyway, instead of raising it first.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604

### 2026-11-06 · Running the 5.5 test before the prompt clause was fixed: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "you shouldn't have run the test when the fix is not expected to work"
- **Score:** miss. The clause should have been raised first and the test run after his answer.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #604

### 2026-11-06 · No changelog entry for #606

- **Kind:** user-facing text
- **Situation:** #606 changes how the model edits artifacts across turns. Left out a changelog entry.
- **Decision:** no changelog entry.
- **Peter:** "no changelog pls for 606"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #606

### 2026-11-06 · Recording for a provider support case

- **Kind:** process
- **Situation:** a provider support case needed evidence of the batches. Offered (a) a reply first asking whether IDs, timestamps and error lines suffice, or (b) a terminal script fetching the batches and their error files live from the API (no content), recorded with two or three dashboard pages.
- **Prediction:** script and recording (45 %); reply first (40 %); dashboard and downloaded files (15 %).
- **Peter:** chose (a), a reply first
- **Score:** miss.
- **Why it missed:** chose the stronger evidence over asking whether the cheaper one was enough.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #589

### 2026-11-06 · Fixing leftover audio files of purged nodes

- **Kind:** privacy
- **Situation:** after checking the audio files left behind by purged nodes, started a fix: node cleanup deletes the node's audio files, plus a one-off script that reports first and deletes on --apply. Peter runs the one-off script himself.
- **Decision:** started the fix PR; the clean-up of existing files stays his step.
- **Score:** not scored.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #608

### 2026-11-06 · Fixing leftover audio files of purged nodes: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Score:** not scored.
- **Source:** Claude Code session 2026-11-06 (Opus 5.5)
- **Applies to:** #608

### 2026-11-09 · Profile batches of up to 100 MB and 40 minutes of rendering in one task

- **Kind:** reliability
- **Situation:** Peter asked on 2026-10-21 that all of a build's versions go out on Batch at once. #589 built this as one submission per user, split only above 100 MB (half of OpenAI's 200 MB input-file limit), with every prompt held in the worker until the submit and up to 2,400 s of rendering in one task. Its own estimate for the multi-million-unit tester was 60–110 MB of prompts. On 2026-11-07 that build rendered about 161 windows in one task; the production host ran out of memory and the service stopped answering for about 50 minutes. The hard time limit then killed the task, the broker delivered it again and the hourly seeder started a second run beside it.
- **Decision:** read "all at once" as the largest submission the provider takes, held whole in one worker (builder of #589, accepted by merge on 2026-11-06).
- **Peter:** "I assume that's the provider limit, which I asked for - I wanted to maximize the provider limit, but in hindsight, it seems like it was very predictable that that the production VM would get swamped by this big number of jobs submitted in one batch."
- **Score:** miss. #611 lowers the defaults to 15 MB per submission and 600 s per task and adds a run lock; the windows still go out on Batch in the same pass.
- **Why it missed:** the limit was sized for the provider, not for the memory of the host the task runs on. The builder had its own 60–110 MB estimate, and the project notes recorded an earlier out-of-memory crash from building one large export on that host, but the two were not put together.
- **Source:** incident 2026-11-07, traced in Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #589, #611, #612
- **Rule:** candidate: size anything a task holds in memory for the production host, not for the provider's limit.

### 2026-11-09 · Profile batches of up to 100 MB and 40 minutes of rendering in one task: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before. When Peter asked for all versions on Batch at once, the builder knew the size of the largest expected build and the host it would run on, and built it without raising the memory risk.
- **Decision:** decided without asking Peter.
- **Peter:** "I think you could have known better than me and raised this to me when I made that request. You should have escalated this."
- **Score:** miss.
- **Why it missed:** the request was treated as settling the batch size, so the builder's own estimate was never weighed against the host's memory as a question for Peter.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #589
- **Rule:** candidate: a request sets the goal, not its consequences. When the builder knows something Peter likely doesn't (the code, its own estimates, the limits of the server and services, past incidents, the largest users) and it shows a risk he hasn't weighed, the builder raises it when he asks, with the numbers and a recommendation, before building the request as stated.

### 2026-11-09 · Lowering the profile limits on prod before the diagnostics came back

- **Kind:** release/ops
- **Situation:** while the incident's logs were not yet read, recommended setting the two profile limits to 15 MB and 600 s in the production environment and restarting Celery, as a reversible stop-gap.
- **Prediction:** Peter sets them now (75 %).
- **Peter:** (no words; the log output he ran showed both lines set)
- **Score:** hit.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #611

### 2026-11-09 · Building fixes for the incident and the failing cleanup

- **Kind:** reliability
- **Situation:** after the incident's cause was confirmed from the logs, started two PRs: the guards against a frozen server (#611) and the daily cleanup that failed on Postgres (#610), which the same logs had shown.
- **Decision:** started both PRs; Peter merges.
- **Peter:** "can you build PRs for these 3 issues and merge them into one merge train together with the 2?"
- **Score:** hit. He kept both and added the three follow-up issues to the same train.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #610, #611

### 2026-11-09 · Building fixes for the incident and the failing cleanup: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before. Peter had asked only for an investigation.
- **Decision:** decided without asking Peter.
- **Peter:** "can you build PRs for these 3 issues and merge them into one merge train together with the 2?"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #610, #611

### 2026-11-09 · Three follow-up issues from the incident

- **Kind:** process
- **Situation:** proposed filing three issues: one metadata read per profile pass instead of one per window, long jobs in their own worker with a memory limit, and the daily cleanup at a fixed time of day.
- **Prediction:** yes to filing them (80 %).
- **Peter:** "yes, file them, but pls explain a) more closely in one paragraph?"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #612, #613, #614

### 2026-11-09 · Building #608 and #610 without checking open PRs

- **Kind:** process
- **Situation:** #608 (audio of deleted entries, 2026-11-06) and #610 (the cleanup's Postgres failure, 2026-11-09) were built while #558, inside the unmerged train #581, already held the same cursor fix and the deleted-entry audio work.
- **Decision:** built both fixes after checking main and the board's issues, not the open PRs inside unmerged trains.
- **Peter:** (none; found by the builder while updating the board)
- **Score:** miss. Two PRs duplicate parts of #558; the overlap is resolved when #581 is merged with main.
- **Why it missed:** the check for existing work covered main and the issues, and a reviewed fix that waits in a train is in neither.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #558, #581, #608, #610
- **Rule:** candidate: before building a fix, search open PRs and unmerged trains for the same files and issue.

### 2026-11-09 · How long the background worker drains at a deploy

- **Kind:** release/ops
- **Situation:** with the queue split (#579, shipped in #616) switched on, a deploy restarts the background worker. As built, it drained for 90 s like today's single worker, then cut off a running job (an archive import, a profile render). A longer drain lets that job finish; replies don't wait behind this worker, except in a deploy with a migration, where all workers stop first.
- **Prediction:** keep 90 s (the recommendation in #579's body, 2026-10-21).
- **Peter:** "5 minutes"
- **Score:** miss. The background worker now drains for up to 5 minutes, with a SIGKILL backstop at 7 minutes.
- **Why it missed:** the recommendation carried over the 90 s chosen for a worker that replies wait behind; for a worker nobody waits behind, finishing the job weighs more than a shorter deploy.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #579, #616, #618

### 2026-11-09 · Switching the queue split on right after the deploy

- **Kind:** release/ops
- **Situation:** train #618 shipped the queue split (#579, in #616) switched off. Switching it on gives replies their own worker with 3 processes and background jobs a worker with 2, at about 0.35 GB more memory at rest, on a server that had run out of memory two days earlier. The recommendation was to wait: the heavy-job slot already keeps 3 of the 4 processes free for replies; switch on after a server upgrade, or once replies are seen waiting behind background jobs.
- **Prediction:** wait (65 %).
- **Peter:** "what runbook? How do I do 1?" · "pls specific commands for step 4 and on"; he then switched it on, about 15:35 UTC, and sent the check output.
- **Score:** miss. With the split on, the reply worker holds 432 MB at rest and the background worker 318 MB, well under their limits; a reply ran on the reply worker in 1.9 s.
- **Why it missed:** the prediction rested on the memory cost and on the heavy-job slot. It gave too little weight to the outage two days earlier, in which replies stopped behind a profile build, and to the per-worker memory limits #616 had just added, which contain the extra risk.
- **Source:** Claude Code session 2026-11-09 (Opus 5.5)
- **Applies to:** #579, #616, #618

### 2026-11-10 · A save during a rebuild ended the pending merge of an older edit

- **Kind:** data safety
- **Situation:** while a rebuild still has to merge an older edit of the user's (an import of older writing re-tips a chained profile, or a chained from-scratch rebuild), the Profile page shows the rebuild's starting copy or its unfinished steps, without that edit. #414 decided that any version the user saves meanwhile ends the pending merge, on the assumption that the new version contains the older edit. A save of the shown copy doesn't contain it, so the older edit is never merged and stays only in the history.
- **Decision:** the newer version wins: the next run builds on it, and the pending merge is cleared on any AI-readable save (#414, accepted by merge in #548).
- **Score:** miss, traced from issue #619 (found in #569's review, confirmed on main after train #581 with a local test).
- **Why it missed:** the decision was checked against an edit of the profile the user already had, which contains the older edit. The builder could have seen that the page shows the re-tip copy and the rebuild's steps, which don't, and checked descent from the pending version before clearing it.
- **Source:** issue #619, 2026-11-10; Claude Code session 2026-11-10 (Opus 5.5)
- **Applies to:** #414, #548, #619, #569

### 2026-11-10 · Try again for users without craft mode

- **Kind:** UX
- **Situation:** #561 brings back the LLM Response button after an automatic reply failed or never started, for craft mode only. A user without craft mode has no way to ask for the reply again. Recommended: a plain Try again for everyone.
- **Prediction:** yes (65 %).
- **Peter:** "yes"
- **Score:** hit. Built as its own PR, with the protections #561 has (not while an upload transcribes).
- **Source:** Loore voice review, node 201651, 2026-11-10; questions from the train #581 summary (node 201566), Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #561, #416

### 2026-11-10 · Older profile edits merged only where newer edits didn't change the lines

- **Kind:** data safety
- **Situation:** #569 merges every round of a user's profile edits at a rebuild, oldest first. As built, a sentence the user added in one edit and deleted in a later one can come back. The options: (a) as built, (b) only the newest edit, as main does, (c) merge an older edit only for the lines the newer edits didn't change. Recommended (c).
- **Prediction:** (c) (50 %).
- **Peter:** "let's go with c)" · "but if" (the answer ends there); asked about it: "what 'but if'?", so no condition
- **Score:** hit.
- **Source:** Loore voice review, node 201651, 2026-11-10; questions from the train #581 summary (node 201566), Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #569, #421

### 2026-11-10 · Root-level Markdown files keep deploying

- **Kind:** release/ops
- **Situation:** since #581 a push that only changes `docs/` doesn't deploy; `CLAUDE.md` at the repo root is outside it, so #620 deployed. Proposed: add root-level `*.md` (not `backend/user_changelog.md`, which the server reads) to the deploy's skip list.
- **Prediction:** yes (80 %).
- **Peter:** "no"
- **Score:** miss. The skip list stays `ios/**` and `docs/**`.
- **Why it missed:** a deploy for a root Markdown change is rare and costs only a restart; the prediction counted the restart as a cost Peter wants to avoid.
- **Source:** Claude Code session 2026-11-10 (Opus 5.5)
- **Applies to:** #581, #620

### 2026-11-10 · No rebuild of existing profiles after #551 and #565

- **Kind:** cost
- **Situation:** #551 leaves the export's preamble out of profile builds, and #565 makes every entry a profile window selects reach the model. Existing profiles were built without these fixes. A rebuild would apply them at once, at the cost of a full build per user.
- **Prediction:** rebuild Peter's own profile first and compare (55 %); rebuild everyone 20 %; no rebuild 25 %.
- **Peter:** "no rebuild in either PRs"
- **Score:** miss. Profiles take the fixes at their next regular update.
- **Why it missed:** the prediction weighed a visible quality check above cost; Peter let the regular updates carry the fixes.
- **Source:** Loore voice review, node 201651, 2026-11-10; questions from the train #581 summary (node 201566), Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #551, #565

### 2026-11-10 · One follow-up issue for the two parts of #558 the merge dropped

- **Kind:** process
- **Situation:** the merge of main into train #581 dropped #558 for #608 and #610, including two parts main lacks: removing a Voice session's drafts folder after its recording moves to the entry, and a wrong-database guard for the audio purge script. Recommended: file one issue for both, not built now.
- **Prediction:** yes, file both (80 %).
- **Peter:** "file the recording deletion, but not the guard pls"
- **Score:** partial. Filed as #621 (the recording); the guard is not filed.
- **Source:** Loore voice review, node 201651, 2026-11-10; questions from the train #581 summary (node 201566), Claude Code session 2026-10-21 (Opus 5.5)
- **Applies to:** #558, #581, #621

### 2026-11-10 · pgvector waits for the server move

- **Kind:** release/ops
- **Situation:** #580's pgvector ranking needs the extension installed on the server. The server's Postgres is an old major version that pgvector no longer packages; the alternative is compiling an older pgvector release on a server due to be replaced. Recommended: leave it off and install it on the new server during the move.
- **Prediction:** wait for the move (75 %).
- **Peter:** "yes, leave it off until the move"
- **Score:** hit. Search keeps ranking in Python until then.
- **Source:** Claude Code session 2026-11-10 (Opus 5.5)
- **Applies to:** #580, #331

### 2026-11-10 · The two users the Account page may have moved to Anthropic stay there

- **Kind:** provider
- **Situation:** #555's second count found two users with Opus 5.5 saved whose last reply before 2026-09-24 ran on OpenAI (GPT-6 Astra, GPT-6 Luna). The Account page bug only overwrote a retired saved model, and both of those models were still offered, so the counts don't show the page made the switch. Recommended: leave both on Anthropic.
- **Prediction:** leave them (55 %); ask the two users 35 %; restore 10 %.
- **Peter:** "yes, leave as they are"
- **Score:** hit.
- **Source:** Loore voice review, node 201654, 2026-11-10; Claude Code session 2026-11-10 (Opus 5.5)
- **Applies to:** #555, #487

### 2026-11-10 · #593: a re-import with AI usage left as the dialog opened

- **Kind:** data safety
- **Situation:** #593 makes the import dialog start AI usage at Chat instead of None (Peter, 2026-10-22). On a re-import, the value the dialog sends is applied to the archive's entries already in Loore. Proposed as the default: when the user leaves the setting as it opened, the entries already imported keep their AI usage and only the new ones get Chat; a value the user picks applies to all of them, as before.
- **Prediction:** the default (65 %); a line in the dialog with a count (20 %); as the issue specified, every entry of the archive takes the value shown (15 %).
- **Peter:** "no, if chat is selected (even though by default), chat is used on all entries"
- **Score:** miss. Built in #623: the value the dialog shows applies to the archive's existing entries whether the user picked it or not.
- **Why it missed:** the builder added a special case to protect the AI usage of entries already imported from a value the user never chose. Peter chose the plain, consistent rule: the value the dialog shows is the value Loore uses.
- **Source:** Loore voice review, node 201658, 2026-11-10; prediction in the issue triage brief of 2026-10-22 (Opus 5.5)
- **Applies to:** #593, #623

### 2026-11-10 · #593: the starting AI usage of accounts set to None or Train

- **Kind:** UX
- **Situation:** with the import dialog no longer starting at None, which value does it start at for accounts whose AI usage setting is not Chat? Proposed as the default: an account set to None starts its imports at None, and accounts set to Chat or Train start them at Chat.
- **Prediction:** the default (55 %); Train accounts start at Train, so the dialog follows the account's setting fully (30 %); every account starts at Chat (15 %).
- **Peter:** "it should simply follow the account's setting. I would not complicate it further."
- **Score:** miss. Built in #623: every import dialog, on the web and the iPhone, starts at the account's AI usage setting.
- **Why it missed:** the builder added a special case for Train accounts that kept their imports off Train unless picked. Peter chose the plain rule, the account's setting with no exception, which was the second guess.
- **Source:** Loore voice review, node 201658, 2026-11-10; prediction in the issue triage brief of 2026-10-22 (Opus 5.5)
- **Applies to:** #593, #623

### 2026-11-10 · The issue triage briefs of 2026-10-22: ask or decide

- **Kind:** escalation
- **Situation:** the issue triage voice review of 2026-10-22 put one to three questions each about #588 (Circles on the text-mode start), #590 ("Delete all my content"), #591 (the export of large accounts), #592 (entry headers in exports) and #594 (the spend cap's carry) to Peter, each with a default or a recommendation, and asked whether each was ready to build. By 2026-11-10 none of them had been built.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "Do they really need me, or could you decide them based on the decision log yourself?"
- **Score:** miss. On 2026-11-10 the builder (Fable 5.2) decided the questions itself in new briefs; its choices are rows in "Decided by the builder" (#626, #627, #629, #630, #631). The 2026-10-22 predictions for these questions are not scored, since Peter did not answer them.
- **Why it missed:** each question already came with a default the builder was ready to build, most of the choices could be changed after a merge, and the new briefs settled them from rules and entries already in the log, at 60–90 % confidence. Asking held five issues for nearly three weeks.
- **Source:** Claude Code session 2026-11-10; the briefs were written in Claude Code session 2026-10-22 (Opus 5.5)
- **Applies to:** #588, #590, #591, #592, #594

### 2026-11-10 · Circles: one note to a reader the first time only

- **Kind:** UX
- **Situation:** at Peter's request, instead of #588's question, the builder designed the Circles feature: a design brief in Loore and a mockup of seven screens. A circle is a named list of people that only its owner sees; an entry is shared with chosen circles; readers find it on a page of entries shared with them. Five questions went with the design, and it decided some things without asking, among them how a reader learns of a shared entry: no email per entry, and one in-app note the first time someone shares with them.
- **Decision:** one in-app note the first time only, no email.
- **Peter:** "I'd like such notice for every new note shared with me by default" · "Don't show Anna's entries would prevent that for that user"
- **Score:** miss. #631 sends a note for each shared entry, with "Don't show <name>'s entries" on it.
- **Why it missed:** fewer notes were chosen to keep Loore calm, although the design already let a reader stop one person's entries, which is the control Peter pointed to.
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-10 · Circles: readers don't see each other

- **Kind:** product scope
- **Situation:** as in the entry before. The first question: a circle is the owner's private list, and its members see neither the circle nor each other unless they reply; or a circle is a shared group.
- **Prediction:** the private list, readers apart (60 %); shared groups (25 %); other (15 %).
- **Peter:** "there should be an icon in the footer ... showing circles and mouse-over should display a list of people who will see it. Sending a reply should pop up a dialog saying who will see it, with the possibility to don't show this dialog for this thread anymore" · "there should be a freeform input text field which would allow the author to send this to a one off list of usernames"
- **Score:** miss, for the part that readers don't see each other: an entry shows who can read it, and a reply names its readers before it is sent. Whether a circle is a private list or a shared group was not answered; the builder kept the private list. The one-off list of names for a single entry was in neither the design nor the prediction.
- **Why it missed:** readers knowing about each other was treated as a cost to their privacy. For Peter, a writer needs to know who will see an entry or a reply before writing it.
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-10 · Circles: the note's small print

- **Kind:** user-facing text
- **Situation:** as in the entry before. The mockup's note to a reader came with a line of small print, written by the builder.
- **Decision:** wrote the note's small print.
- **Peter:** "this is too long in the dialog. But good decision to couple the two"
- **Score:** partial: the coupling in it was right, and the text too long for the dialog. Peter then edited the note's wording on the mockup himself.
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-10 · Circles: when to build it

- **Kind:** product scope
- **Situation:** as in the entry before. The question of when: build Circles after the Beta blockers (recommended), or for the Beta.
- **Prediction:** after the Beta blockers (60 %); for the Beta (30 %); other (10 %).
- **Peter:** "thx I really like this design. Could you create a PR implementing it both for web and iOS app?"
- **Score:** miss. Built at once for the web and the iPhone in #631, behind a flag that is off by default.
- **Why it missed:** the recommendation followed the order "Beta blockers first". Peter asked for the PR as soon as he had seen the design, as the pattern on recommendations to defer in `DECISION-PATTERNS.md` describes.
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-10 · Circles: a reader's AI

- **Kind:** privacy
- **Situation:** as in the entry before. The question about a reader's AI: no AI answers in a shared thread unless the reader asks; then the reader's own model reads the thread, only if the author's AI usage allows it, never into the reader's profile or context, and never for training.
- **Prediction:** as proposed (55 %); no AI for readers in the first version (30 %); other (15 %).
- **Peter:** "I actually like the AI reply design"
- **Score:** hit. #631 builds "Ask my AI".
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-10 · Circles: "Ask my AI" left out of the first build brief

- **Kind:** privacy
- **Situation:** as in the entry before. After Peter's "thx I really like this design" and his request for a PR, the brief for the builder left "Ask my AI" out, because he had not answered the question about a reader's AI.
- **Decision:** left "Ask my AI" out of the build brief until Peter answered.
- **Peter:** "I actually like the AI reply design"
- **Score:** miss. The builder was told to build "Ask my AI".
- **Why it missed:** "I really like this design" was read as not covering an open question that the mockup showed: its screen for reading a shared entry had the "Ask my AI" button.
- **Source:** Claude Code session 2026-11-10 (Fable 5.2)
- **Applies to:** #631

### 2026-11-10 · Circles: no invitations in the first version

- **Kind:** product scope
- **Situation:** as in the entry before. The question about people not on Loore ("Q2" after Peter's first answers renumbered the questions): only people with a Loore account can be added, found by their exact name; email invitations wait.
- **Prediction:** as proposed (65 %); invitations now (25 %); other (10 %).
- **Peter:** "Q2: yes, invitations are out of the first version"
- **Score:** hit.
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #631

### 2026-11-10 · Circles: the words

- **Kind:** user-facing text
- **Situation:** as in the entry before. The question about the words ("Q3" after the renumbering), each with a recommendation: "Only me / Circles / Everyone" for the three choices of who can read an entry (or "Private / Circles / Public"), "Shared with you" for the readers' page, "Your circles" for the owner's page.
- **Prediction:** he changes at least one of the words (60 %); he takes all of them (40 %).
- **Peter:** "Q3: 'Shared with you' (recommended)"
- **Score:** hit, for the readers' page: he took the recommended "Shared with you". He did not answer about the labels of the three choices; #631 uses the recommended "Only me / Circles / Everyone".
- **Source:** Claude Code session 2026-11-10, Circles design (Fable 5.2)
- **Applies to:** #631

### 2026-11-10 · Building the triage issues without a "ready to build": ask or decide

- **Kind:** escalation
- **Situation:** after the briefs for #588, #590, #591, #592 and #594 were decided again by the builder, Peter asked "what about the issues at 201586" (the triage brief's root) without a "ready to build" for any of them. Read it as a request to build and started builders for them, #588 as part of the Circles PR, at most three at a time.
- **Decision:** decided without asking Peter.
- **Peter:** "we have 9 minutes until a 5-hour window limit, so you can temporarily run all PRs in parallel"
- **Score:** hit. He did not object to the builds and let all of them run at once; they became #626, #627, #629, #630 and #631.
- **Source:** Claude Code session 2026-11-10 (Fable 5.2)
- **Applies to:** #588, #590, #591, #592, #594, #626, #627, #629, #630, #631

### 2026-11-11 · Re-raising choices Peter had ticked on the train's summary node

- **Kind:** escalation
- **Situation:** after train #635 merged, the post-merge pass kept four PR questions marked pending: which limit decides #627's carry when a limit is lowered during a month, #627's carry starting with the deploy's month, #630's restored profile next to a version the user saved by hand, and #624's optional "Copy text" menu item. The builder named them in the terminal as unanswered and, when Peter asked what they were, explained them again as open questions. The #627 and #630 choices were in the train's summary node in Loore under "Choices left as built, for you to object to"; Peter had ticked them there and then merged the train. (#624's item was not in the node; it asked for nothing to change.)
- **Decision:** asked instead of deciding.
- **Peter:** "the last three questions were mentioned in the brief for the merge train on local loore node 201849. I check-marked them on that node and then I merged it, so that means these questions were already answered."
- **Score:** miss. A choice in a merge train's summary node that Peter ticked is answered when he merges the train; the post-merge pass reads the node's ticks before it calls anything pending. He answered "keep as built" for all four again.
- **Source:** Claude Code session 2026-11-11 (Opus 5.5)
- **Applies to:** #624, #627, #630, #635

### 2026-11-11 · #623's question left out of the merge train's summary node

- **Kind:** escalation
- **Situation:** #623's PR listed one "Needs Peter" item: a ChatGPT, Claude or document re-import dates its profile update from the oldest entry in the whole archive, skipped duplicates included, so a re-upload with one new conversation can rebuild the profile from scratch; and a Twitter re-import that only changes existing entries (AI usage from None to Chat) starts no profile update. The builder recommended a follow-up issue (#625) and left both as they were. The train's summary node listed the other PRs' choices for Peter to object to, but not this one, so he merged without seeing it.
- **Decision:** decided without asking Peter.
- **Peter:** "the #623 questions were not raised on the brief - which they should have - and thus need a followup now."
- **Score:** miss. Every open "Needs Peter" item of every PR in a train goes into the train's summary node.
- **Source:** Claude Code session 2026-11-11 (Opus 5.5)
- **Applies to:** #623, #625, #635

### 2026-11-11 · A re-import rebuilds the profile only from what it changed

- **Kind:** cost
- **Situation:** the #623 question above. A user uploads the same ChatGPT export again with one new conversation; or a Twitter re-import changes existing entries from None to Chat and adds nothing.
- **Prediction:** Peter takes the recommended follow-up #625 (date the profile update from the entries the import added or changed, and start none when there are none), to be built later, 75 %.
- **Decision:** the builder recommended #625 and left the behaviour as it was until then.
- **Peter:** "only what's changed by the import should count towards the decision whether / how much of the profile should be rebuilt"; for the re-upload, "only the new conversation should count towards profile rebuild. If it's placed chronologically somewhere in the middle of the users total Loore archive (not just the import, but everything considered) - only the second part since the new conversation should be regenerated"; for the Twitter case, "changing from None to Chat means this data now should count towards the profile re-generation decision, and should trigger profile update".
- **Score:** hit. He took #625's direction and made it exact: the rebuild starts at the changed entry's place in the user's whole Loore history, and a change to Chat counts as a change.
- **Source:** Claude Code session 2026-11-11 (Opus 5.5)
- **Applies to:** #623, #625

### 2026-11-11 · Circles: the Terms sentence

- **Kind:** user-facing text
- **Situation:** #631 (Circles) was built dark, with its switch off. Its brief to Peter asked four questions before the switch goes on. The first: the sentence the Terms get for Circles, (A) "Circles: shared with the people you choose." (recommended) or (B) "Circles: only the people you name can read it."; until he answers, the switch stays off and the Terms unchanged.
- **Prediction:** A or a small edit of it (55 %); his own sentence (30 %); B (15 %).
- **Peter:** "Circles: shared with the people you choose."
- **Score:** hit
- **Source:** Loore voice review, node 201850 answering brief 201848, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: one note when a person is added with older entries

- **Kind:** UX
- **Situation:** as in the entry before. Peter had asked for a note for every shared entry (2026-11-10), and the builder read that as every newly shared entry: a person added to a circle that already holds 12 shared entries gets one note, not 12.
- **Prediction:** one note (75 %); a note per entry (15 %); other (10 %).
- **Peter:** "yes, that's correct" · "however I think the default when adding a new user to a circle with pre-existing nodes is that the new user sees only new nodes published after the user's addition. There should be an option, though, when adding a new user to a circle with pre-existing nodes, to allow previously published content to be also visible by the new user"
- **Score:** hit. He also set the add-person dialog's default, which the first build had left open: only the entries shared from then on, with an option for the earlier ones.
- **Source:** Loore voice review, node 201850 answering brief 201848, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: what "Delete all my content" removes

- **Kind:** data safety
- **Situation:** as in the entry before. As built, "Delete all my content" removes, after the 30 days, the circles the user made, their places in other people's circles and their list of people they hid. Recommended: keep their places in other people's circles and their hidden list, and delete only the circles they made, since being in Anna's circle is Anna's choice, not Ben's content.
- **Prediction:** the recommendation (65 %); as built (25 %); other (10 %).
- **Peter:** "agree it's Anna's circle so Ben should stay in it" · "however the list of people hidden for Ben belongs to ben and should be deleted" · "deleting only the circles he made: yes"
- **Score:** partial: his places in other people's circles stay and only his own circles go, as recommended; his hidden list is deleted, against the recommendation.
- **Why it missed:** the hidden list was grouped with the memberships as something other people decide. It is a list the user made, so for Peter it is the user's data and goes with the rest.
- **Source:** Loore voice review, node 201850 answering brief 201848, 2026-11-11 (Fable 5.2)
- **Applies to:** #631
- **Rule:** candidate: deleting a user's content deletes what they made, lists about other people included; what other people made about them stays

### 2026-11-11 · Circles: "Delete all my content" removed the user's places in other people's circles

- **Kind:** data safety
- **Situation:** the first Circles build's choice behind the question in the entry before.
- **Decision:** after the 30 days, deleted the circles the user made, their places in other people's circles and their hidden list.
- **Peter:** "agree it's Anna's circle so Ben should stay in it" · "however the list of people hidden for Ben belongs to ben and should be deleted" · "deleting only the circles he made: yes"
- **Score:** partial: the user's own circles and hidden list go, as built; the places in other people's circles stay.
- **Why it missed:** a place in someone else's circle was counted as the user's data. It is the circle owner's choice.
- **Source:** Loore voice review, node 201850, 2026-11-11; the decision is from the first Circles build of 2026-11-10 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: names written as "@ben, @chidi and @dana"

- **Kind:** user-facing text
- **Situation:** as in the entry before. Readers are named by their Loore usernames, since accounts have no display name: "@ben, @chidi and @dana" (recommended), plain "ben, chidi and dana" (as built, the default), or a display-name field later.
- **Prediction:** the @ form (50 %); plain names (30 %); display names (20 %).
- **Peter:** "yes, this version pls"
- **Score:** hit
- **Source:** Loore voice review, node 201850 answering brief 201848, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: a reader's AI reply belongs to the reader's export and profile

- **Kind:** privacy
- **Situation:** in the first Circles build a reader could press "Ask my AI" under a shared entry. The coordinating builder decided, from the choices #631 listed, that the answer stays out of the reader's data download and never shapes the reader's profile.
- **Decision:** the answer stays out of the reader's export and profile.
- **Peter:** "it should belong to the reader's export and I'm not sure about whether it should go to their profile. Similar question is open for public nodes if I remember correctly. Or have we resolved it? I'm leaning yes, it should also shape their profile" · later: "let's leave Anna's circle nodes out of Ben's profile, but both Ben's own writing and LLM where Ben's the human owner should go to Ben's profile"
- **Score:** miss. The rebuilt #631 puts a member's typed and AI replies in other people's threads into the member's download and profile builds, and leaves the author's entries out.
- **Why it missed:** the builder kept everything written in someone else's thread out of the reader's own data, to keep shared threads apart. For Peter an AI reply that a person asked for is that person's writing, wherever it sits.
- **Source:** Loore voice review, nodes 201850 and 201852, 2026-11-11; the decision is the coordinating builder's (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: the author's automatic AI reply joins the circle

- **Kind:** privacy
- **Situation:** as in the entry before. When an author writes a shared entry with automatic AI replies on, the reply was kept private, since it was written with the author's profile in context.
- **Decision:** the automatic reply to a shared entry stays private.
- **Peter:** "answered by the above: it should inherit the circle setting by default, but the author can change it to private (in craft mode, before or after generating the response)"
- **Score:** miss. On 2026-11-12 Peter then turned automatic replies off in circles and public threads altogether (the entry "Widening #642's rule to the requester's own threads").
- **Why it missed:** the builder weighed what the reply was written with. Peter treats an AI reply like the entry it answers: shared where the entry is, unless its owner keeps it private.
- **Source:** Loore voice review, node 201850, 2026-11-11; the decision is the coordinating builder's (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: "Ask my AI" replaced by ordinary AI replies

- **Kind:** product scope
- **Situation:** the Circles design of 2026-11-10 gave a reader a separate "Ask my AI" button under a shared entry: an answer on the reader's model, readable in the thread and kept out of the reader's own data. Peter had approved the design from its mockup ("I actually like the AI reply design", the entry "Circles: a reader's AI"). After the first build he read how it worked.
- **Decision:** a separate "Ask my AI" mechanism for readers, with its own button and rules.
- **Peter:** "I forgot to give you feedback during the design phase, sorry" · "I'm not too happy about the way it's implemented" · "I'd like it to work exactly the same as private nodes and LLM replies under them, only accessible to the people in the selected circle" · "each user from the circle will be able to generate a LLM reply under a node shared via that circle, and this LLM reply should be tagged something like "Claude Fable 5.2 via @hrosspet"" · "if there is agentic prompt in the history of that node, the agentic prompt should be filled in by artifacts of the user that is requesting that particular LLM response" · "thus, every LLM reply in a circle should inherit that circle by default, but ofc could be changed by the user to private (not public, nor other circle)"
- **Score:** miss. #631 was rebuilt: any member presses LLM Response, the reply is labelled with the model and the person who asked, and it is shared with the circle unless that person keeps it private.
- **Why it missed:** the design made a reader's AI a special case, to keep the author's thread and the reader's data apart. Peter wanted the AI replies Loore already has, with the person who asked named on each. By his own words, his approval of the mockup did not cover this part.
- **Source:** Loore voice review, node 201850, 2026-11-11; the design is the builder's of 2026-11-10 (Fable 5.2)
- **Applies to:** #588, #631

### 2026-11-11 · Circles: the iPhone screens were not opened in the simulator

- **Kind:** testing
- **Situation:** the first Circles build compiled and unit-tested its iPhone part, and its PR said under "Not verified" that the iPhone screens had never been opened.
- **Decision:** offered the build for review without a simulator run.
- **Peter:** "why not? Running tests on local simulator is a standard procedure for Loore development"
- **Score:** miss. The rebuild ran the Circles screens in the simulator, with UI tests and screenshots.
- **Why it missed:** the same miss as #520 on 2026-10-16. The candidate rule from that entry was not in the brief to the builder, and the coordinating builder did not ask for the run.
- **Source:** Loore voice review, node 201850, 2026-11-11 (Fable 5.2)
- **Applies to:** #631
- **Rule:** candidate: an iPhone app change is run on the simulator before it is offered for merging (2026-10-16)

### 2026-11-11 · Circles: the dialog names every artifact the AI reads

- **Kind:** privacy
- **Situation:** in the rebuilt Circles, Ben's AI reply under Anna's shared entry is written with Ben's own profile and data, and the circle reads it. Proposed as the default: build it so, and have the dialog that names who will see the reply also say that it is written with his profile.
- **Prediction:** accepts (65 %); no extra notice (25 %); other (10 %).
- **Peter:** "it shouldn't inform about just the profile, but any artifact that is referenced in the prompt - the user should be informed the LLM will have access to the user's own artifacts when generating the answer and could thus share private info"
- **Score:** hit, widened: the dialog names every artifact of the requester's that the prompt reads.
- **Source:** Loore voice review, node 201852 answering node 201851, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: a prompt is shared or not read at all

- **Kind:** privacy
- **Situation:** as in the entry before. Anna's thread may start from her own prompt. Proposed as the default: the prompt's text is sent to Ben's model when he asks for a reply, and never shown to Ben.
- **Prediction:** accepts (70 %); other, such as built-in prompts only or telling Anna (30 %).
- **Peter:** "that's not how it should work - either Anna shares the sys prompt in the circle, and then Ben can see it, or she doesn't and then Ben can't see it, neither models he uses can"
- **Score:** miss
- **Why it missed:** the builder separated what a model reads from what its user may read, so that a reader's AI could follow the author's prompt without showing it. For Peter a model that acts for a person reads only what that person may read.
- **Source:** Loore voice review, node 201852 answering node 201851, 2026-11-11 (Fable 5.2)
- **Applies to:** #631
- **Rule:** candidate: what a model reads for a user, that user may read; no hidden context

### 2026-11-11 · Circles: what shapes a reader's profile

- **Kind:** privacy
- **Situation:** as in the entry before. Which parts of a shared thread shape Ben's profile. Recommended and the default: only Ben's typed replies; his AI replies and Anna's text wait for the design of public discussion after the Beta. On main, a public thread a user takes part in goes into the profile whole, which was never decided.
- **Prediction:** all of it shapes his profile (45 %); his typed replies only, as recommended (40 %); his replies and AI replies, not Anna's text (15 %).
- **Peter:** "let's leave Anna's circle nodes out of Ben's profile, but both Ben's own writing and LLM where Ben's the human owner should go to Ben's profile"
- **Score:** miss: the third option (15 %).
- **Why it missed:** the recommendation left AI replies out until a later design. Peter applied the rule he had just given for the export: an AI reply a person asked for is that person's, and another person's text is not.
- **Source:** Loore voice review, node 201852 answering node 201851, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: the share step offers the discussion, not the prompt

- **Kind:** product scope
- **Situation:** after Peter's answer in the entry "Circles: a prompt is shared or not read at all", the coordinating builder told the Circles builder that sharing an entry does not share its prompt, and that the share step offers "Also share the prompt this thread starts from", off by default.
- **Decision:** a share option for the thread's prompt alone.
- **Peter:** "it shouldn't be limited to just prompt. The question should be something like "Share also the discussion leading up to this node?". If the author clicks yes, that should share the whole discussion history up to and including the node the author decided to share" · "sharing just the sys prompt and the selected node, if there was some discussion in between, shouldn't be an option for now"
- **Score:** miss
- **Why it missed:** the option followed the question that had come up (the prompt) rather than what a reader needs in order to follow the entry: the discussion it answers.
- **Source:** Claude Code session 2026-11-11, on node 201853 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: a shared prompt shows the reader's own artifacts

- **Kind:** UX
- **Situation:** as in the entry before. The coordinating builder decided that a reader sees a shared prompt as text with its placeholders, never filled with the author's artifacts.
- **Decision:** the reader sees the placeholders unfilled.
- **Peter:** "it should embed Ben's artifacts where possible (Anna may have artifacts that Ben doesn't, in which case just the placeholder should be displayed)"
- **Score:** miss
- **Why it missed:** hiding the author's artifacts was right, but the reader's own artifacts are what his AI reads, so Peter wants him to see them.
- **Source:** Claude Code session 2026-11-11, on node 201853 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: whole-writing placeholders in another person's prompt

- **Kind:** privacy
- **Situation:** a shared prompt may hold placeholders that fill in a reader's whole archive (`{user_export}`) or recent writing word for word (`{user_recent_raw}`). The Circles builder recommended not filling them. The coordinating builder made them fillable by default, named in the dialog and checked on the server, under Peter's "any artifact that is referenced in the prompt".
- **Prediction:** fillable (65 %); not filled (30 %); other (5 %).
- **Peter:** "we have some limits for the placeholder which includes user's raw data, don't we? What's the limit? 100k units? That should be fine given the explicit question & acknowledgement"
- **Score:** hit. In a prompt the requester did not write, `{user_export}` reads at most 100,000 tokens of the requester's archive, on every plan.
- **Source:** Loore voice review, node 201855 answering node 201854, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · Circles: the Terms sentence changes without a new Terms version

- **Kind:** user-facing text
- **Situation:** #631 adds one sentence about Circles to the Terms. The default: no new Terms version, so nobody is asked to accept the Terms again.
- **Prediction:** no new version (75 %); a new version to accept (20 %); other (5 %).
- **Peter:** "ok"
- **Score:** hit
- **Source:** Loore voice review, node 201855 answering node 201854, 2026-11-11 (Fable 5.2)
- **Applies to:** #631

### 2026-11-11 · A single entry set to None in Loore asks nothing

- **Kind:** privacy
- **Situation:** #637 asks the user about a profile rebuild when a re-import sets entries already in Loore to None (Peter, 2026-11-11). The same can happen without an import: a user sets one older entry to None inside Loore while the profile in use may hold what it says. Recommended: the same question, asked only when the profile could contain the entry. As built, nothing is asked and the entry stays in the profile until a full rebuild.
- **Prediction:** the recommendation (60 %); no question (25 %); other, such as a rebuild button in Settings (15 %).
- **Decision:** recommended asking.
- **Peter:** "what question?" · "ask nothing"
- **Score:** miss
- **Why it missed:** the import flow's question was carried over to a one-click setting inside Loore. In the import flow a dialog is open anyway; for a single entry Peter wants no extra question.
- **Source:** Claude Code session 2026-11-11 (Opus 5.5)
- **Applies to:** #625, #637

### 2026-11-11 · Export data tested on Peter's own account on prod

- **Kind:** release/ops
- **Situation:** #629 streams the data download. To check it on prod, the builder recommended that Peter export his own account (about $0.15 in key-service calls, about 10 minutes) instead of a staging test, which would need a large private import to show anything.
- **Prediction:** he exports his own account on prod (60 %); he wants the staging test first (35 %); other (5 %).
- **Peter:** before the recommendation: "could you run the test on staging? Or do we need a biiig account to test it properly?" · after it: "clicking export data does nothing for ~30s and only then pops up the save file dialog. After confirming, it works as expected - there is a file downloaded immediately and it grows in time."
- **Score:** hit. The 30 seconds before the save dialog became #640.
- **Source:** Claude Code session 2026-11-11 (Opus 5.5)
- **Applies to:** #629, #640

### 2026-11-11 · Subagents of a Fable 5.2 session run on Opus 5.5

- **Kind:** process
- **Situation:** the coordinating session ran on Fable 5.2, and its subagents, the Circles builder and its reviewer among them, took the session's model. The 5-hour usage limit stopped them.
- **Peter:** "also, pls make part of the voice review skill that when fable 5.2 is selected for the session, they should start fable 5.2 subagents only when explicitly asked for. Otherwise call Opus 5.5, or smaller models. This rule should be revisited by me if new models are released, so pls raise it when that time comes" · "but do restart them after the refresh, as Opus 5.5 agents, though, pls!"
- **Score:** not scored: a new rule; the subagents had taken the session's model by default, not by a choice of the builder's.
- **Source:** Claude Code session 2026-11-11 (Fable 5.2)
- **Applies to:** the voice-review skill
- **Rule:** in a Fable 5.2 session, subagents run on Opus 5.5 or smaller unless Peter asks for Fable (added to the voice-review skill)

### 2026-11-12 · Widening #642's rule to the requester's own threads

- **Kind:** privacy
- **Situation:** #642 makes an AI reply that other people can read, in a thread whose root or prompt the requester did not write, run without the requester's tools. The builder decided it under #483 and told Peter in node 201858, for him to object. Its review raised the same question for other threads that hold someone else's text. Recommended, as a follow-up PR by default: no tools for a reply others can read whenever its thread holds text the requester did not write, the requester's own threads included.
- **Prediction:** accepts (60 %); keeps the tools in own threads (30 %); other (10 %).
- **Peter:** "you changed my mind, the privacy/security issue with circles and public threads is bigger than I thought" · "your recommendation imo is not enough" · "let's go with a different rule: all AI replies in a public thread are private by default, autogenerate is off in public threads and circles and can't be turned on, and only the user can change an AI reply to that circle/public (after the reply being generated and the user supposedly having read it and decided it to share it)"
- **Score:** miss. Built as #644, merged in train #652.
- **Why it missed:** the builder narrowed the fix to the tools of a reply that others read. Peter moved the decision earlier, to whether an AI reply is shared at all: each reply stays private until its user has read it and shares it.
- **Source:** Loore voice review, node 201860 answering brief 201859, 2026-11-12; the prediction was written on 2026-11-11 (Fable 5.2)
- **Applies to:** #642, #644
- **Rule:** candidate: an AI reply is private until its user shares it; no automatic reply where other people read

### 2026-11-12 · Write tools when the thread holds other people's text

- **Kind:** privacy
- **Situation:** as in the entry before. The second question: whether tools that write the requester's data (memory, the to-do list, proposals) stay on in a reply, private ones included, when the thread holds text the requester did not write. Recommended, built together with the first question by default: writing tools off there, reading tools kept in private replies.
- **Prediction:** accepts (50 %); keeps the writing tools (30 %); other, such as writes becoming something to confirm (20 %).
- **Peter:** "yeah, that's an even worse example. Thx for raising it to me" · "todo proposals are fine to keep, because the user needs to confirm them to apply them to their todo" · "but direct writing to artifacts should be in the case when other user's text is in the context, intercepted and via a dialog raised to the user. It should should what tool call is proposed, and show the proposed diff if it's about changing an artifact. The user would have to approve every single tool call in such a thread. If more the one such possibly destructive tool call is made in a single node, all of them should be raised inside one dialog"
- **Score:** miss: the third option (20 %) was his direction. Built as #645, merged in train #652.
- **Why it missed:** turning the tools off was chosen as the safe answer. Peter keeps the feature and has the user confirm each write, as proposals already work.
- **Source:** Loore voice review, node 201860 answering brief 201859, 2026-11-12; the prediction was written on 2026-11-11 (Fable 5.2)
- **Applies to:** #642, #645
- **Rule:** candidate: on a privacy risk, prefer the user confirming each action to turning the feature off

### 2026-11-12 · The two widening questions: ask or decide

- **Kind:** escalation
- **Situation:** as in the two entries before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "you changed my mind, the privacy/security issue with circles and public threads is bigger than I thought" · "Thx for raising it to me"
- **Score:** hit
- **Source:** Loore voice review, node 201860, 2026-11-12 (Fable 5.2)
- **Applies to:** #642, #644, #645

### 2026-11-12 · Saved references and Glean tweets in the history need the approval too

- **Kind:** privacy
- **Situation:** with Peter's rules from node 201860 being built (#644, #645), the next brief asked whether the approval dialog also applies when the thread history holds text that no Loore user wrote: clipped pages and Community Archive tweets. Recommended: yes, in a later PR. Default: only other users' text for now.
- **Prediction:** included, in a later PR (55 %); only other users' text (35 %); other (10 %).
- **Peter:** "by clipped pages you mean the saved external references? Yes, I'd like to apply the new rule to these, too. For gleans, that should apply too - I mean if a user continues discussion in private, but some external tweets are in the history."
- **Score:** hit, and sooner: in #645 itself, not a later PR.
- **Source:** Loore voice review, node 201862 answering node 201861, 2026-11-12 (Fable 5.2)
- **Applies to:** #645

### 2026-11-12 · No notice when a shared AI reply read private entries

- **Kind:** user-facing text
- **Situation:** as in the entry before. The second question: when the user shares a private AI reply that read their private entries with a tool, the share step says so (built by default). The brief described such a reply as one that "holds a passage from one of his private entries".
- **Prediction:** accepts (75 %); no notice (15 %); other (10 %).
- **Peter:** "what exactly do you mean by a passage? How would that be detected? Like a direct quote, or anything else? If it's about private quotes in public nodes, that shouldn't be allowed. If a user wants to publish a private node with a quote of another private node, a dialog stating that this is not possible should be displayed. Informing the user that they first need to make the quoted node public, too." · "if the node isn't using the {quote:<node_id} , but the AI just quoted a private text in a free form text, I would rely here on the user being fine with that. I don't see an effective way of detecting that."
- **Score:** miss. No notice was built. His rule on quotes became #644's publish check.
- **Why it missed:** partly the brief: it spoke of "a passage" when it meant that the reply ran a reading tool, so Peter read it as detecting quoted text. On what an AI reply repeats in free text, he relies on the user.
- **Source:** Loore voice review, node 201862 answering node 201861, 2026-11-12 (Fable 5.2)
- **Applies to:** #644

### 2026-11-12 · The approval dialog only for text in the thread history

- **Kind:** privacy
- **Situation:** a check of the routes found that outside text reaches a reply in more ways than the thread history: the recent-writing block and the archive placeholders of every agentic prompt, and tools that read saved references or other people's public entries. Recommended, and the default: the approval dialog whenever outside text came in by any route in the same reply.
- **Prediction:** any route (60 %); the thread history, perhaps with tool results (30 %); other (10 %).
- **Peter:** "this is a text generated by AI. I can imagine a delicate prompt injection attack via a saved reference where the reference contains a prompt injection and that injection self-replicates into the recent-writing block, but currently I see it as too unlikely. The UX degradation would be too big compared to the risk." · "let's keep the confirmation dialog only for nodes directly in history, including quotes of public / circles nodes in private entries"
- **Score:** miss
- **Why it missed:** the builder extended the rule to every route outside text can take. Peter weighs a dialog in ordinary private sessions against an unlikely route, and keeps the dialog to the history. He also took the recent-writing block to be written by AI; it holds saved-reference text as written, which the next brief corrected (the entry after this one).
- **Source:** Loore voice review, node 201864 answering node 201863, 2026-11-12 (Fable 5.2)
- **Applies to:** #645

### 2026-11-12 · Saved references in the recent-writing block shown by title

- **Kind:** privacy
- **Situation:** Peter's answer above took the recent-writing block to be text written by AI. It holds the user's recent entries as written, and a saved reference quoted in them comes with its full text. The next brief corrected the fact and recommended a small later PR: show a saved reference there by its title and source only. Default: nothing changes.
- **Prediction:** leaves it as it is (55 %); title only, as recommended (35 %); other (10 %).
- **Peter:** "agreed with the proposed small followup PR fix"
- **Score:** miss: he took the recommendation, the second option. Built as #643, merged in train #652.
- **Why it missed:** the builder expected his "too unlikely" judgement to hold. Once the fact was right and the fix cost the user nothing, he took it.
- **Source:** Loore voice review, node 201866 answering node 201865, 2026-11-12 (Fable 5.2)
- **Applies to:** #643

### 2026-11-12 · #643: the title line only where read_full was offered

- **Kind:** product scope
- **Situation:** #643 shows a saved reference in the recent-writing block as one line with its title and source. The builder gave the line only to calls whose reply has `read_full`; under the search switch-off, a voice or Text-mode reply still got the reference's text.
- **Decision:** the title line only in calls that offer `read_full`.
- **Peter:** cited in the coordinator's check, from node 201866: "agreed with the proposed small followup PR fix" (the fix: in the recent-writing block, a saved reference shows by its title and source only)
- **Score:** miss: corrected by the coordinator before the review; every call with tools gets the line, and without `read_full` it leaves out the part about opening the reference.
- **Why it missed:** the line was tied to the tool that opens the reference rather than to the block the decision named.
- **Source:** Claude Code session 2026-11-12; the decision is the #643 builder's (Opus 5.5)
- **Applies to:** #643

### 2026-11-12 · #643: reference names ignored the External references switch

- **Kind:** privacy
- **Situation:** #643 lets the model open a reference by the name the line gives ("reference N"). The builder let the name open any of the user's own references, whatever the "External references" switch said.
- **Decision:** the name opens any of the user's references.
- **Peter:** ticked on the train's summary node 201887, then merged the train: "With the External references switch off, the model can open only the saved references that the recent-writing block names."
- **Score:** miss: corrected by the coordinator after the review, so that the user's setting decides.
- **Why it missed:** the name was treated as the decision's own way back to a reference, so the user's switch was not checked.
- **Source:** Claude Code session 2026-11-12; the decision is the #643 builder's (Opus 5.5)
- **Applies to:** #643, #652

### 2026-11-12 · The planning node is written by the coordinating builder

- **Kind:** process
- **Situation:** Peter asked for a short outline of the Beta payment system as a new Loore thread. The coordinating builder gave an Opus subagent the research and the draft of the outline.
- **Decision:** a subagent researches and drafts the outline node.
- **Peter:** "pls, write the Loore node yourself - feel free to use Opus subagents for research / gathering information, but weigh the found information yourself and do the synthesis / design yourself (pls, add this to the skill)"
- **Score:** miss
- **Why it missed:** the outline was handled as research to delegate. For Peter a plan or a design is the coordinating builder's own synthesis; subagents gather facts.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #438, the voice-review skill
- **Rule:** subagents gather facts for plans and designs; the coordinating builder weighs them and writes the node (added to the voice-review skill)

### 2026-11-12 · Payments: two price levels, the higher one an anchor

- **Kind:** product scope
- **Situation:** the outline of the payment system (no payment code exists; account plans and spend caps do) asked three questions with defaults. The first: one plan at 15 euros a month, with a two-week trial that takes a card.
- **Prediction:** accepts both (45 %); another price or trial shape (45 %); other (10 %).
- **Peter:** "ideally I'd like two price levels - one that most people will choose, it will be around $30, and an exclusive level at $99. These prices may still change, but probably will not be lower if they change." · "the simplest idea for the higher price level is something, that is very common in TPOT - pay up to support those that can't afford the main price level. And then offer discounted pricing on request." · "The exclusive pricing level should serve mostly as an anchor."
- **Score:** hit, on a tie with acceptance: another price. The 15-euro plan was rejected. He did not comment on the trial, and the default, 14 days with a card, went into #649.
- **Source:** Loore voice review, node 201868 answering the outline 201867, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: alpha testers are offered the discounted price

- **Kind:** product scope
- **Situation:** as in the entry before. The second question: alpha testers stay free (the default).
- **Prediction:** they stay free (80 %); they pay too (10 %); other (10 %).
- **Peter:** "This discounted pricing will be also offer to my alpha testers and my close ones. That might be the default."
- **Score:** miss
- **Why it missed:** the brief took the alpha testers' free plan in the code as their plan after the opening. Peter sees the alpha as a period that ends, after which testers are offered the lower price.
- **Source:** Loore voice review, node 201868 answering the outline 201867, 2026-11-12 (Fable 5.2)
- **Applies to:** #438

### 2026-11-12 · Payments: a lapsed account keeps writing, reading and export

- **Kind:** product scope
- **Situation:** as in the entry before. The third question: after a subscription ends, the account keeps writing, reading and export, and loses AI replies, Voice mode and profile updates (the default).
- **Prediction:** accepts (55 %); keeps some AI (35 %); other (10 %).
- **Peter:** "agree with your default"
- **Score:** hit
- **Source:** Loore voice review, node 201868 answering the outline 201867, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: alpha testers free for one more month

- **Kind:** product scope
- **Situation:** after the answer above, the next brief proposed for alpha testers: free for one more month after the opening, then the discounted price (recommended, the default).
- **Prediction:** accepts (50 %); the discounted price from the first day (25 %); free for longer (25 %).
- **Peter:** "I like this a default. Maybe I'll change the particulars, like number of months free, but let's go with your proposal"
- **Score:** hit
- **Source:** Loore voice review, node 201870 answering node 201869, 2026-11-12 (Fable 5.2)
- **Applies to:** #438

### 2026-11-12 · Payments: the 12-dollar price was an unflagged guess

- **Kind:** process
- **Situation:** the same brief proposed the discounted level as one fixed price of 12 USD a month, given by a code, with no proof asked. The 12 was the builder's guess, and the brief did not say so.
- **Decision:** proposed 12 USD without saying where the number came from.
- **Peter:** "what is the discounted price of 12 dollars based on? Vibe guess for a service like Loore? Or actual costs? If the latter, we should refresh the costs analysis on prod."
- **Score:** miss. The number itself was kept after the cost check (the entry after this one); the miss is that it was not flagged.
- **Why it missed:** a number made up for a brief was presented like a worked-out one. Every number the builder introduces is to be named as such.
- **Source:** Loore voice review, node 201870 answering node 201869, 2026-11-12 (Fable 5.2)
- **Applies to:** #438
- **Rule:** every added heuristic is named (2026-10-06)

### 2026-11-12 · Payments: the discounted price stays 12 dollars

- **Kind:** cost
- **Situation:** after Peter's question above, the builder gave him a script that counts the last 30 days of model cost per account on prod, by days of use and by request type, with no content and no names. An account used on 12 or more days cost about 28 USD at the median. The next brief proposed keeping 12 USD as an openly subsidised price, below what a regular user costs, with one 99-USD supporter covering about four. For the first proposal (node 201869) the prediction had been a fixed 12 USD with a code at 50 %.
- **Prediction:** 12 USD, subsidised (50 %); higher, 15 to 20 USD (35 %); other (15 %).
- **Peter:** "Yeah, let's go with $12 for discounted price."
- **Score:** hit
- **Source:** Loore voice review, node 201874 answering node 201873, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #647, #649

### 2026-11-12 · Payments: the usage ceiling

- **Kind:** cost
- **Situation:** each subscription level gets a monthly ceiling of model cost. Proposed: 60 USD for Standard and the discounted level, 120 USD for Supporter (the builder's numbers, the default).
- **Prediction:** accepts (45 %); other numbers or a lower ceiling for the discounted level (45 %); other (10 %).
- **Peter:** "What I have now is $50 cap for every user" · "and it usually works"
- **Score:** hit, on a tie with acceptance: other numbers. The next brief proposed 50 USD for Standard and the discounted level (the present cap) and 100 USD for Supporter (the builder's number; prediction: accepts, 70 %). He did not answer that part, and #649 uses those values; the 100 is a row in "Decided by the builder".
- **Source:** Loore voice review, node 201876 answering node 201875, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Long threads: an issue, required for the Beta

- **Kind:** product scope
- **Situation:** Peter asked whether the depth of a thread is limited. It is not: every AI reply sends the whole thread, up to the model's window. Proposed, as an issue filed by default: a notice for long threads instead of cutting their history, from 150k tokens (the builder's number).
- **Prediction:** an issue (70 %); a hard limit (15 %); nothing (15 %).
- **Peter:** "pls file this as an issue, but a requirement for beta. We need to base the decision on actual depth & token data from prod"
- **Score:** hit. Filed as #648 for the Beta; the threshold waits for the data.
- **Source:** Loore voice review, node 201878 answering node 201877, 2026-11-12 (Fable 5.2)
- **Applies to:** #648

### 2026-11-12 · The payments review runs on Fable 5.2

- **Kind:** process
- **Situation:** #649 (payments) was being built by an Opus 5.5 subagent. Under Peter's rule of 2026-11-11, its review would also have run on Opus.
- **Peter:** "one thing - for the payment system pls run review using Fable 5.2 subagent, not Opus"
- **Score:** not scored: an instruction given before the review started, under his rule that a Fable session starts Fable subagents when he asks for them.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #649

### 2026-11-12 · Payments: the build plan

- **Kind:** product scope
- **Situation:** after the answers on prices, the builder checked the payment provider's documentation and posted a build plan for #438 without a question, asking Peter to say so if he wanted it different.
- **Decision:** Stripe-hosted Checkout with Managed Payments, flat monthly prices, the 14-day trial with a card, Stripe's customer portal for changes and cancelling, the discounted price through Loore's own code and a price shown nowhere, all built dark behind one switch.
- **Peter:** "I just read the Payments: the build plan and I like it. Does it make sense to wait for the current PR train to finish, and then start building on top of it, or we run it in parallel?"
- **Score:** hit. Built in parallel with the train, as #649.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Long threads: a notice at 90 % and a hard limit

- **Kind:** product scope
- **Situation:** data from prod for #648, the last 30 days of conversation calls: the median prompt was 47k tokens, the 99th percentile 234k and the largest 751k; calls over 150k tokens came from two accounts and made 28 % of the conversation cost. Recommended, and the default: a notice and no hard limit, from 150k tokens of prompt, measured by size, its text naming the cost of a reply after a pause.
- **Prediction:** a notice at about 150k (60 %); another threshold (25 %); a hard limit or other (15 %).
- **Peter:** "Users shouldn't be shown price in this case." · "I'd make it two tiered: a notice at 90% of the hard limit, and a hard limit - I'll leave it up to you to decide the hard limit."
- **Score:** miss. Built as #650: a hard limit of 250,000 prompt tokens and a notice at 225,000, with no price shown (a row in "Decided by the builder").
- **Why it missed:** the builder argued against a hard limit, because it stops a conversation, and wanted the notice to show the cost. Peter wants a hard stop on prompt size and no prices shown to users.
- **Source:** Loore voice review, node 201885 answering node 201883, 2026-11-12 (Fable 5.2)
- **Applies to:** #648, #650
- **Rule:** candidate: no prices in notices to users about their usage

### 2026-11-12 · #650: every refusal in Voice mode is spoken

- **Kind:** UX
- **Situation:** #650 speaks the thread-length refusal aloud in Voice mode, while the refusals for the monthly usage limit and for AI usage None stay a toast with no sound. The builder recommended speaking those too, in a follow-up; if Peter said nothing, they would stay toast-only.
- **Peter:** "agreed"
- **Score:** not scored: no prediction was written; the question came in a status message. Filed as #651.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #650, #651

### 2026-11-12 · Train #652: the "Only you see this reply" label

- **Kind:** user-facing text
- **Situation:** under #644 every AI reply in a public thread is private when made. The iPhone simulator check showed that nothing told the user that others cannot read such a reply. The coordinating builder had the label "Only you see this reply" added to it, on the web and the iPhone, and listed it in the train's summary node among the choices left as built.
- **Prediction:** he keeps the label (85 %).
- **Decision:** added the label without asking.
- **Peter:** ticked on node 201887, then merged the train: "A private AI reply in a public thread carries the label "Only you see this reply", on the web and the iPhone. I added it, because nothing else showed that others cannot read it."
- **Score:** hit
- **Source:** Claude Code session 2026-11-12; train summary node 201887 (Fable 5.2)
- **Applies to:** #644, #652

### 2026-11-12 · Train #652: sharing an AI reply takes four steps

- **Kind:** UX
- **Situation:** as in the entry before. Sharing a private AI reply takes four steps: the menu, Edit, Privacy, Send. The summary node said that a one-step share action would be a follow-up.
- **Prediction:** he wants the one-step share action as a follow-up (60 %).
- **Peter:** ticked on node 201887, then merged the train: "Sharing an AI reply takes four steps: menu, Edit, Privacy, Send. A one-step share action would be a follow-up."
- **Score:** not scored: the tick accepts the four steps as built; it does not say whether he wants the follow-up, which is what the prediction was about.
- **Source:** Claude Code session 2026-11-12; train summary node 201887 (Fable 5.2)
- **Applies to:** #644, #652

### 2026-11-12 · Train #652: a public entry may still quote a saved reference

- **Kind:** privacy
- **Situation:** #644 refuses to make an entry public while it quotes an entry that is not public. A saved reference (`{quote_ext:ID}`) is not covered: a public entry that quotes one shows the reference's text to its readers, as before. The #644 builder listed it under Needs Peter and recommended leaving it, since quoting a reference in a public entry is the author's own act.
- **Prediction:** it stays as built (80 %).
- **Peter:** ticked on node 201887, then merged the train: "A public entry that quotes a saved reference shows the reference's text to its readers, as today. The new publish check covers quoted entries only."
- **Score:** hit
- **Source:** Claude Code session 2026-11-12; train summary node 201887 (Fable 5.2)
- **Applies to:** #644, #652

### 2026-11-12 · Train #652: applying a proposal by voice waits for the dialog

- **Kind:** privacy
- **Situation:** Peter's rule for #645 kept todo proposals as they are, since the user confirms them. The coordinating builder added in its check of #645 that applying a proposal by saying yes, without the button (`apply_todo_changes`, `apply_feedback`, `apply_share`, `apply_github_issue`), also waits for the approval dialog when the thread holds other people's text; the proposals and their buttons are unchanged.
- **Prediction:** accepts (70 %); applying by voice runs without the dialog (25 %); other (5 %).
- **Decision:** applying by voice waits for the dialog there.
- **Peter:** ticked on node 201887, then merged the train: "Saying "yes, apply those" to a proposal also waits for the dialog when the thread holds text of others. The proposal buttons work as before."
- **Score:** hit
- **Source:** Claude Code session 2026-11-12; train summary node 201887 (Fable 5.2)
- **Applies to:** #645, #652

### 2026-11-12 · Train #652: in Voice mode the approval waits for the thread screen

- **Kind:** UX
- **Situation:** under #645, Ben talks in Voice mode in a thread with Anna's reply above, and asks for a memory change. The spoken reply says the change waits for his approval; the dialog appears when he opens the thread screen, not on the Voice screen, so the conversation is not interrupted. The #645 builder recommended keeping it so (the coordinating builder's prediction before the train: accepts, 80 %). Peter asked about the line in the summary node ("what's meant by this?", node 201888), and it was explained again in node 201889.
- **Prediction:** after the explanation he keeps it as built (70 %); the dialog on the Voice screen or an approval by voice (25 %); other (5 %).
- **Decision:** the dialog on the thread screen, with the change announced in the spoken reply.
- **Peter:** "yes, I'd like that [the dialog on the Voice screen right after the reply]. A spoken announcement should also be added after the model reply, informing the user they need to confirm, or reject the tool called. Also, the lockscreen controls shouldn't allow next recording (replay of the reply should be still possible, but the announcement should still be there after the LLM reply)"
- **Score:** miss. Train #652 merged with the behaviour as built; the change is a follow-up PR on top of #645.
- **Why it missed:** keeping the hands-free conversation free of dialogs was weighed above deciding at once. Peter wants the waiting change decided before the conversation goes on: shown on the Voice screen, announced aloud, with no next recording until it is decided.
- **Source:** Loore voice review, node 201891 answering node 201889, 2026-11-12 (Fable 5.2)
- **Applies to:** #645, #652

### 2026-11-12 · Background work pauses after a month without use

- **Kind:** cost
- **Situation:** #647: background jobs (the bookmark sync and the external digest) keep billing accounts that nobody uses. The builder asked after how many days without use the pause starts.
- **Peter:** "I'd say a month?"
- **Score:** not scored: no prediction was written; the question came in a status message. Recorded on #647 as 30 days, a setting.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #647

### 2026-11-12 · Payments: prices include tax

- **Kind:** cost
- **Situation:** #649 (payments, built dark) was reviewed by a Fable 5.2 subagent, and its open questions went to Peter in one brief. The first: prices include tax. A Czech buyer sees 30 USD and pays 30, of which about 5 is VAT; the alternative charges 36.30 at checkout. Recommended, and the default: tax included. The #649 builder's own prediction, written before its PR body: inclusive 60 %, exclusive 30 %.
- **Prediction:** tax included (75 %); tax added at checkout (15 %); other (10 %).
- **Peter:** "tax should be on top of our pricing."
- **Score:** miss: the second option (15 %). #649 now sets every price tax-exclusive; the sandbox showed 30 USD plus 5.70 VAT for a German address.
- **Why it missed:** the recommendation followed the EU custom of showing consumer prices with tax included, so that a buyer pays the price they see. Peter keeps the listed price as Loore's own price and has tax added at checkout.
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: the EU withdrawal right

- **Kind:** product scope
- **Situation:** as in the entry before. EU buyers may withdraw within 14 days. Stripe says it handles cooling-off periods where required, but no page describes how for sales through Link. Recommended, and the default: Peter asks Stripe in writing, with a message the builder drafts, and nothing is built meanwhile; a first-time buyer is covered by the trial, since the first charge comes on day 15. The #649 builder's prediction: asks Stripe first 55 %, a withdrawal button now 30 %.
- **Prediction:** he asks Stripe first (70 %); a Loore withdrawal button now (15 %); other (15 %).
- **Peter:** "I'd disregard this, we can figure that out once the case actually happens. No big risk here"
- **Score:** miss: "other" (15 %). Nothing is built and nothing is asked of Stripe; the Terms draft (#660) words the withdrawal for Link as the seller, with no button.
- **Why it missed:** an unclear legal duty was treated as something to settle before the Beta. Peter weighs it as a rare case with little at stake, to handle when it happens.
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649, #660

### 2026-11-12 · Payments: a card before the first reply

- **Kind:** product scope
- **Situation:** as in the entry before. With payments on, a new Beta account can write and read its pre-filled profile but gets no AI reply until it starts the trial with a card; people Peter picks by hand get a free account, as planned for the free week. Recommended, and the default. The #649 builder's prediction: accepts 65 %, some use before the card 30 %.
- **Prediction:** accepts (55 %); some free replies before the card (35 %); other (10 %).
- **Peter:** "people shouldn't be let in until they have a subscription. The rule about read only + no AI replies and background jobs should hold only for accounts that had a subscription, but canceled it. So that they can export or change subscription. Prefill is a very different case, they have never paid for it. It's just our service to them, and our strategy to overcome cold start, and for marketing."
- **Score:** miss: stricter than both options. #649 now lets in no account that never had a subscription: it sees the subscribe page. The state with reading, writing and export but no AI is for accounts whose subscription ended.
- **Why it missed:** the recommendation let a new account write and read its pre-filled profile before paying, as if the pre-fill were part of the account. For Peter the pre-fill is Loore's service and marketing, and access starts with a subscription.
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: how much a trial may use

- **Kind:** cost
- **Situation:** as in the entry before. As built, a trial had the level's full usage ceiling, 50 or 100 USD, before any payment, and someone whose card then fails would have used it for nothing. Recommended, and the default: 10 USD of model cost for the whole trial (the builder's number).
- **Prediction:** a low ceiling (60 %, of which 10 USD itself 40 %); the full ceiling (25 %); other (15 %).
- **Peter:** "does stripe has a way to at least verify the credit card is valid? Like charging $0. Or we have no idea about the card the user used? It definitely shouldn't be the higher cap, but the lower cap is possibly also too high... We need to think this through." · "We want users to motivate to import as much data as they want, prohibiting large imports would go against Loore's interest." · "Maybe just the hard cap is enough at start. I think people trying to exploit Loore would show up only later in the game. What do you think?" · after the builder's answer (the entry after next): "let's go with $30 for the free trial period, and if the user pays, extend this to the subscription's cap."
- **Score:** hit: a ceiling below the level's. The amount became 30 USD for the whole trial, not the recommended 10.
- **Source:** Loore voice review, nodes 201894 and 201896 answering briefs 201890 and 201895, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: when a payment fails

- **Kind:** cost
- **Situation:** as in the entry before. A card is declined at renewal and Stripe retries for some days. Recommended, and the default: the paid features continue for 7 days (the builder's number), and only if the subscription has been paid at least once.
- **Prediction:** accepts (70 %); other (30 %).
- **Peter:** "zero days. If payment fails, we should inform the user and shift their subscription to the one described above - that is if they paid at least once. Otherwise stop access completely."
- **Score:** miss. #649 now moves an account that has paid at least once to the lapsed state at once, with a banner; a first payment that fails ends access.
- **Why it missed:** the 7 days copied the grace period common in subscription services. Peter gives no grace period: the user is told, and the paid features stop at once.
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649
- **Rule:** candidate: in payments, no free access and no grace period unless Peter sets one

### 2026-11-12 · Payments: moving up a level

- **Kind:** product scope
- **Situation:** as in the entry before. As built, a Standard subscriber who reaches the ceiling mid-month cannot move to Supporter until the period ends. Recommended: an upgrade through Stripe's page, as a follow-up issue, filed if Peter says nothing.
- **Prediction:** accepts (60 %); not needed (30 %); other (10 %).
- **Peter:** "upgrades would be nice. But depending on the difficulty of implementation pls decide whether to go ahead with it right away, or file it."
- **Score:** hit: he wants the upgrade. When to build it he left to the builder, who built it in #649 (a row in "Decided by the builder").
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: moving up a level: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "depending on the difficulty of implementation pls decide whether to go ahead with it right away, or file it."
- **Score:** partial: whether subscribers can move up was his to say; whether to build it now or file it was the builder's.
- **Source:** Loore voice review, node 201894, 2026-11-12 (Fable 5.2)
- **Applies to:** #649

### 2026-11-12 · Payments: deleting an account mid-month

- **Kind:** cost
- **Situation:** as in the entry before. A subscriber deletes their account mid-month: the renewal stops at once and nothing is refunded; the purge 30 days later cancels whatever still runs. The default. The #649 builder's prediction: accepts 70 %, a pro-rata refund 15 %.
- **Prediction:** accepts (75 %).
- **Peter:** "good"
- **Score:** hit
- **Source:** Loore voice review, node 201894 answering brief 201890, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · The payments brief: ask or decide

- **Kind:** escalation
- **Situation:** the other six questions of brief 201890 (tax, the withdrawal right, the card, the trial's ceiling, a failed payment, deletion), in the entries above.
- **Decision:** asked Peter instead of deciding.
- **Peter:** no words about the asking. Four of the six answers went against the recommendation, and the trial's ceiling took a second round.
- **Score:** hit
- **Source:** Loore voice review, node 201894, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: the trial ceiling, second round

- **Kind:** cost
- **Situation:** Peter asked for the builder's view on the trial's ceiling (the entry "Payments: how much a trial may use"). Node 201895 answered: Stripe checks the card with a zero-amount request when the trial starts, which shows the card exists but not that it will pay on day 15. Recommended, and the default: one hard ceiling for the whole trial, 25 USD (the builder's number), looked at again once ten trials have run.
- **Prediction:** one ceiling near 25 USD (60 %); another number (30 %); other (10 %).
- **Peter:** "let's go with $30 for the free trial period, and if the user pays, extend this to the subscription's cap. Pls note that this variable together needs to be double-checked before the actual beta release, together with the subscription pricing. This is just a value to start with in the code."
- **Score:** hit. Built in #649 as a setting of 30 USD over the whole trial.
- **Source:** Loore voice review, node 201896 answering node 201895, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Payments: a pre-filled person without a subscription sees the subscribe page only

- **Kind:** product scope
- **Situation:** as in the entry before. A person pre-filled from the Community Archive signs in and has no subscription. Recommended: the prepared profile shown above the subscribe page, as the reason to subscribe. The default, from Peter's words: the subscribe page only.
- **Prediction:** the profile shown (50 %); the subscribe page only (40 %); other (10 %).
- **Peter:** "the initiation experience still remains to be designed, so for now let's go with just the subscribe page. Showing just the profile is ineffective for activation, which we learned from the Aug/Sep 30 signups."
- **Score:** miss
- **Why it missed:** the prepared profile was taken as the reason to subscribe. Peter has evidence against it: showing a profile alone did not activate the signups of August and September. What a new subscriber sees first waits for its own design.
- **Source:** Loore voice review, node 201896 answering node 201895, 2026-11-12 (Fable 5.2)
- **Applies to:** #438, #649

### 2026-11-12 · Voice: the approval announcement is a clip of its own

- **Kind:** UX
- **Situation:** the follow-up of #645 (PR #657) says a fixed sentence after a Voice reply whose change waits for approval. The coordinating builder's reading of Peter's answer (node 201891) added the sentence to the reply's own audio, so a replay after the change was decided would still say that a change waits. The #657 builder listed this under Needs Peter and recommended keeping it; the coordinating builder agreed in its message to Peter, because audio made again would cost a speech call each time.
- **Prediction:** keeps it (60 %, the #657 builder's); the reply's audio made again without the sentence after the decision (30 %); other (10 %).
- **Peter:** "the announcement should be TTSed as a separate chunk and appended to the queue. So that when it's not pending, it's not voiced out anymore"
- **Score:** miss: "other" (10 %). Built in #657 as two cached clips (one change, several changes), queued after the reply only while its changes wait; merged in train #658.
- **Why it missed:** the choice was framed as keeping the stored audio or paying for new audio. A separate clip, made once per voice, avoids both; neither builder looked for a third way.
- **Source:** Claude Code session 2026-11-12, PR #657's Needs Peter (Opus 5.5; the coordinating builder, Fable 5.2, agreed)
- **Applies to:** #645, #657, #658

### 2026-11-12 · Voice: the approval announcement: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** his answer above: a design that neither option held.
- **Score:** hit
- **Source:** Claude Code session 2026-11-12 (Opus 5.5)
- **Applies to:** #657

### 2026-11-12 · Train #658: the choices left as built

- **Kind:** UX
- **Situation:** the summary node of train #658 (node 201899) listed eight choices left as built in #650, #657 and their combination, for Peter to object to: a waiting change answers before the thread-length limit; a Voice reply that reaches the limit plays to its end; Voice opened on a thread already over the limit shows only the limit screen; near the limit an uncertain estimate is counted exactly by the provider before a refusal; tool rounds inside one reply are not measured; a recording that finishes while a change waits is saved without a reply; Glean stays available while a change waits; the announcement clip is made once per voice and billed to the account that first needs it.
- **Prediction:** each kept (70 %); the one most likely objected to: the limit screen alone on a thread already over the limit (objected, 30 %).
- **Peter:** ticked all eight, the review's note and the three "not checked" items on node 201899, then merged the train: "merged 658"
- **Score:** hit: all eight kept.
- **Source:** Claude Code session 2026-11-12; train summary node 201899 (Fable 5.2)
- **Applies to:** #650, #657, #658

### 2026-11-12 · Circles: no dialog under Loore's own default prompt

- **Kind:** privacy
- **Situation:** under Peter's rule of 2026-11-12, every AI reply in a circle thread is private to the person who asked for it. #631 still showed a dialog before such a reply whenever a prompt someone else wrote reads the requester's data or turns tools on. The coordinating builder asked whether to keep it and recommended keeping it (the default); no prediction was written.
- **Decision:** recommended keeping the dialog whenever someone else's prompt reads the requester's data.
- **Peter:** "what do you mean by reading the requester's data?" · after the explanation: "I think what's important is not whether the sys prompt was created by Anna, or Ben, but whether the prompt Anna shared is the default sys prompt, or whether Anna edited it (or made a completely new one). If it's the default unedited sys prompt of Loore, then Ben can trust it more given that the AI reply is now private by default. The dialog should be there if the sys prompt is edited, or created from scratch and is using any Loore placeholders."
- **Score:** miss
- **Why it missed:** the rule was tied to who wrote the prompt. Peter ties it to whether the prompt is Loore's own unedited text, which a reader can trust now that nobody else sees the reply.
- **Source:** Claude Code session 2026-11-12, on PR #631's Needs Peter 3 (Fable 5.2)
- **Applies to:** #631

### 2026-11-12 · Circles: LLM Response only under one's own nodes

- **Kind:** product scope
- **Situation:** in a public thread, LLM Response works only under one's own nodes. #631 as built let every member of a circle thread ask for an AI reply under any node they can read, the author's entry included. The coordinating builder asked whether Circles keeps that or follows the public rule, and recommended keeping it: the reply is private, and asking one's AI about a friend's entry is a main use. The default was as built.
- **Prediction:** the public rule (55 %); kept as built (45 %).
- **Peter:** "this is currently not possible, is it? Generating LLM replies is possible only under one's own nodes, right? At least that was the intention behind public threads. Does it hold in circles as well?" · "public rule"
- **Score:** hit
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #631

### 2026-11-12 · Circles: an AI reply under any node of a circle thread

- **Kind:** product scope
- **Situation:** as in the entry before.
- **Decision:** the first build let a member ask for an AI reply under any node of the thread, and the coordinating builder recommended keeping it.
- **Peter:** "public rule"
- **Score:** miss. Rebuilt: LLM Response only under the viewer's own nodes, as in public threads.
- **Why it missed:** the circle thread was designed as something new, and the wider choice was kept. Peter applies the rule he set for public threads unless there is a reason to differ.
- **Source:** Claude Code session 2026-11-12; the choice of #631's first build (Fable 5.2)
- **Applies to:** #631
- **Rule:** candidate: a circle thread follows the rules of a public thread unless Peter decides otherwise

### 2026-11-12 · What is left for the Beta: the work for the night

- **Kind:** product scope
- **Situation:** node 201900 listed the work between now and the first paying Beta user and proposed an order (the default): the legal pages (#440) and the pause for unused accounts (#647) now; next a brief with the prefill's (#437) six open questions; the alpha free month and referrals (#439) after payments (#649) merge; a design of the first experience after the prefill answers.
- **Prediction:** accepts the order (60 %); the prefill or the first-experience design before the legal pages (30 %); other (10 %).
- **Peter:** "I think payments, legal pages and referals should be good for you to work on over this night. Tomorrow I fill in the missing info and review your work on selection of target CA accounts for Beta and together we design the first experience for them." · "Prefill pipeline from lab to prod is imo quite easy and purely technical task that should be easy once we have a better idea of the things I mentioned above."
- **Score:** miss: "other". Referrals moved before the merge of payments, and the prefill after the selection and the design of the first experience.
- **Why it missed:** the prefill was ranked by how much it blocks the Beta. Peter sees it as technical work that is easy once the selection and the first experience are clear, so its questions can wait.
- **Source:** Loore voice review, node 201902 answering node 201900, 2026-11-12 (Fable 5.2)
- **Applies to:** #437, #439, #440, #649

### 2026-11-12 · What is left for the Beta: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** his answer above, which changed the order.
- **Score:** hit
- **Source:** Loore voice review, node 201902, 2026-11-12 (Fable 5.2)
- **Applies to:** #437, #439

### 2026-11-12 · Whom to invite: what the order aims at

- **Kind:** product scope
- **Situation:** Peter asked for a principled way to order the accounts to invite to the Beta, with measures that can be combined; design only, the selection to run later. The coordinating builder's design (node 201901) asked three questions with defaults. The first: what the order optimises. Recommended, and the default: that the person still uses Loore a month after the invitation.
- **Prediction:** accepts (70 %); wants paying, or fit with Loore's mission, weighted more (30 %).
- **Peter:** "is there a particular motivation behind your recommendation?" · "my default answer without thinking too much would be "turn CA users into paying Loore users". Why is your recommendation better?"
- **Score:** miss: the second option (30 %). The builder agreed in node 201905 that his target is the better one, and the selection got a fifth factor: the chance that the person pays.
- **Why it missed:** continued use was taken as the outcome. It stands in for what Peter wants, paying users, and does not measure whether a person would pay.
- **Source:** Loore voice review, node 201904 answering node 201901, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Whom to invite: one invitation in five outside the top

- **Kind:** product scope
- **Situation:** as in the entry before. The second question: each wave keeps one invitation in five for accounts outside the top, to test assumptions such as "large accounts don't answer". Recommended, and the default.
- **Prediction:** accepts (55 %); no, the waves are too small (45 %).
- **Peter:** "sounds good, yes"
- **Score:** hit
- **Source:** Loore voice review, node 201904 answering node 201901, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Whom to invite: large accounts wait for a later wave

- **Kind:** product scope
- **Situation:** as in the entry before. The third question: whether a large following lowers an account's place (a steep discount, cancelled when Peter knows the person; recommended, and the default) or cuts it off.
- **Prediction:** accepts the discount (65 %).
- **Peter:** "we should know they are good targets, but we shouldn't start with them for the Beta release. We should keep them for later, when there is already some social proof of Loore being used by new paying users, ideally writing about Loore publicly"
- **Score:** miss: neither option. Large accounts are ranked and kept for a later wave.
- **Why it missed:** size was treated as a lower chance of an answer. Peter treats large accounts as a later step, once paying users speak about Loore in public.
- **Source:** Loore voice review, node 201904 answering node 201901, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Whom to invite: ask or decide

- **Kind:** escalation
- **Situation:** as in the three entries before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "is there a particular motivation behind your recommendation?" Two of his three answers went against the recommendation.
- **Score:** hit
- **Source:** Loore voice review, node 201904, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Whom to invite: "the archive library is missing"

- **Kind:** process
- **Situation:** with the design node, the coordinating builder told Peter it could not check the follower counts of five earlier picks "because the Python environment here lacks the library that reads the archive files". It had tried two libraries in one environment.
- **Decision:** reported the counts as impossible to check here and left the check to the selection run.
- **Peter:** "what do you mean? We've been reading the archive files for a long time"
- **Score:** miss. Another library in the project's environment reads the files, and the counts were checked minutes later.
- **Why it missed:** a failed import was reported as a fact about the machine, without looking for the tool the earlier archive work had used.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite
- **Rule:** candidate: before telling Peter that something can't be done here, look for how the project did it before

### 2026-11-12 · Whom to invite: "paying" includes the discounted price

- **Kind:** product scope
- **Situation:** after Peter's answer on the target, the builder added a factor for the chance that the person pays (node 201905), and lowered it for people who say money is tight.
- **Decision:** a lower score for accounts that say money is tight.
- **Peter:** "one clarification: the paying can be even the discounted price. We're not maximizing profit, so a person who is tight on money, but great in all other dimensions and would be happy to use loore actively, just for a discounted price is still a good target for Beta"
- **Score:** miss. Such accounts are now marked as candidates for the discounted price, with a mild weight.
- **Why it missed:** "paying" was read as paying the full price. Peter wants active paying users at any of the prices, the discounted one included.
- **Source:** Loore voice review, node 201906 answering node 201905, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Whom to invite: where a large account starts

- **Kind:** product scope
- **Situation:** node 201905 set the first wave's limit at 5,000 followers (the builder's number). Peter had called one earlier pick with 2,557 followers fine and one with 8,441 too big.
- **Prediction:** accepts (60 %); lower, such as 3,000 (30 %); other (10 %).
- **Peter:** "for me big account is already from 1000 followers up. We're talking TPOT big, not global twitter big"
- **Score:** miss: lower than both numbers in the prediction. The first wave holds accounts under 1,000 followers; about three accounts in five in the archive are below that.
- **Why it missed:** the limit was placed between two examples, on the scale of X as a whole. Peter measures size within the community the Beta draws from.
- **Source:** Loore voice review, node 201906 answering node 201905, 2026-11-12 (Fable 5.2)
- **Applies to:** the selection of accounts to invite

### 2026-11-12 · Circles: "default" decided by the exact text

- **Kind:** privacy
- **Situation:** under Peter's rule in the entry "Circles: no dialog under Loore's own default prompt", a reply under Loore's unedited default prompt needs no dialog. The Circles builder decided "default" on the server by comparing a prompt's text with Loore's default text, and the coordinating builder reported it to Peter as one of the things the rule rests on.
- **Decision:** a prompt counts as Loore's default when its text equals the default's text.
- **Peter:** "I think there is a better way to check than exact text comparison. Default sys prompts are only referenced on the nodes - plus there needs to be a check of the version. Not sure how it works when the user edits the default prompt via the Prompts page, whether it's as easy to detect"
- **Score:** miss. Rebuilt: a prompt counts as default when its node still links a prompt version that the server made from Loore's default file, and the version's text matches the hash of the file it records.
- **Why it missed:** the check compared what was easiest to read, the text, instead of the record Loore keeps of where each prompt version came from.
- **Source:** Claude Code session 2026-11-12; the decision is the Circles builder's (Opus 5.5)
- **Applies to:** #631

### 2026-11-12 · Circles: an older version of Loore's default prompt

- **Kind:** privacy
- **Situation:** as in the entry before. A thread started months ago links an older version of Loore's default prompt. The default: it counts as Loore's default, since Loore wrote it, so no dialog.
- **Prediction:** older versions count as default (65 %).
- **Peter:** "I think we should show the dialog for older defaults, but warn the user that they are old"
- **Score:** miss. Built: the dialog shows and says the thread uses an older version of Loore's prompt. After a deploy that changes a default prompt file, threads on the previous file show this dialog.
- **Why it missed:** the builder asked who wrote the text. Peter asks whether the reader can trust it as it is now, and an old version is not what Loore offers today.
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #631

### 2026-11-12 · Circles: the dialog, LLM Response and older defaults: ask or decide

- **Kind:** escalation
- **Situation:** the three Circles questions above: the dialog under someone else's prompt, LLM Response under any node, and older default versions.
- **Decision:** asked Peter instead of deciding.
- **Peter:** each answer changed the build: "public rule" · "I think we should show the dialog for older defaults, but warn the user that they are old"
- **Score:** hit
- **Source:** Claude Code session 2026-11-12 (Fable 5.2)
- **Applies to:** #631

### 2026-11-13 · Alpha free month: one start date for all testers

- **Kind:** product scope
- **Situation:** #661 gives alpha testers a free month and then the discounted price (Peter, 2026-11-12). Its builder started each tester's month at their first visit after payments are switched on and listed this under Needs Peter, with the first visit as the default. The coordinating builder kept the default overnight without marking it as likely to be overruled.
- **Decision:** the month starts at each tester's first visit.
- **Peter:** "at the beta release date I'll decide later"
- **Score:** miss. Rebuilt: one start date for all testers, from 00:00 UTC of the date Peter gives the command; moving it is a separate step.
- **Why it missed:** the month was counted from use, so that no tester loses days before they come. Peter ties it to the Beta's release, one date that he sets.
- **Source:** Claude Code session 2026-11-13, on PR #661's Needs Peter 2; the decision is the #661 builder's (Opus 5.5)
- **Applies to:** #438, #661

### 2026-11-13 · Alpha free month: the usage limit

- **Kind:** cost
- **Situation:** as in the entry before. Until a tester's first payment, the coordinating builder set the usage limit to the discounted level's ceiling (50 USD today, the same as Standard's).
- **Decision:** the discounted level's ceiling until the first paid invoice.
- **Peter:** "the standard limit" · after the builder restated it as "the standard level's limit, whichever level the tester chose": "not whichever the tester chose. By standard I meant the $50 cap"
- **Score:** miss. The amount is the same today; the setting now reads Standard's ceiling, counted once from the month's start to the first paid invoice.
- **Why it missed:** the limit was tied to the price testers are offered. Peter ties it to the standard cap that applies to everyone.
- **Source:** Claude Code session 2026-11-13, on PR #661's Needs Peter 5 (Fable 5.2)
- **Applies to:** #438, #661

### 2026-11-13 · Alpha free month: ask or decide

- **Kind:** escalation
- **Situation:** as in the two entries before. Both were open under #661's Needs Peter, with defaults.
- **Decision:** asked Peter instead of deciding.
- **Peter:** both answers changed the build ("at the beta release date I'll decide later" · "the standard limit").
- **Score:** hit
- **Source:** Claude Code session 2026-11-13 (Fable 5.2)
- **Applies to:** #661

### 2026-11-11 · #623 changed only the entry that holds an import's key

- **Kind:** privacy
- **Situation:** #593 (PR #623) made a re-import apply the dialog's AI usage and privacy to the archive's entries already in Loore. It applied them to the entry the duplicate check finds. A Word or PDF document, or a message over the per-entry size cap, is split into several entries and keeps its key on the last one, so a re-import with None left the earlier chapters readable to AI, and one with Chat opened only the last chapter.
- **Decision:** applied a re-import's settings to the entry that holds the item's key.
- **Score:** miss, traced from issue #638 (found by #637's builder). #672 changes every entry of the item.
- **Why it missed:** the builder could have seen in the import code that a split item keeps its key on its last part only, and asked which entries one imported item becomes.
- **Source:** issue #638, 2026-11-11; the settings were applied in #623 (Opus 5.5)
- **Applies to:** #593, #623, #638, #672

### 2026-11-11 · An import during window work in the Batch queue

- **Kind:** data safety
- **Situation:** when an import of older writing lands while a user's profile windows wait in the Batch queue, the window path (#545, #589) flags a rebuild from scratch, and the next collected window clears that flag. For a first build in the queue, imported entries in ranges the windows already cover were then not read until a later full rebuild, and nothing told the user. #637 kept this where its partial rebuild cannot run, named the case in its body and filed it.
- **Decision:** an import during window work flags a rebuild from scratch, which the next collected window clears.
- **Score:** miss, traced from issue #639 (filed by #637's builder). #673 keeps the import's date on the user and re-tips the profile once nothing is in flight.
- **Why it missed:** the flag was treated as answered by the next collected window, without checking that the window had read the import. A window already in the queue was rendered before the import, which the window path's builder could have seen. #637's builder saw the case and filed it instead of fixing it there.
- **Source:** issue #639, 2026-11-11; the window path came with #589, and #637 kept it (Opus 5.5)
- **Applies to:** #545, #589, #637, #639, #673

### 2026-11-12 · The pre-fill consent card promised a setting that does not exist

- **Kind:** user-facing text
- **Situation:** the card that asks whether Loore may build a profile from a person's public tweets (#267) says "You can change your mind later in Settings", and the "no" answer promises the same. No control in Settings changes the answer.
- **Decision:** wrote the sentence while the Settings control was left for later.
- **Score:** miss, traced from issue #662 (found while the privacy policy was drafted for #660).
- **Why it missed:** the builder of #267 could have seen that the Settings control was not part of its PR, and written only what the PR built, or filed the control together with the text.
- **Source:** issue #662, 2026-11-12; the card was built in #267 (Fable 5)
- **Applies to:** #267, #660, #662

### 2026-11-12 · Recordings set to None reached transcription through the API

- **Kind:** privacy
- **Situation:** the web and iPhone apps disable Record and Upload for an entry set to None, and #396 made AI replies and Voice refuse None. The server did not check AI usage on four recording and upload routes, so a recording marked None could still be sent to OpenAI for transcription by a direct API call, or when the setting changed during an upload.
- **Decision:** the server's None checks covered AI replies and Voice, not transcription.
- **Score:** miss, traced from issue #665 (found while the privacy policy was drafted). #671 refuses such recordings on the server and checks again before each transcription.
- **Why it missed:** the builder of #396 could have counted transcription as an AI call, since it sends the audio to a model, and checked every route that queues one.
- **Source:** issue #665, 2026-11-12; #396 (Opus 5.5)
- **Applies to:** #396, #665, #671

### 2026-11-12 · Email addresses reached error monitoring

- **Kind:** privacy
- **Situation:** #422 removed request data, query strings and stack-frame variables from Sentry reports. The sign-in and welcome mails logged the recipient's address, at INFO (a breadcrumb on the next error) and in the failure line (an error event), and the admin alerts logged the admin's address; the scrubber did not mask addresses.
- **Decision:** scrubbed request data and exception details, not addresses in log messages.
- **Score:** miss, traced from issue #666 (found while the privacy policy was drafted). #671 names recipients by id and masks anything shaped like an address.
- **Why it missed:** the builder of #422 could have searched the log calls for user data, as #671's builder did with a scan of every log call's arguments.
- **Source:** issue #666, 2026-11-12; #422 (Opus 5.5)
- **Applies to:** #422, #666, #671

### 2026-11-12 · OpenAI batch files were never deleted

- **Kind:** privacy
- **Situation:** background jobs on OpenAI's Batch API upload each batch's requests as a file, and OpenAI adds output and error files. Since the first batch path (#182), nothing deleted these files, so prompts that hold users' writing, and the answers, stayed stored at OpenAI after Loore had saved the results.
- **Decision:** uploaded batch files with no clean-up.
- **Score:** miss, traced from issue #667 (found while the privacy policy was drafted). #671 deletes them once the results are saved.
- **Why it missed:** the builder of #182 could have seen that an uploaded file stays stored at the provider until it is deleted; the later batch paths copied the pattern.
- **Source:** issue #667, 2026-11-12; the first batch path was #182 (Opus 4.8)
- **Applies to:** #182, #667, #671

### 2026-11-12 · Restoring a deleted split import in place

- **Kind:** data safety
- **Situation:** a Markdown file or a long ChatGPT/Claude message that was split into parts at import, then deleted and imported again with "restore", gets its whole text written into its last part. The text is duplicated, and that part ends far above the per-entry size cap.
- **Decision:** restore in place refills the entry that holds the item's key with the item's text.
- **Score:** miss, traced from issue #676 (found by the review of #672).
- **Why it missed:** as with #638, one imported item was treated as one entry. The builder of the duplicate check could have seen that a split item keeps its key on its last part.
- **Source:** issue #676, 2026-11-12; restore in place came with the duplicate check, #174 (Opus 4.8)
- **Applies to:** #174, #672, #676

### 2026-11-12 · Imports made public skip the quote check

- **Kind:** privacy
- **Situation:** #644 refuses to make an entry public while it quotes an entry that is not public. Its builder left the import routes out, because "text from other apps has no Loore quote markers" (accepted by merge in train #652). A re-import also writes privacy onto entries already in Loore, which can hold quotes, and since #672 it does so for every chapter of a split document.
- **Decision:** imports made public are not checked for quotes.
- **Score:** miss, traced from issue #677 (found by the review of #672).
- **Why it missed:** only new text from other apps was considered. The builder could have seen that a re-import changes the privacy of existing entries, which the user may have edited to add quotes.
- **Source:** issue #677, 2026-11-12; #644 (Opus 5.5)
- **Applies to:** #644, #652, #672, #677

### 2026-11-13 · Payments: a sentence about recordings read too widely

- **Kind:** process
- **Situation:** in node 201898 the coordinating builder had decided under Peter's rules that an account whose subscription ended makes no billed call: dictation and Voice are refused at the start. Peter answered with a sentence about recordings, which the builder read as overruling the whole decision, and it started a follow-up PR that let such accounts dictate again.
- **Decision:** read the sentence as covering every recording of an account whose subscription ended, and started building on that reading without confirming it.
- **Peter:** "User's recorded message should be stored on Loore's servers, possibly even transcribed (transcription is cheap). Just further AI use should be blocked." · asked what he meant: "Voice mode shouldn't start with a subscription expired"
- **Score:** miss. He meant only a recording already under way when the subscription ends. The follow-up (#682) was narrowed to that case, and the start stays refused.
- **Why it missed:** a correction was given the widest scope its words allow, and work started before one line to Peter could have confirmed which case he meant.
- **Source:** Claude Code session 2026-11-13 (Fable 5.2)
- **Applies to:** #649, #682
- **Rule:** candidate: confirm the scope of a correction in one line before building on it

### 2026-11-13 · Search for accounts set to None: the code, not the text

- **Kind:** privacy
- **Situation:** the review of the legal pages found that search words go to OpenAI to be embedded even for accounts whose Default AI usage is None. The morning node (201914) recommended, as the default, that the privacy text say so, with a code change as a later follow-up.
- **Decision:** recommended describing it in the text now and changing the code later.
- **Peter:** "just do the followup: disable search for accounts with ai_usage None, because we allow only semantic search (keyword search is costly because of KMS, and is allowed only for admins)"
- **Score:** partial. The change was the right one; the timing was not: he wanted the code changed at once (#686).
- **Why it missed:** a gap between the code and the hard line "no AI means no AI" was treated as something to disclose, when the rule asks for the code to follow it.
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #660, #684, #686

### 2026-11-13 · Legal pages: the minimum age

- **Kind:** product scope
- **Situation:** the draft Terms and Privacy pages (#660) left seven choices to Peter, each with a recommendation as the default (node 201914). The first: the minimum age.
- **Decision:** recommended 18.
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #440, #660

### 2026-11-13 · Legal pages: the AI default described as Chat

- **Kind:** privacy
- **Situation:** as in the entry before. New accounts start at AI usage Chat in the code, while Terms 2.0 said None. The choice: the text says Chat, as the code does, or the code changes to None.
- **Decision:** recommended that the text describe Chat, the code's default.
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #440, #660

### 2026-11-13 · Legal pages: refunds

- **Kind:** cost
- **Situation:** as in the entry before. What the Terms promise when someone cancels mid-month.
- **Decision:** recommended no refund for part of a month unless the law requires one.
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #440, #660

### 2026-11-13 · Legal pages: profiles prepared before someone joins

- **Kind:** privacy
- **Situation:** as in the entry before. Profiles that Loore prepares from public posts before a person joins need a legal basis in the privacy text.
- **Decision:** recommended legitimate interest, to be checked by whoever checks the text, and deleting prepared accounts that nobody claims after a set time.
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit. The period became 90 days (entry "Unclaimed prepared accounts: 90 days").
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #437, #660, #685

### 2026-11-13 · Legal pages: the robots file

- **Kind:** privacy
- **Situation:** as in the entry before. The site's robots file invites AI-training crawlers to public entries (#252), with no decision of Peter's on record.
- **Decision:** recommended leaving it as it is and describing it neutrally.
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #252, #660

### 2026-11-13 · Legal pages: who checks the text

- **Kind:** process
- **Situation:** as in the entry before. Recommended: Peter reads the text himself for the Beta.
- **Prediction:** the builder drafts, Peter reads it himself, and no lawyer checks it for the Beta (60 %).
- **Peter:** "as for the rest of the decisions pls go with your recommendations"
- **Score:** hit
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #440, #660

### 2026-11-13 · A trial that ended unpaid: the summary contradicted its node

- **Kind:** process
- **Situation:** node 201898 asked about a trial that ended without a payment and said that an account whose subscription ended can read, write and export. The morning node summarised it as "as built, that person cannot export what they wrote", meaning an account that is not let in at all, without saying so.
- **Decision:** wrote the summary line without comparing it with the node it pointed to.
- **Peter:** "not sure what argument you're talking about here. When I look at node 201898 I see: … this seems to contradict the line on this node..?"
- **Score:** miss
- **Why it missed:** two account states were mixed in one sentence. The pattern "Claims passed on without a check", here a summary of the builder's own node.
- **Source:** Loore voice review, node 201919 answering node 201914, 2026-11-13 (Fable 5.2)
- **Applies to:** #649, #660

### 2026-11-13 · Export for an account that is not let in

- **Kind:** product scope
- **Situation:** Ben writes for two weeks in a trial, his card is declined, and his account is not let in: as built he cannot read, write or export. Recommended, and the default: open the data download alone for accounts that are not let in.
- **Prediction:** yes (80 %); no (10 %); other (10 %).
- **Peter:** "yes, Ben should be able to export" · "one question, though - if Ben cancels after the payment failed, that would give him more options how to use Loore … That's a little weird, but also no big deal. I wouldn't fix that for beta"
- **Score:** hit. Built in #682.
- **Source:** Loore voice review, node 201922 answering node 201920, 2026-11-13 (Fable 5.2)
- **Applies to:** #649, #682

### 2026-11-13 · Unclaimed prepared accounts: 90 days

- **Kind:** privacy
- **Situation:** a prepared account that nobody signs in to is deleted after a period, which the privacy text states. Recommended: 90 days from the day the profile was built.
- **Prediction:** accepts 90 days (50 %); shorter (30 %); longer (20 %).
- **Peter:** "are we talking about the case when Loore prod is prefilled from the cloud bucket? Then yes, 90 days makes sense to remove it from prod Loore. I wouldn't remove it from the cloud bucket, though. Technically, that's a separate entity from Loore.org."
- **Score:** hit, for accounts in Loore. The material prepared outside Loore is not deleted by this rule.
- **Source:** Loore voice review, node 201922 answering node 201920, 2026-11-13 (Fable 5.2)
- **Applies to:** #660, #685, #701

### 2026-11-13 · Stripe: feedback on their documentation

- **Kind:** process
- **Situation:** a builder found that a coupon type Stripe documents for Managed Payments was refused by the API. Whether to send Stripe one piece of feedback that names no account, person or Loore detail.
- **Prediction:** send it (60 %); not worth it (40 %).
- **Peter:** "what did they ask for and what do you suggest sending them?" · after reading the text: "good, send it"
- **Score:** hit
- **Source:** Loore voice review, nodes 201919 and 201922, 2026-11-13 (Fable 5.2)
- **Applies to:** #664

### 2026-11-13 · Material prepared outside Loore: what the privacy text says

- **Kind:** privacy
- **Situation:** the profiles prepared for the Beta's invitations are made outside Loore from public archives and stored there. Recommended (node 201923): Loore's privacy text discloses that material and deletes it on request, with no fixed period for the Beta.
- **Prediction:** accepts (60 %); wants it left out of Loore's policy (30 %); sets a period (10 %).
- **Peter:** "this is true if the profile is written based on private data, but we are now talking only profiles based on public data" · "Does this change any legal reasoning here?"
- **Score:** miss. After two more rounds the answer was the 30 % option (entry "The privacy page covers only Loore").
- **Why it missed:** the material was weighed as the most sensitive thing Loore holds. Peter weighs it by its source: public posts, made into profiles outside Loore.
- **Source:** Loore voice review, node 201924 answering node 201923, 2026-11-13 (Fable 5.2)
- **Applies to:** #660, #702

### 2026-11-13 · What the archive's policy and X's terms say, argued unread

- **Kind:** process
- **Situation:** in the same discussion the coordinating builder argued twice about what people had agreed to: what uploaders to the Community Archive can expect, and that someone whose posts are fetched through X's API "has agreed to X's terms and to nothing else". It had read neither text.
- **Decision:** reasoned about both from assumption, without reading the archive's policy or X's terms first.
- **Peter:** "pls check out the community archive licence" · "in the examples how the data uploaded to the community archive there is explicitly written that anybody could run the data through an LLM" · "pls check X's terms"
- **Score:** 2 × miss. The archive's privacy policy names analysis by researchers and developers and the fine-tuning of language models; X's terms say that users agree to X making their posts available to other companies through its interfaces, and bind developers to rules of their own.
- **Why it missed:** claims about what a text says were made from intuition. The pattern "Claims passed on without a check", for legal texts.
- **Source:** Loore voice review, nodes 201926 and 201930, 2026-11-13 (Fable 5.2)
- **Applies to:** #660, #689, #691
- **Rule:** candidate: read the primary terms before reasoning about what people agreed to

### 2026-11-13 · The privacy page covers only Loore

- **Kind:** privacy
- **Situation:** as in the entry before last. Two options: (A) one sentence on Loore's privacy page about the material prepared outside Loore, deleted on request; (B) Loore's page covers only Loore, and the invitation says where the profile came from and how to have everything deleted. After reading the archive's policy the builder made B the default.
- **Prediction:** B (50 %); A (35 %); other, such as asking a lawyer (15 %).
- **Peter:** "yeah, that's what I'd like"
- **Score:** hit
- **Source:** Loore voice review, node 201954, 2026-11-13 (Fable 5.2)
- **Applies to:** #660, #702

### 2026-11-13 · Who tells the archive's maintainers

- **Kind:** process
- **Situation:** Glean showed the posts of 3 November for days because the Community Archive's daily export had stopped. Who reports it to the archive: Peter himself, or the builder in an issue on their repository.
- **Prediction:** Peter tells them himself (60 %); the builder files an issue (40 %).
- **Peter:** told the maintainers himself (in the Claude Code session; his words were not kept).
- **Score:** hit
- **Source:** Loore voice review, node 201932, 2026-11-13 (Fable 5.2)
- **Applies to:** #688, #690

### 2026-11-13 · A key for the archive's new interface

- **Kind:** release/ops
- **Situation:** as in the entry before. The archive's old interface was to retire on 19 November, and the pre-fill needs a personal key for the new one.
- **Prediction:** Peter gets a key (75 %).
- **Peter:** created one key for each environment and set them himself.
- **Score:** hit
- **Source:** Loore voice review, node 201932, 2026-11-13 (Fable 5.2)
- **Applies to:** #690

### 2026-11-13 · Referrals: one fixed credit for both

- **Kind:** cost
- **Situation:** #664 gave each side of a referral 7/30 of what their own next invoice charges, tax included, so the amount varied with level and country (8.33 for Standard in Germany, 27.49 for a Supporter). The train's summary node (201912) asked whether counting the week with tax was right, and the coordinating builder recommended keeping it.
- **Decision:** 7/30 of each side's next invoice, tax included, kept as built.
- **Peter:** "the credit from referrals should be one week, or 1/4th of the standard subscription. If the inviter or the invitee have higher level of subscription, that shouldn't change the amount they are credited"
- **Score:** miss. #696 gives both sides 7.50 USD, a quarter of Standard's price, at any level and with any tax.
- **Why it missed:** a week was read as a week of what each person pays. Peter wants one fixed amount: money again, where his rule is simpler than the builder's.
- **Source:** Loore voice review, node 201939 answering node 201912, 2026-11-13; built by the #664 builder and recommended as built by the coordinating builder (Fable 5.2)
- **Applies to:** #439, #664, #696

### 2026-11-13 · Referrals: 7.50 off the total for everyone

- **Kind:** cost
- **Situation:** after the entry before. A quarter of 30 dollars is 7.50; seven days of thirty would be 7.00. Peter then asked how tax comes in; the builder explained that the credit comes off the total after tax, and proposed a flat 7.50 for everyone.
- **Prediction:** 7.50 rather than 7.00 (65 %); after his question on tax: a flat 7.50 off the total, the same for everyone (75 %).
- **Peter:** "could you pls explain how is tax involved? I didn't say it should be independent of tax, I don't understand the tax here" · after the explanation: "great"
- **Score:** hit
- **Source:** Loore voice review, nodes 201941 and 201943, 2026-11-13 (Fable 5.2)
- **Applies to:** #696

### 2026-11-13 · Referrals: a limited number of invites

- **Kind:** product scope
- **Situation:** Peter asked how many invite links a person has, whether they are tracked, and whether they should be limited (node 201939). As built in #664: one reusable link per person, no limit, for everyone let in. Recommended in node 201940: keep it.
- **Prediction:** keep as built (50 %); paying customers only (30 %); a limited number of invites (20 %).
- **Peter:** "I'm leaning yes, but I'm not sure how many. Leaning 1 per month" · "scarcity also has the effect that the inviter will actually think about who might be right for Loore. It's a prevention of just sending spammy invites to all contacts, or posting them on public places. That would be bad marketing. Scarcity leads to selectiveness and that we want."
- **Score:** miss: the 20 % option.
- **Why it missed:** limits were judged by what they did for other services, controlling growth or bounding cost, which approval and a self-limiting reward already did for Loore. Peter wanted the effect on the inviter: an invite worth choosing a person for.
- **Source:** Loore voice review, node 201941 answering node 201940, 2026-11-13 (Fable 5.2)
- **Applies to:** #439, #664, #696

### 2026-11-13 · Referrals: unused invites are not kept

- **Kind:** product scope
- **Situation:** after the entry before, the builder proposed single-use invites, one new invite a month, unused ones kept up to three, and the reward only through an invite.
- **Prediction:** accepts (55 %); strictly one a month with nothing kept (25 %); other (20 %).
- **Peter:** "no keeping of invites pls" · "how do you propose to combat that? I don't see it in your proposal" · "one invite a month, no accumulation of invites"
- **Score:** miss: the 25 % option. He also found that the proposal did not say how an invite posted in public is kept from earning.
- **Why it missed:** saving up invites was proposed so that nobody feels pressed to spend one before the month ends. Peter keeps the scarcity strict.
- **Source:** Loore voice review, node 201943 answering node 201942, 2026-11-13 (Fable 5.2)
- **Applies to:** #696

### 2026-11-13 · Referrals: an invite names one person

- **Kind:** product scope
- **Situation:** to keep an invite posted in public from earning a reward, the builder proposed and built invites addressed to one named person, by X handle or email address (the default).
- **Prediction:** accepts addressed invites (60 %); a plain single-use link (30 %); other (10 %).
- **Peter:** accepted the addressing without comment and asked for a warning (next entry).
- **Score:** hit
- **Source:** Loore voice review, node 201945 answering node 201944, 2026-11-13 (Fable 5.2)
- **Applies to:** #696

### 2026-11-13 · Referrals: someone else following an invite is told

- **Kind:** UX
- **Situation:** as in the entry before. As proposed, anyone other than the named person who follows the invite signs up normally, with no inviter recorded, and nothing tells them.
- **Decision:** a visitor who is not the named person signs up without being told.
- **Peter:** "I'd prefer if there was a warning saying the invite for sb else. Because the invite could be used by the right person, but eg. by accident use a different email, or twitter handle. They should know the invitation was for somebody else. They should still have the option to sign up without the invitation, thus also without reward"
- **Score:** miss. #696 tells the person that the invite was for someone else and lets them continue without it.
- **Why it missed:** silence was chosen so that the invite reveals nothing. Peter prefers telling the person plainly, since the right person may have used another address or handle.
- **Source:** Loore voice review, node 201945 answering node 201944, 2026-11-13 (Fable 5.2)
- **Applies to:** #696

### 2026-11-13 · Referrals: the same-browser rule for emailed invites

- **Kind:** privacy
- **Situation:** after the review of #664, the coordinating builder made an invite through an email sign-in count only when the emailed link is opened in the browser that asked for it, so that nobody could attach their own code to another person's sign-in email. The cost: Ben opens Ana's invite on a laptop and the sign-in email on his phone, and no inviter is recorded.
- **Prediction:** Peter keeps it (80 %). After his questions, with invites now limited: remove it (70 %).
- **Peter:** "who asked for what? I don't understand this line" · after the first explanation: "sorry, why is this wrong? Mallory still invited Ben, so if Ben later pays, both are credited. What am I missing?" · after the second, which recommended removing the rule once invites are limited: "great"
- **Score:** miss + hit. The rule was removed in #696.
- **Why it missed:** the protection was weighed for a reusable link without limit. With one invite a month, guessing someone's address costs the guesser their only invite, and the rule's cost to honest invites weighs more. The first explanation also left out that Mallory had not invited Ben.
- **Source:** Loore voice review, nodes 201939, 201941 and 201943, 2026-11-13 (Fable 5.2)
- **Applies to:** #664, #696

### 2026-11-13 · Referrals: ask or decide

- **Kind:** escalation
- **Situation:** the referral questions above: the amount of the credit, limits on invites, keeping unused invites, someone else following an invite, and the same-browser rule.
- **Decision:** asked Peter instead of deciding.
- **Peter:** his answers changed the amount, the number of invites and the warning ("one invite a month, no accumulation of invites").
- **Score:** hit
- **Source:** Loore voice review, nodes 201939 to 201945, 2026-11-13 (Fable 5.2)
- **Applies to:** #664, #696

### 2026-11-13 · With payments on, nobody waits for approval

- **Kind:** product scope
- **Situation:** Peter called waiting for his approval "a bad first UX" (node 201941). Proposed: with payments on, starting a pre-fill counts as the approval; people already prepared who opt in are let in when their profile is ready; everyone else goes straight to the trial step; Peter keeps a switch to block an account.
- **Prediction:** yes (75 %).
- **Peter:** "I agree with all 4 proposed points in the section"
- **Score:** hit. Built in #700.
- **Source:** Loore voice review, node 201943 answering node 201942, 2026-11-13 (Fable 5.2)
- **Applies to:** #697, #700

### 2026-11-13 · The bucket hand-off: built now

- **Kind:** product scope
- **Situation:** as in the entry before. Point 2 needs a hand-off of the prepared profiles into production, which was not built. The default: file it as its own Beta issue.
- **Decision:** proposed filing the hand-off as an issue for later.
- **Peter:** "pls, build the bucket hand-off, and fill the bucket with data from the lab VM"
- **Score:** miss. Built as #702.
- **Why it missed:** the pattern "A recommendation to defer gets 'do it now'": the hand-off was the missing piece of the flow he had just agreed to.
- **Source:** Loore voice review, node 201943 answering node 201942, 2026-11-13 (Fable 5.2)
- **Applies to:** #698, #702

### 2026-11-13 · Imports are always private

- **Kind:** privacy
- **Situation:** Peter asked whether importing anything as public makes sense (#677). Recommended in node 201921, and the default: no import is ever public; Circles was left as it was.
- **Prediction:** agrees to remove Public (65 %); keeps it for some path (35 %).
- **Peter:** "imports should never be public, nor circles. Basically the drop down menu shouldn't be there, but the dialog should state that all imports are private and they can publish selected nodes manually."
- **Score:** hit. Built in #699.
- **Source:** Loore voice review, node 201947 answering node 201921, 2026-11-13 (Fable 5.2)
- **Applies to:** #677, #699

### 2026-11-13 · Imports: Circles left as a choice

- **Kind:** privacy
- **Situation:** as in the entry before.
- **Decision:** left Circles as a choice on the import screens, since Circles is switched off for all but chosen accounts.
- **Peter:** "imports should never be public, nor circles."
- **Score:** miss. #699 removes the privacy choice from the import screens.
- **Why it missed:** only Public was weighed. The same reason holds for Circles: old writing from other apps would reach readers without the person choosing each entry.
- **Source:** Loore voice review, node 201947 answering node 201921, 2026-11-13 (Fable 5.2)
- **Applies to:** #631, #677, #699

### 2026-11-13 · #691: the no-Train mark widened to replies from saved references

- **Kind:** privacy
- **Situation:** #691 keeps posts fetched through X's API from ever training. The coordinating builder told its builder to extend the mark to replies written from saved references, as "the same gap for external content".
- **Decision:** widened the fix to saved references.
- **Score:** miss, found by the re-review of #691 and reverted before the merge. It reversed Peter's decision of 2026-09-29 that replies written from references may train: the re-review measured that a Train account with saved references would end up mostly on the chat key, without anyone seeing it.
- **Why it missed:** the neighbouring rule's own decision was not looked up in this log before the fix was widened to it.
- **Source:** Claude Code session 2026-11-13, the re-review of #691 (Fable 5.2)
- **Applies to:** #689, #691
- **Rule:** candidate: before widening a fix to a neighbouring rule, look up that rule's decision in the log

### 2026-11-13 · Sign-in email limits built before Peter's go

- **Kind:** product scope
- **Situation:** the sign-in email limits of #703 came from a review finding, which went to Peter as a private note (node 201913). Before he answered, the coordinating builder had started the work and nearly finished it.
- **Decision:** built #703 before Peter had said yes.
- **Peter:** "I'd call the fix to this as a nice to have for Beta. Implementation shouldn't start right away, maybe in the evening if weekly limits allow, or maybe on Monday. I'd appreciate a reminder and I'll give you a yes or no for the build" · told that it was nearly done: "that's all right, feel free to finish this."
- **Score:** hit: he kept the work, and #703 merged in train #708.
- **Source:** Loore voice review, node 201952 answering node 201913, 2026-11-13 (Fable 5.2)
- **Applies to:** #703

### 2026-11-13 · Sign-in email limits: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "Implementation shouldn't start right away … I'd appreciate a reminder and I'll give you a yes or no for the build"
- **Score:** miss. The build also spent weekly budget before he could weigh it ("maybe in the evening if weekly limits allow").
- **Source:** Loore voice review, node 201952, 2026-11-13 (Fable 5.2)
- **Applies to:** #703

### 2026-11-13 · Which model writes a prepared profile

- **Kind:** cost
- **Situation:** the profiles prepared outside Loore were written by a cheap model, while production's default for a new person is Opus 5.5 (node 201950). Options: (a) load them as they are; (b) load at once, then rebuild the final profile with the person's own model (recommended, the default); (c) rerun the final merges with a frontier model before export.
- **Prediction:** (b) 50 %; (c) 25 %; (a) 25 %.
- **Peter:** "for the accounts we select for reaching out, I'd rerun the merge with Opus 5.5 before we port them to prod. The window profiles generated via Luna can be reused, just the merge will use a frontier model" · for the rest he asked what each way would cost.
- **Score:** partial: (c), for the accounts selected for outreach only, which was not offered as such.
- **Why it missed:** the options treated every prepared account alike. Peter separates the people Loore writes to, whose first impression is made now, from the rest.
- **Source:** Loore voice review, node 201954, 2026-11-13 (Fable 5.2)
- **Applies to:** #702

### 2026-11-13 · An Opus merge for every prepared account now

- **Kind:** cost
- **Situation:** as in the entry before. For the other prepared accounts, about 2,000, the builder estimated about 70 USD to rerun every final merge with Opus 5.5 now, against 7 to 9 cents per account when someone arrives, and recommended doing all of them now; the default was a 20-account trial run first.
- **Prediction:** all now (55 %); at first use (35 %); other (10 %).
- **Peter:** "no, definitely not all 2k now. Most of it would probably be wasted." · "not even that. I want to see your selection first, and then after I confirm my selection, we'd rerun the merge for just that" · "If rerunning merge on Opus 5.5 in sync mode costs 7-9 cents and is quick, I'd do it as part of the cloud bucket to prod prefill."
- **Score:** miss. The merge runs at load on production for each person who arrives, and ahead of time only for the accounts he selects.
- **Why it missed:** one rule for everyone and one less moving part were weighed above paying for profiles that may never be read. Peter pays per use as people arrive, not ahead for a whole population, even for a small sum.
- **Source:** Loore voice review, node 201959 answering node 201957, 2026-11-13 (Fable 5.2)
- **Applies to:** #702
- **Rule:** candidate: pay per use as people arrive; don't spend ahead for a population to keep things simple

### 2026-11-13 · Prepared profiles' model and cost: ask or decide

- **Kind:** escalation
- **Situation:** the two entries before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** both answers changed the plan ("no, definitely not all 2k now").
- **Score:** hit
- **Source:** Loore voice review, nodes 201954 and 201959, 2026-11-13 (Fable 5.2)
- **Applies to:** #702

### 2026-11-13 · Documents left mixed by earlier re-imports: count them first

- **Kind:** privacy
- **Situation:** #672 makes a re-import apply to every chapter of a split document, but does not repair documents that earlier re-imports left with different settings on different chapters, since only the person knows which setting they meant. Peter: "I think that's fine for alpha. Should be fixed for Beta". Recommended: count them on production with the PR's script first, and propose a repair only if real users have them.
- **Decision:** recommended counting before repairing.
- **Peter:** "ok, why not. But the number will be negligible."
- **Score:** hit
- **Source:** Loore voice review, nodes 201954 and 201959, 2026-11-13 (Fable 5.2)
- **Applies to:** #638, #672

### 2026-11-13 · X account ids on the prepared accounts

- **Kind:** release/ops
- **Situation:** the prepared accounts outside Loore lacked the X account ids by which sign-in with X finds a prepared account. An agent's run to add them from the Community Archive snapshot, with the mapping checked, was refused by the permission system, so the coordinating builder asked Peter.
- **Decision:** proposed adding the ids from the archive snapshot.
- **Peter:** "yes pls, go with this"
- **Score:** hit
- **Source:** Claude Code session 2026-11-13 (Fable 5.2)
- **Applies to:** #702

### 2026-11-13 · Train #680: the spoken refusal under the payments rule

- **Kind:** UX
- **Situation:** when the payments train was combined with the fixes train, three places changed by both were merged by hand. In one, the route that plays a spoken refusal (#675) took the payments rule that an account without a subscription gets no new speech, so such an account would hear no reason.
- **Decision:** the combined route applied the payments rule.
- **Peter:** "is this because TTS of the refusal would cost us money? If the AI reply is skipped and only the reason is spoken out, that seems good to me, actually"
- **Score:** miss. Each refusal clip is made once for the whole server and reused, about half a cent in all; #682 lets an account whose access ended fetch them.
- **Why it missed:** the payments rule was applied by its letter (no new speech) and not by its reason (cost), which these clips don't have.
- **Source:** Loore voice review, node 201941 answering node 201940, 2026-11-13; the merge was the train builder's (Opus 5.5)
- **Applies to:** #675, #680, #682

### 2026-11-13 · Train #680: the bookmark sync and the first payment

- **Kind:** cost
- **Situation:** as in the entry before, the other two places. The nightly bookmark sync: the payments train stops background jobs without a subscription, and the fixes train pauses them for accounts nobody used. The first payment: the free month lifts a usage block, and referrals grant their credit.
- **Decision:** the subscription check runs first, then the pause; at the first payment both happen, in that order.
- **Peter:** "good" · "good"
- **Score:** 2 × hit
- **Source:** Loore voice review, node 201941 answering node 201940, 2026-11-13; the merges were the train builder's (Opus 5.5)
- **Applies to:** #659, #661, #664, #680

### 2026-11-13 · Batch results at Anthropic: deleted after saving

- **Kind:** privacy
- **Situation:** #671 deletes OpenAI's batch files once Loore has saved the results. Its builder asked whether batches at Anthropic should be deleted the same way (Needs Peter 1, recommended yes).
- **Prediction:** yes, delete them (60 %).
- **Peter:** "they should, as a followup"
- **Score:** hit. Built as #695.
- **Source:** Loore voice review, node 201939 answering node 201912, 2026-11-13; the prediction was the #671 builder's, adopted by the coordinating builder (Opus 5.5)
- **Applies to:** #667, #671, #693, #695

### 2026-11-13 · Batch results at Anthropic left as built

- **Kind:** privacy
- **Situation:** as in the entry before. The train's summary node (201912) listed "Batch results at Anthropic are not deleted after saving; only OpenAI's files are" as a choice left as built, not as the open question it was.
- **Decision:** shipped the train without it and presented it as a choice left as built.
- **Peter:** "they should, as a followup"
- **Score:** miss
- **Why it missed:** a question whose recommended answer was yes reached Peter as a choice already settled the other way.
- **Source:** Loore voice review, node 201939 answering node 201912, 2026-11-13 (Fable 5.2)
- **Applies to:** #671, #679, #695

### 2026-11-13 · A customer deleted in Stripe: a message and a reset by hand

- **Kind:** reliability
- **Situation:** when the Stripe customer stored for an account no longer exists at Stripe, payment calls for that account fail. Peter asked whether creating a new customer automatically would expose Loore to risks. The builder then recommended no automatic new customer: a plain message to the person, an alert to Peter, and one command with which he clears the stored customer by hand.
- **Prediction:** accepts the manual route (70 %).
- **Peter:** "agreed"
- **Score:** hit. Filed as #718 and built as #723, merged in train #730.
- **Source:** Loore voice review, node 201958 answering node 201956, 2026-11-13 (Fable 5.2)
- **Applies to:** #718, #723, #730

### 2026-11-20 · #691: nothing on the Account page tells

- **Kind:** UX
- **Situation:** under X's rules for developers, an account that ever had a pre-fill through X's API keeps its profile, intentions, memory and other documents written from its writing at Chat for good (#691). Its Account page can still show Train. #691's builder left the display to Peter (Needs Peter 2) with nothing shown as the default, and the train's node (201963) listed it as a choice left as built.
- **Decision:** nothing on screen tells the person.
- **Peter:** in the terminal: such an account's page shows Chat, with Train disabled and a hover explanation that the pre-fill through X's API rules out training; for after the Beta (#710).
- **Score:** miss
- **Why it missed:** the gap between what the screen says and what Loore does was left as a question of display. Under "Problems show", the page should not say Train where Loore will not train.
- **Source:** Claude Code session 2026-11-20, on node 201963; the default was #691's builder's (Opus 5.5)
- **Applies to:** #689, #691, #710

### 2026-11-20 · #701: a mail scanner opening the welcome link

- **Kind:** privacy
- **Situation:** a prepared account that nobody signs in to is deleted 90 days after it was prepared, and any sign of a person keeps it for good. A mail scanner that opens the welcome link records a sign-in. #701 accepted this because it errs towards keeping an account, and node 201963 listed it as a choice left as built.
- **Decision:** a welcome link opened by a scanner makes the account count as used.
- **Peter:** in the terminal: file it as an issue for after the Beta (#711).
- **Score:** miss
- **Why it missed:** keeping an account longer was taken as the safe side. For an account prepared without the person's agreement, the safe side is the 90 days the privacy page promises.
- **Source:** Claude Code session 2026-11-20, on node 201963; the choice was #701's builder's (Opus 5.5)
- **Applies to:** #685, #701, #711

### 2026-11-20 · #690: the pre-fill reads every account through the new interface

- **Kind:** reliability
- **Situation:** before #690, large accounts were pre-filled from the Community Archive's daily export, chosen by the old interface's exact count. The new interface has no count, so #690 reads every account through it with a key set, 200 posts a request and at most 60 requests a minute. Node 201963 listed it as a choice left as built.
- **Decision:** with a key, every account is read through the new interface.
- **Peter:** in the terminal: the latest export first, then the new interface newest first, stopping at the first full page of posts already pre-filled (#712).
- **Score:** miss
- **Why it missed:** the missing count was taken as a reason to drop the export, where the export could still do most of the work and the interface read only what it lacks.
- **Source:** Claude Code session 2026-11-20, on node 201963; the choice was #690's builder's (Opus 5.5)
- **Applies to:** #688, #690, #712

### 2026-11-20 · #700: alpha-era accounts marked as spam

- **Kind:** product scope
- **Situation:** with payments on, #700 lets in every alpha-era account that was never approved at its next visit, to the trial step (Needs Peter 1, recommended as built); accounts Peter deactivated count as blocked. Some never-approved accounts were marked as spam by the admin, a flag that only hides them in the Users table.
- **Decision:** every never-approved alpha-era account that is not blocked is let in.
- **Peter:** in the terminal: an account marked as spam is never let in automatically; needed before payments go on (#713).
- **Score:** miss
- **Why it missed:** deactivation was read as Peter's judgement on an account, and the spam flag, which records the same kind of judgement, was not looked at.
- **Source:** Claude Code session 2026-11-20, on node 201963; the choice was #700's builder's (Opus 5.5)
- **Applies to:** #700, #713

### 2026-11-20 · #700: blocking a subscriber

- **Kind:** cost
- **Situation:** #700's Needs Peter 2: blocking a paying subscriber cancels and refunds nothing; the person can cancel and download their data. Recommended: a follow-up after the Beta in which the Block dialog asks whether to cancel now and refund the unused part, with nothing pre-selected; until then Peter cancels by hand in Stripe. The default: as built.
- **Prediction:** agrees with a follow-up (55 %: after the Beta 35 %, for the Beta 20 %); blocking always cancels and refunds (30 %); leave it as it is (15 %).
- **Peter:** ticked "Blocking a subscriber cancels and refunds nothing" on node 201963 and merged the train, without asking for the follow-up.
- **Score:** miss: the 15 % option.
- **Why it missed:** a follow-up was weighed for an action only Peter takes, rarely, and can finish in Stripe himself.
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #700

### 2026-11-20 · #700: an invited person who signs in by email

- **Kind:** UX
- **Situation:** a prepared account is found only through sign-in with X, so an invited person who signs in with an email link gets a second, empty account and may start the trial there. #700 left it to the invitation's wording ("sign in with X") and recommended a follow-up that adds one line to the subscribe page.
- **Decision:** left as built, with a one-line follow-up recommended.
- **Peter:** in the terminal: an issue needed for the Beta (#714): the line on the subscribe page, Connect X leading to the prepared account, and a way for the prepared account to still get its trial.
- **Score:** partial. The line was proposed; he wanted the whole path fixed, and before the Beta.
- **Why it missed:** the case was judged by how often it would happen. For an invited person it is the first thing they meet, and the Beta's invitations are where it happens.
- **Source:** Claude Code session 2026-11-20, on node 201963; the choice was #700's builder's (Opus 5.5)
- **Applies to:** #700, #702, #714

### 2026-11-20 · #700: an email per sign-up

- **Kind:** UX
- **Situation:** with payments on there is no approval step, and #700 stops the admin's "New signup" email; new accounts are marked "new" in the Users tab for a week. Asked on 2026-11-20 with a recommendation to keep a notice during the Beta: a daily summary, or the per-signup email as information.
- **Prediction:** keeps a per-signup email (45 %); a daily summary (25 %); as built (30 %).
- **Peter:** in the terminal: keep the per-signup information email, with a checkbox in the admin dashboard, on by default (#715).
- **Score:** hit
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #700, #715

### 2026-11-20 · #700: no email per sign-up while payments are on

- **Kind:** UX
- **Situation:** as in the entry before.
- **Decision:** no email per sign-up while payments are on, since without approval it asks for nothing.
- **Peter:** in the terminal: keep it as information, with a checkbox, on by default (#715).
- **Score:** miss
- **Why it missed:** the email was taken as part of approval. For Peter it is also how he learns that someone arrived, which matters during the Beta.
- **Source:** Claude Code session 2026-11-20; the decision was the coordinating builder's of 2026-11-13 (Fable 5.2)
- **Applies to:** #700, #715

### 2026-11-20 · #687: a No keeps what the pre-fill made

- **Kind:** privacy
- **Situation:** #687's Needs Peter 1: after a pre-fill, a No to "Start from your tweets" keeps the imported tweets as private entries and keeps the profile and intentions in use until the person edits them. Options: keep everything (recommended, the default); delete the tweets; also clear the profile and intentions; ask in a dialog on the No.
- **Prediction:** keep as built (60 %); delete the tweets (15 %); delete all three (10 %); a dialog (15 %).
- **Peter:** ticked the line on node 201963 and merged the train.
- **Score:** hit
- **Source:** Claude Code session 2026-11-20; the prediction was written on 2026-11-13 (Fable 5.2)
- **Applies to:** #662, #687

### 2026-11-20 · #687: a loaded package stays private for the choice of profile models

- **Kind:** provider
- **Situation:** #687's Needs Peter 2: an account loaded from a prepared package that nobody has signed in to could count as public-only under #589, so that its profile builds may use either provider's models, as for accounts pre-filled through the admin routes. The default keeps it private for that choice, as on main.
- **Prediction:** keep the default (55 %); public-only like an admin pre-fill (35 %); other (10 %).
- **Peter:** asked what it meant; after the explanation he ticked the line on node 201963 and merged the train.
- **Score:** hit
- **Source:** Claude Code session 2026-11-20; the prediction was written on 2026-11-13 (Fable 5.2)
- **Applies to:** #589, #687, #702

### 2026-11-20 · Train #708: the choices left as built: ask or decide

- **Kind:** escalation
- **Situation:** node 201963 listed 25 choices left as built in the thirteen PRs of train #708 for Peter to object to, and some were asked again in the terminal with a recommendation.
- **Decision:** asked Peter instead of deciding.
- **Peter:** six of his answers changed the plan (#710 to #715).
- **Score:** hit
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #708, #710, #711, #712, #713, #714, #715

### 2026-11-20 · The list of what comes before the Beta, said not to exist

- **Kind:** process
- **Situation:** Peter asked for the list of steps before the Beta release. The builder answered that no such list existed, after a narrow search.
- **Decision:** reported that there was no list.
- **Peter:** "pls search better, there should be one"
- **Score:** miss. The steps existed in several places: the go-live sections of the payments PRs and an earlier planning node. They are now one list in Loore.
- **Why it missed:** the same shape as "Whom to invite: 'the archive library is missing'" (2026-11-12): a claim that something does not exist, after a search too narrow to show it.
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** the Beta release
- **Rule:** candidate: before telling Peter that something does not exist or can't be done, look for how the project did it before

### 2026-11-20 · The list before the Beta held issues and pull requests

- **Kind:** process
- **Situation:** once the steps before the Beta were collected into one list in Loore, the list held Peter's own steps together with code work still owed: issues and pull requests.
- **Decision:** kept the owed code work in the list, next to his steps.
- **Peter:** "the list shouldn't contain issues or PRs, these should go into the triage board. This list is for steps that I personally need to do, usually originated from merged PRs" · "Also things that shouldn't become public and are not a good fit for the triage board."
- **Score:** miss
- **Why it missed:** the list was built as everything that stands between now and the Beta. Peter keeps his own hands-on steps apart from code work, which already has its place on the board.
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** the Beta release
- **Rule:** candidate: the list before a release holds only the owner's own steps; code work goes to the issue board

### 2026-11-20 · The list before the Beta: a node, with one node of commands for all items

- **Kind:** process
- **Situation:** as in the entry before. The list was a Loore node, and the commands for all of its items were in one child node, a section per item.
- **Decision:** a node for the list and one shared node for the commands.
- **Peter:** in the terminal: the list moves into a Loore artifact, which keeps a list that changes over several sessions in one place, with its versions and ticks; an item that needs steps links to its own steps node.
- **Score:** 2 × miss
- **Why it missed:** the list was treated like a message, which is what a node is for. A list Peter returns to over weeks needs one fixed place, and an item's steps are easiest to follow from the item itself.
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** the Beta release; the summary nodes of merge trains
- **Rule:** candidate: a standing list lives in an artifact; each checklist item links to its own steps node

### 2026-11-20 · A test that depended on the date

- **Kind:** testing
- **Situation:** the deploy after #716 stopped at one failing backend test, so the payments train (#680) and train #708 had not reached production. The test checked how the archive's old interface matches handles and expected "not found" for an unknown handle. Since that interface's retirement date (2026-11-19), the code raises an error for its empty answer when no key is set, as #690 meant it to. Peter asked whether changing the test was the proper fix.
- **Decision:** fixed the test, not the code: it moves the retirement date into the future (#720). The follow-up #721 removes the keyless path once the key works on production.
- **Peter:** in the terminal: agreed, after asking whether this was the proper fix.
- **Score:** hit
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #690, #720, #721

### 2026-11-20 · The TestFlight build after the train

- **Kind:** release/ops
- **Situation:** the iPhone changes of the trains merged on 20 November reach phones only with a new TestFlight build.
- **Decision:** recommended making the build after the day's train (#730).
- **Peter:** in the terminal: agreed.
- **Score:** hit
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #730

### 2026-11-20 · A thread's privacy change also reaches imported entries below it

- **Kind:** privacy
- **Situation:** since #699 an import is always private. Changing the privacy of a thread's top entry also changes the entries below it, imported ones included, so a person can make imported entries public that way. The builder proposed filing this as an issue against #699.
- **Decision:** proposed an issue to keep imported entries out of that change.
- **Peter:** in the terminal: this is fine; nothing to file.
- **Score:** miss
- **Why it missed:** "imports are always private" was read as a rule about imported entries for good. It is about the import itself; a later choice of the person's applies to imported entries as to any other.
- **Source:** Claude Code session 2026-11-20 (Opus 5.5)
- **Applies to:** #699
- **Rule:** candidate: "imports are always private" covers the import; the person's later choices apply to imported entries like to any other

### 2026-11-20 · The purpose statement: the wording

- **Kind:** user-facing text
- **Situation:** Peter wants a short statement of Loore's purpose in the legal pages, one that users can hold Loore to. The builder drafted it in node 201982: what Loore is for, five things it will not do, and what to do if it falls short. It also asked whether the statement is the first section of the Terms (recommended) or a separate page.
- **Prediction:** he changes the wording (70 %; accepts it as it is, 25 %); the first section of the Terms (65 %; a separate page, 25 %).
- **Peter:** "I like the purpose statement." · "Maybe what's missing is exactly the risk I mentioned - that every tool brings something and takes something." · "I think this risk is fair to be mentioned there and possibly with our intention to help the user strike the right trade-off."
- **Score:** hit. He added a paragraph on the trade-off. The placement got no answer, and the default, the first section of the Terms, was applied.
- **Source:** Loore, node 201984 answering node 201982, 2026-11-20 (Opus 5.5)
- **Applies to:** #660

### 2026-11-20 · The purpose statement: the paragraph on what it costs

- **Kind:** user-facing text
- **Situation:** the builder wrote the added paragraph, "What it costs you" (node 201985), and recommended it as drafted.
- **Prediction:** accepts it (60 %); rewords it (35 %).
- **Peter:** "I like the new paragraph in spirit, but the wording feels repetitive. Could you try another wording? Or just make it shorter without the perceived repetition"
- **Score:** miss
- **Why it missed:** the draft said the same thing three times (in general, for Loore, and as a consequence), and it was not read for repetition before it was sent.
- **Source:** Loore, node 201986 answering node 201985, 2026-11-20 (Opus 5.5)
- **Applies to:** #660

### 2026-11-20 · The purpose statement: two shorter versions

- **Kind:** user-facing text
- **Situation:** two shorter versions of the paragraph, A (four sentences) and B (three), with A recommended (node 201987).
- **Prediction:** A (55 %); B (25 %); his own wording (20 %).
- **Peter:** "Yes, let's go with A"
- **Score:** hit
- **Source:** Loore, node 201988 answering node 201987, 2026-11-20 (Opus 5.5)
- **Applies to:** #660

### 2026-11-20 · The purpose statement: "It asks before it answers"

- **Kind:** product scope
- **Situation:** each line of the statement was checked against the code and the prompts. No reply prompt asks before it answers, as the line "It asks before it answers" says. Recommended: change the three reply prompts (Reflect, Voice, the agentic reply) in a pull request for Peter to try, and keep the line.
- **Prediction:** he wants the prompt change (65 %); softens the text instead (25 %).
- **Peter:** "actually, upon reflection I'd prefer changing the wording of the purpose. What I think should go there was something more like A good question is preferred to a good answer, but that's more directional than what a purpose should probably be like" · "when it comes to code the fully socratic approach would be a big UX change. I have it as a design direction on my mind and that's enough for Beta"
- **Score:** miss
- **Why it missed:** Peter had described Loore as Socratic, and that was taken as a wish to make every reply work that way now. Before the Beta he prefers a statement that says what is true and names the direction over a change to how every reply feels.
- **Source:** Loore, node 201990 answering node 201989, 2026-11-20 (Opus 5.5)
- **Applies to:** #660
- **Rule:** candidate: where a written promise says more than the product does, correct the words and name the direction; change the product only when Peter asks for it

### 2026-11-20 · The purpose statement: "it points you toward other people"

- **Kind:** product scope
- **Situation:** as in the entry before. Only Glean's prompt points a person toward other people. Recommended: one line in the reply prompts, in the same pull request.
- **Prediction:** the prompt line (60 %); softens the text (30 %).
- **Peter:** "yes, this is a stretch." · "what I had on my mind was mainly the intention markets - it's about connecting people with shared purpose / complementary intentions"
- **Score:** miss
- **Why it missed:** as in the entry before, and the line was read as being about replies, where Peter meant the Intention Market.
- **Source:** Loore, node 201990 answering node 201989, 2026-11-20 (Opus 5.5)
- **Applies to:** #660, #449

### 2026-11-20 · The purpose statement: what a person has agreed to

- **Kind:** user-facing text
- **Situation:** the line "It will not use what you write for anything you have not agreed to" sounds as if Loore uses nothing before a person agrees, while the Beta prepares accounts from public posts before that. Recommended: "It will not use what you write in Loore for anything you have not agreed to", with a pointer to the privacy page.
- **Prediction:** accepts it (70 %).
- **Peter:** "yeah, that's better"
- **Score:** hit
- **Source:** Loore, node 201990 answering node 201989, 2026-11-20 (Opus 5.5)
- **Applies to:** #660

### 2026-11-20 · The purpose statement: "engagement" in the admin's Activity tab

- **Kind:** user-facing text
- **Situation:** next to the line "Time spent in Loore is not something we measure success by", the admin's Activity tab was described as headed "per-user engagement", with counts of active days and of returns. Recommended: keep the counts, rename the heading to "activity", and keep the line.
- **Prediction:** keep the counts and rename the heading (75 %).
- **Peter:** "I don't see anything like that on the admin Activity tab. If it's hidden somewhere, do rename it to Activity"
- **Score:** hit. The word is renamed wherever it is.
- **Source:** Loore, node 201990 answering node 201989, 2026-11-20 (Opus 5.5)
- **Applies to:** #660

### 2026-11-21 · #694: the length of a recording

- **Kind:** reliability
- **Situation:** #694 bounded recordings and audio uploads on the server: one recording turned into text up to six hours, its audio taken up to about twelve hours or about 1 GB, and an uploaded file turned into text up to eight hours (Needs Peter 1, recommended and the default). Node 201992 listed the values.
- **Decision:** six hours turned into text, about twelve hours or 1 GB of audio, eight hours of a file.
- **Peter:** in the terminal: two hours turned into text, four hours of audio, an uploaded file's first four hours; "1 GB is too much"; the byte bound left to the builder; in train #730, not as a follow-up. The mechanism: "ok".
- **Score:** miss, on the values. The mechanism was accepted. The builder set the byte bound from four hours at the highest audio rate allowed for: about 346 MB.
- **Why it missed:** the bounds were set by what no recording had reached yet, not by how much one entry should be turned into text and stored.
- **Source:** Claude Code session 2026-11-21, on node 201992; the values were #694's builder's (Opus 5.5)
- **Applies to:** #694, #730

### 2026-11-21 · #702: a late merge replaces the profile without a notice

- **Kind:** UX
- **Situation:** when a prepared account is loaded, one final profile merge runs. If it takes longer than three minutes, the person is let in with the loaded profile, and the merged one replaces it later (#702, Needs Peter 3, as built). Node 201992 listed it as a choice left as built.
- **Decision:** the merged profile replaces the loaded one with no notice on screen.
- **Peter:** "could we notify them as with the usual new profile version"
- **Score:** miss. Filed as #731 (PR #741).
- **Why it missed:** the merged profile was seen as the same profile, only better, so there was nothing to tell. For the person it is a new version of what they just read, and Loore tells them about every other new version.
- **Source:** Claude Code session 2026-11-21, on node 201992; the choice was #702's builder's (Opus 5.5)
- **Applies to:** #702, #731, #741

### 2026-11-21 · #702: search data for accounts nobody claims

- **Kind:** process
- **Situation:** #702's Needs Peter 2, a cost note: loaded tweets get their search data later from the existing job, about half a cent and about eight hours per 10,000 tweets. Node 201992 said this happens "also for accounts nobody claims".
- **Decision:** described the job as running for every loaded account.
- **Peter:** in the terminal: search data only for accounts someone claims, as a follow-up.
- **Score:** miss. With payments on, an account nobody claims already gets no search data, so nothing was filed; the node's line was broader than what Loore does.
- **Why it missed:** the line was written without checking which accounts the job reaches once payments are on.
- **Source:** Claude Code session 2026-11-21, on node 201992 (Opus 5.5)
- **Applies to:** #702

### 2026-11-21 · #702: an account held as spam that says Yes

- **Kind:** cost
- **Situation:** with payments on, an account marked as spam that was never approved is held (#725). If it signs in with X and answers Yes to "Start from your tweets", #702 still loads its prepared material and runs the one final merge, about 10 cents, and the account is not let in. Node 201993 listed it among the smaller points left as built.
- **Decision:** left as built.
- **Peter:** "pls fix this as a followup after this train, but before Beta"
- **Score:** miss. Filed as #732 (PR #740).
- **Why it missed:** two pull requests of the same train met in a rare case, and the sum was small. Peter does not spend on an account he has judged as spam, however little.
- **Source:** Claude Code session 2026-11-21, on node 201993 (Opus 5.5)
- **Applies to:** #702, #725, #732, #740

### 2026-11-21 · #726: a Glean on Haiku over its price step

- **Kind:** cost
- **Situation:** #726 gives every Glean model one budget: the thread limit less 2 %. Haiku 5.5 bills at a higher rate above 100,000 input tokens, so a Glean on Haiku can cross that step, as before #726. #726 left it to Peter ("Keeping Haiku under 100k trades tweets for cost"), and node 201993 listed it as a smaller point left as built.
- **Decision:** left as built.
- **Peter:** "pls fix as a followup"
- **Score:** miss. Filed as #733 (PR #743).
- **Why it missed:** #726 kept the default Glean model under its price step, and Haiku's step was left as it was before. Peter wanted the same care for every model.
- **Source:** Claude Code session 2026-11-21, on node 201993; the choice was #726's builder's (Opus 5.5)
- **Applies to:** #726, #733, #743

### 2026-11-21 · iPhone Voice: the four-hour stop shown for ten seconds

- **Kind:** UX
- **Situation:** at the four-hour bound set on 21 November, the recording stops and the entry is made. In the iPhone's Voice mode the message shows for ten seconds, without a sound or a notification, and the one-time "longer than two hours" message is not shown there. Node 201992 listed it as left as built.
- **Decision:** left as built.
- **Peter:** "it should stay there until the user sees it and dismisses; it should also make the sound"
- **Score:** miss. Filed as #736 (PR #738).
- **Why it missed:** the rarity of the case was weighed, not the person in it. Voice mode is used hands-free with the screen off, so a message that disappears is not seen.
- **Source:** Claude Code session 2026-11-21, on node 201992; the choice was made with the limits change (Fable 5.2)
- **Applies to:** #730, #736, #738

### 2026-11-21 · #728: "Did someone prepare a Loore account for you?"

- **Kind:** user-facing text
- **Situation:** #728 lets an invited person who signed in by email open the account prepared for them with Sign in with X. The subscribe page asks "Did someone prepare a Loore account for you?" above the button.
- **Decision:** wrote that line.
- **Peter:** "sounds weird"
- **Score:** miss. The new wording waits for Peter's design of the first experience; the sign-in cases are recorded on #147. #728's line on node 201992 stays unticked.
- **Why it missed:** the line names what Loore did (someone prepared an account) instead of what the person knows: that they were invited. The pattern "User-facing text written by the builder gets corrected".
- **Source:** Claude Code session 2026-11-21; the line was #728's builder's (Opus 5.5)
- **Applies to:** #147, #714, #728

### 2026-11-21 · #725: an account approved by hand and marked as spam

- **Kind:** product scope
- **Situation:** #725's Needs Peter: with payments on, an account Peter approved by hand during the alpha and later marked as spam keeps working (it still needs a subscription), because nothing records which came first and the issue keeps Activate by hand above the mark. Recommended: as built, and Block whatever a count turns up.
- **Prediction:** as built (65 %); the mark also holds accounts approved by hand (30 %); other (5 %).
- **Peter:** ticked the line on node 201992 and merged the train.
- **Score:** hit
- **Source:** Claude Code session 2026-11-21; the prediction was #725's builder's, adopted by the coordinating builder on 2026-11-20 (Opus 5.5)
- **Applies to:** #713, #725, #730

### 2026-11-21 · #726: how much a Glean reads

- **Kind:** cost
- **Situation:** #726's Needs Peter: a Glean stays under the thread limit less 2 %, 245,000 tokens, about 6,400 tweets and about 5 cents (built and recommended). The other way exempts Glean from the thread limit and keeps it under its default model's price step less 2 %: about 600 more tweets, at twice the price if the count is off by more than 2 %.
- **Prediction:** as built (75 %); the other way (20 %).
- **Peter:** asked what "the other way" meant, then ticked the line on node 201992 and merged the train.
- **Score:** hit
- **Source:** Claude Code session 2026-11-21; the prediction was written on 2026-11-20 (Opus 5.5)
- **Applies to:** #717, #726, #730

### 2026-11-21 · Train #730: the choices left as built: ask or decide

- **Kind:** escalation
- **Situation:** node 201992 and its child node 201993 listed the choices left as built in the twelve pull requests of train #730, for Peter to object to.
- **Decision:** asked Peter instead of deciding.
- **Peter:** five of his answers changed the plan: the recording lengths, #731, #732, #733 and #736. Two lines stay open for the following week.
- **Score:** hit
- **Source:** Claude Code session 2026-11-21 (Opus 5.5)
- **Applies to:** #730, #731, #732, #733, #736

### 2026-11-21 · The security fixes on local branches, not draft pull requests

- **Kind:** process
- **Situation:** for the rest of the week's limit Peter proposed, among other work, a deep security review with its fixes as draft pull requests. Draft pull requests and pushed branches are public in this repository. Proposed instead: the fixes stay on local branches that are not pushed, the findings go into a private Loore node, and after his review they go to GitHub as one train with neutral wording.
- **Prediction:** agrees (85 %).
- **Peter:** agreed, in the terminal (his words are not recorded).
- **Score:** hit. The fixes stayed local until the security train #794.
- **Source:** Claude Code session 2026-11-21 (Opus 5.5)
- **Applies to:** #794

### 2026-11-21 · The weekend's work: Beta issues and the security review side by side

- **Kind:** process
- **Situation:** as in the entry before. Peter listed three pieces of work: the Beta issues with a merge train, the security review, and the Android app if both were done. Proposed: the first two in parallel, Android only with what is left, and there a design document and the project's foundation rather than a whole app.
- **Prediction:** agrees with the two in parallel and Android last (80 %).
- **Peter:** agreed; Android lowest, whatever fits after the first two.
- **Score:** hit. The Android work became a design document (#749).
- **Source:** Claude Code session 2026-11-21 (Opus 5.5)
- **Applies to:** #745, #749, #794

### 2026-11-21 · The security review: local tests, staging only when needed

- **Kind:** testing
- **Situation:** as in the entry before. The review's findings were to be confirmed by tests. Stated as the default: confirm them on the builder's machine, and probe staging only when a finding cannot be confirmed there.
- **Prediction:** local is fine, staging when needed (60 %).
- **Peter:** agreed: no probing of production; staging only if a finding cannot be confirmed locally.
- **Score:** hit
- **Source:** Claude Code session 2026-11-21 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · #765: unsent audio of an account scheduled for deletion

- **Kind:** data safety
- **Situation:** #765 keeps recorded audio that has not reached the server when the server signs the phone out. For an account scheduled for deletion, node 201999 recommended that the phone keep such audio until the 30 days end or the person restores the account.
- **Prediction:** yes (65 %).
- **Peter:** "yes"
- **Score:** hit. Filed as #777 and built as #781.
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #765, #777, #781

### 2026-11-23 · #750: a toast beside the "REPLIES PAUSED" banner

- **Kind:** UX
- **Situation:** from #750: on the iPhone's thread page, an account without a subscription sees the "REPLIES PAUSED" banner and a toast with the same sentence; the web shows the banner alone. Recommended removing the toast in a follow-up; without an answer it stayed.
- **Prediction:** the toast goes (75 %).
- **Peter:** "yes as a followup before Beta" · "I'd like to see the banner when we get into the initial experience design"
- **Score:** hit. Filed as #776 and built as #779. The timing, before the Beta, was not part of the prediction.
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #750, #776, #779

### 2026-11-23 · #743: a Glean on Haiku under its price step

- **Kind:** cost
- **Situation:** #743 keeps a Glean on Haiku under Haiku's price step: it costs under one cent instead of 7 to 9 cents, and reads about 590 tweets instead of about 2,000. Recommended merging it.
- **Prediction:** merge it now, with a calibration of Anthropic Gleans next (60 %); leave Haiku as on main (25 %).
- **Peter:** "yes merge it, 590 tweets is alright. That's the price the user pays for keeping everything with Anthropic"
- **Score:** hit. The calibration got no answer.
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #733, #743, #787

### 2026-11-23 · #741: a late merge whose worker stops

- **Kind:** UX
- **Situation:** #741 shows the usual "profile updated" notice when the final merge of a prepared account finishes after the person was let in. Left as built on node 201999: if the worker stops in the middle of a late merge, the screen shows "Integrating profile versions" for up to 65 minutes and then nothing, and a version that a later attempt saves arrives without a notice.
- **Decision:** left as built.
- **Peter:** "it should make a notice" · "but it's ok after Beta"
- **Score:** partial. It may wait until after the Beta; the notice is filed as #778.
- **Why it missed:** the stopped worker was treated as too rare to need its own notice. For Peter every new version of the profile gets the notice, however it arrives.
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23; the choice was #741's builder's (Opus 5.5)
- **Applies to:** #731, #741, #778

### 2026-11-23 · A line on train #745's node without the current state

- **Kind:** process
- **Situation:** node 201999 described #740 as: "The fix covers a Yes given before the mark, the admin's "Make ready" and the automatic retry."
- **Decision:** wrote the line as a list of what the fix covers, without saying what happens today.
- **Peter:** "I don't understand this. What's the current state and what this train changes?"
- **Score:** miss
- **Why it missed:** the line assumed the reader still had the issue in mind. A line read days later needs the state before the change and what the change does.
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23 (Opus 5.5)
- **Applies to:** #740, #745
- **Rule:** candidate: a line about a change says what happens today and what changes

### 2026-11-23 · Trials of accounts not prepared in advance: the two numbers

- **Kind:** cost
- **Situation:** Peter asked for a daily limit on trials started by accounts not prepared from the Community Archive, in two levels: above a first number an email to him, above a higher one new accounts wait on the waiting list, as in the Alpha. Node 202015 proposed both numbers.
- **Prediction:** accepts both, or lowers the second (60 %); names quite different numbers (40 %).
- **Peter:** on the email level: "should be 10", twice the proposed number · on the waiting list: "good"
- **Score:** miss
- **Why it missed:** the prediction allowed only for a stricter limit. Peter raised the email level; he already gets an email for every sign-up and wants this one only when the count is clearly unusual.
- **Source:** Loore, node 202016 answering node 202015, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · "Built" for two changes not yet decided

- **Kind:** process
- **Situation:** node 202015 listed two changes Peter had not answered, a blocked or spam-held account leaving the public site and other people's replies no longer read as the person's own writing, as "Both are built, and I recommend yes for both". The node before had said that without an answer both stay as they are.
- **Decision:** called the two changes "built" without saying in the same sentence that they existed only as branches on the builder's machine.
- **Peter:** "before you said "If you say nothing, it stays visible.", not you say spam accounts are hidden as built. Which is the case?" · "same as the previous item: you said "If you say nothing, it stays." now you say it's changed"
- **Score:** miss
- **Why it missed:** "built" meant written in advance; Peter read it as in place.
- **Source:** Loore, node 202016 answering node 202015, 2026-11-23 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: a change not yet decided is never called "built" without saying in the same sentence that it is not merged or deployed

### 2026-11-23 · A blocked or spam-held account on the public site

- **Kind:** product scope
- **Situation:** the security review of 21 November proposed that the public writing of a blocked or spam-held account leave the public site while the block or hold lasts, with nothing deleted. Recommended yes, and asked again in node 202017.
- **Prediction:** yes (80 %).
- **Peter:** in the terminal: no; it stays on the public site, as on production.
- **Score:** miss
- **Why it missed:** the prediction followed the builder's own recommendation from the security review. Peter's answer keeps a block or hold to the account itself; what it published stays public.
- **Source:** Claude Code session 2026-11-23, after node 202017 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · Other people's replies in a person's profile builds

- **Kind:** product scope
- **Situation:** when a person's profile, summary and intentions are built, other people's replies under the person's entries are read as the person's own writing. The security review proposed leaving other authors out. Recommended yes, and asked again in node 202017.
- **Prediction:** yes (75 %).
- **Peter:** in the terminal: no; they are still read, as on production.
- **Score:** miss
- **Why it missed:** as in the entry before, the prediction followed the recommendation. Peter keeps the profile builds as they are.
- **Source:** Claude Code session 2026-11-23, after node 202017 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · The address on a prepared account at the first X sign-in

- **Kind:** product scope
- **Situation:** the review proposed dropping an email address that the admin set on a prepared account when the person's first sign-in is with X. Peter asked whether Loore ever sets one. It does, with "Activate and welcome", and dropping it would give the person a second, empty account if they later asked for an email link. Recommended leaving it as on production.
- **Prediction:** agrees (90 %).
- **Peter:** "leave as it is now on prod"
- **Score:** hit
- **Source:** Loore, node 202018 answering node 202015, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · The start check: production and local told apart by FLASK_ENV

- **Kind:** release/ops
- **Situation:** Peter agreed that the server should start only with its secret key and a stated choice about encryption, and asked how the check tells production from his local Loore, which runs without encryption on purpose. The check skipped environments whose FLASK_ENV is "development" or "testing", and the line `ENCRYPTION_DISABLED=true` was a second way to run without encryption.
- **Decision:** tied the check to FLASK_ENV.
- **Peter:** on `ENCRYPTION_DISABLED=true`: "this should be the only case when encryption is turned off. I wouldn't tie it to FLASK_ENV"
- **Score:** miss
- **Why it missed:** the setting the app already used for environments was reused. For Peter, running without encryption is a choice stated on its own, the same in every environment.
- **Source:** Loore, node 202018 answering node 202015, 2026-11-23; the design was the start check's builder's (Fable 5.2)
- **Applies to:** #794
- **Rule:** candidate: `ENCRYPTION_DISABLED=true` is the only switch that turns encryption off

### 2026-11-23 · The start check: the key name and ENCRYPTION_DISABLED both set

- **Kind:** release/ops
- **Situation:** with Peter's rule built, the reviewer recommended that the app refuse to start when both the key name and `ENCRYPTION_DISABLED=true` are set, so that an instance meant to run without encryption does not start encrypting. Progress node 202020 offered this as the default: "If you say nothing, it stays refused".
- **Decision:** offered the reviewer's stricter variant as the default.
- **Peter:** "I said ENCRYPTION_DISABLED=true should be the only switch that can turn off encryption" · "by key name you mean if GCP_KMS_KEY_NAME is set? That shouldn't matter if encryption is disabled, that should still allow the start" · "when it shouldn't start is when encryption is not turned off and there is no key"
- **Score:** miss
- **Why it missed:** his rule had been recorded that morning, and a different default was still offered beside it.
- **Source:** Loore, node 202025 on node 202020, 2026-11-23 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: when Peter has stated a rule, the builder builds that rule and names a risk in one sentence, instead of offering a different default

### 2026-11-23 · GPT-6.2 Astra: the OpenAI chat default

- **Kind:** provider
- **Situation:** #775 adds GPT-6.2 Astra. Its question: the defaults stay for now, with the OpenAI chat default on GPT-6 Astra and the background jobs and Glean on their models (recommended, and the default).
- **Prediction:** keeps them for now (65 %); moves the OpenAI chat default to GPT-6.2 Astra at once (30 %).
- **Peter:** "Astra 6.2 should become the new OpenAI chat default"
- **Score:** miss
- **Why it missed:** a new model was treated as one to try before it becomes a default. For Peter a new frontier model at a lower price, from a provider Loore uses, becomes that provider's default.
- **Source:** Loore, node 202025 on node 202020, 2026-11-23; the prediction was written before the question reached Peter (Opus 5.5)
- **Applies to:** #775
- **Rule:** candidate: a new frontier model from a provider Loore uses becomes that provider's default and is announced

### 2026-11-23 · GPT-6.2 Astra: a "What's new" entry

- **Kind:** user-facing text
- **Situation:** as in the entry before. The default was no "What's new" entry, as for GPT-6 Astra and Fable 5.2; a draft was in the pull request.
- **Prediction:** no entry (60 %); an entry with the draft or his wording (40 %).
- **Peter:** "and there should be a What's new entry for it"
- **Score:** miss
- **Why it missed:** the earlier models without an entry were taken as the rule. They were added beside a default; this one became the default.
- **Source:** Loore, node 202025 on node 202020, 2026-11-23; the prediction was written before the question reached Peter (Opus 5.5)
- **Applies to:** #775

### 2026-11-23 · The waiting page's text

- **Kind:** user-facing text
- **Situation:** with trials limited, new accounts from outside can reach the waiting page, which said "Loore Alpha". Progress node 202020 listed it with the default that the text stays.
- **Decision:** kept the text as the default; no prediction was written.
- **Peter:** on progress node 202020: the page says "Loore Beta", with an opening date he named for now.
- **Score:** miss
- **Why it missed:** the page was seen as Alpha text that changes when the Beta launches. The people who reach it from now on arrive for the Beta.
- **Source:** Loore, progress node 202020, 2026-11-23 (Opus 5.5)
- **Applies to:** #780

### 2026-11-23 · The prompt text on one's own public thread

- **Kind:** privacy
- **Situation:** node 202024: in a person's own public thread, a public message makes its Text-mode prompt entry public, so the prompt text shows on the public page. Recommended keeping it for the Beta; without an answer it stayed.
- **Prediction:** it stays for the Beta (60 %).
- **Peter:** "why should a public message make its prompt public? No, unless the user chooses to make it public"
- **Score:** miss
- **Why it missed:** the prompt was seen as part of the thread the person had made public. For Peter the prompt is the person's own material, public only by their own choice.
- **Source:** Loore, node 202027 answering node 202024, 2026-11-23 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: a prompt is never made Public automatically

### 2026-11-23 · The clipper token on the iPhone's clipboard

- **Kind:** privacy
- **Situation:** node 202024 recommended that a clipper token copied on the iPhone leave the clipboard after a few minutes; without an answer it was not built.
- **Prediction:** yes (55 %).
- **Peter:** "yes"
- **Score:** hit. Built with five minutes; it reaches phones with the next TestFlight build.
- **Source:** Loore, node 202027 answering node 202024, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · Search data for accounts that never answered the provider question

- **Kind:** privacy
- **Situation:** with #794, an account that keeps to Anthropic gets no search data computed by OpenAI. An Anthropic account that never answered the question about one provider still gets it; covering those too would turn search off for most accounts. Recommended leaving it; without an answer it stayed.
- **Prediction:** leaves it (70 %).
- **Peter:** ticked the line on node 202024 without a reply, so the default applies.
- **Score:** hit
- **Source:** Loore, node 202024, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · Search data already stored for accounts that keep to Anthropic

- **Kind:** privacy
- **Situation:** as in the entry before: the search data that OpenAI computed for such accounts before the change. Recommended deleting it with a script Peter runs; without an answer it is kept.
- **Prediction:** deletes it (60 %).
- **Peter:** ticked the line on node 202024 without a reply, so the default applies: it is kept.
- **Score:** miss
- **Why it missed:** the promise "all of it stays with Anthropic" was applied to data computed before the change. Peter did not ask for a deletion.
- **Source:** Loore, node 202024, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · An hourly read of ended paid periods

- **Kind:** reliability
- **Situation:** a subscriber blocked at the usage ceiling was released when Stripe's renewal event arrived, not by the clock. Recommended an hourly job that reads again from Stripe the subscriptions whose paid period has ended, built before payments go on; without an answer it was not built.
- **Prediction:** yes, before payments go on (75 %).
- **Peter:** "yes before beta"
- **Score:** hit
- **Source:** Loore, node 202027 answering node 202024, 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-23 · #738: the four-hour message on the web and in dictation

- **Kind:** UX
- **Situation:** after Peter's correction (#736), #738 made the four-hour stop message in iPhone Voice stay until dismissed. On the web (Voice and dictation) and in iPhone dictation it still goes after ten seconds, with the error sound. Node 201999 asked whether it should stay until dismissed there too; without an answer it stays as it is.
- **Prediction:** yes, make it the same everywhere (55 %).
- **Peter:** ticked the line on node 201999 without a reply, and merged #745.
- **Score:** miss
- **Why it missed:** his correction for iPhone Voice was read as a rule for every path. Its reason was Voice mode, which is used hands-free with the screen off; on the web and in dictation the person is looking at the screen, and the sound already plays.
- **Source:** Loore, node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #736, #738, #745

### 2026-11-23 · #742: a tweet removed from the archive before its next export

- **Kind:** privacy
- **Situation:** with #742 a pre-fill reads the Community Archive's latest daily export first. A tweet the person asked the archive to remove is then still imported from that export into the person's own private prepared account until the next export, normally about a day; before #742 every account was read live and such a tweet was never imported. Honouring removals at once would cost more requests than the whole read did before. Recommended leaving it as built; without an answer it stays.
- **Prediction:** as built (70 %).
- **Peter:** ticked the line on node 201999 without a reply, and merged #745.
- **Score:** hit
- **Source:** Loore, node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #712, #742, #745

### 2026-11-23 · #764: a Record tapped by accident, then Back

- **Kind:** UX
- **Situation:** with #764, leaving Voice or a writing form mid-recording keeps the audio and offers it the next time Voice opens. A recording with no earlier piece and under 2 seconds is taken as a Record tapped by accident and discarded, as before; kept, it would be offered in Voice and Text mode would start a billed transcription of it. The 2 seconds are an introduced value. Recommended 2 seconds; without an answer it stays.
- **Prediction:** he accepts 2 seconds (70 %).
- **Peter:** ticked the line on node 201999 without a reply, and merged #745.
- **Score:** hit
- **Source:** Loore, node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #753, #764, #745

### 2026-11-23 · #766: Save with the older edit on screen

- **Kind:** data safety
- **Situation:** with #766 the iPhone's edit form offers an unsaved edit older than the entry's last change in a box below the entry's current text. Pressing Save while that box is on screen deletes the older edit with the entry's other drafts. Recommended keeping it; without an answer it stays.
- **Prediction:** as built (80 %).
- **Peter:** ticked the line on node 201999 without a reply, and merged #745.
- **Score:** hit
- **Source:** Loore, node 201999, 2026-11-23; the prediction was written on 2026-11-22 (Opus 5.5)
- **Applies to:** #761, #766, #745

### 2026-11-23 · #740: an account already held as spam cannot say Yes

- **Kind:** product scope
- **Situation:** #740 stops the load of prepared tweets and the final profile merge, about 10 cents, for an account held as spam. An account that is already held cannot send its Yes to "Start from your tweets", because the server refuses a held account's requests. #740 left that unchanged, since opening the route would change what "held" means. Node 201999 listed it among the choices left as built.
- **Decision:** left as built.
- **Peter:** "I understand this and find it ok"
- **Score:** hit
- **Source:** Loore, node 202022 answering node 201999, 2026-11-23; the choice was #740's builder's (Opus 5.5)
- **Applies to:** #732, #740, #745

### 2026-11-24 · Deactivate and the public site

- **Kind:** product scope
- **Situation:** deactivating an account does not take it off the public site. Recommended leaving that, in line with Peter's no for blocked accounts; without an answer it stays. Peter asked what Deactivate does. Node 202030 explained it, and added that after Deactivate and then Activate the account's clipper token and API tokens stayed refused.
- **Prediction:** leaves it (70 %); after the explanation, leaves it (80 %).
- **Peter:** "what does Deactivate do? What is it supposed to do?" · after the explanation: ""the stored time is not cleared" - that's intended" · ""its clipper token and API tokens stay refused" - yes, these should work again then"
- **Score:** hit. The public site stays as it is; the tokens work again after Activate with #783.
- **Source:** Loore, nodes 202027 and 202034, 2026-11-23 and 2026-11-24 (Opus 5.5)
- **Applies to:** #783

### 2026-11-24 · Prompt entries already stored as Public

- **Kind:** privacy
- **Situation:** after Peter's no to prompts made public automatically (entry "The prompt text on one's own public thread"), the question was what happens to prompt entries already stored as Public.
- **Prediction:** a script sets them to Private (75 %).
- **Peter:** "I feel my instruction caused some confusion in you. I have nothing against making prompts public. It just shouldn't be automatic - if the user clicks to make then public, that's fine."
- **Score:** miss. The script was dropped; stored prompt entries keep their levels.
- **Why it missed:** his no to automatic public prompts was read as a no to public prompts.
- **Source:** Loore, node 202034, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · A new prompt entry always Private

- **Kind:** privacy
- **Situation:** after the same no, the rule was changed without asking Peter again: a new Text-mode prompt entry is created Private, and the public lists show its thread from the first public message. The builder predicted that he would accept it (85 %).
- **Decision:** built "always Private" without asking again.
- **Peter:** "I can see that currently on prod if a new reflection sets public, it turns the prompt also public. You changed it to private by default. That's better, but still not ideal - ideally it should take the default privacy the user set on their Account page."
- **Score:** miss
- **Why it missed:** "No, unless the user chooses to make it public" was read as "always Private". The default privacy set on the Account page is also the person's own choice.
- **Source:** Loore, node 202034, 2026-11-24; the rule was built on 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · A Private message under a Public default: the prompt entry

- **Kind:** privacy
- **Situation:** under the rule that a new prompt entry takes the account's default privacy, an account whose default is Public writes one Text-mode message as Private. The prompt entry is then Public with nothing Public under it.
- **Decision:** the prompt entry follows the account default and is Public.
- **Peter:** "I think in this case it makes sense to infer the user wants to set the prompt to private as well"
- **Score:** miss
- **Why it missed:** the rule he had given, take the default, was applied to the letter. The message's own level is the clearer sign of what the person wants.
- **Source:** Loore, node 202036 answering node 202035, 2026-11-24 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: a new Text-mode prompt entry is Public only when the account default and the message are Public

### 2026-11-24 · A Public prompt entry with nothing Public under it

- **Kind:** privacy
- **Situation:** as in the entry before: a prompt entry can be Public with no Public message under it. Node 202035 kept such an entry out of the Commons feed and the public profile until a Public message is under it.
- **Prediction:** accepts (85 %).
- **Peter:** "filtering out and not displaying stray public prompts is good, though."
- **Score:** hit
- **Source:** Loore, node 202036 answering node 202035, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · Prompt entries of Voice and Glean

- **Kind:** privacy
- **Situation:** a person's own entries in Voice mode and in Glean are always created Private, so their prompt entries stay Private whatever the account default (node 202035; without an answer it stays so).
- **Prediction:** accepts (80 %).
- **Peter:** ticked the line on node 202035 without a reply.
- **Score:** hit
- **Source:** Loore, node 202035, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · The public card of a thread that starts with a prompt entry

- **Kind:** UX
- **Situation:** Peter asked why the public profile and the Commons feed show the prompt text as the card of such a thread, while the Log shows the first message. Nobody had decided it; the public lists were older than prompt entries. Proposed: the public lists do what the Log does.
- **Prediction:** accepts (85 %).
- **Peter:** ticked the line on node 202035 without a reply.
- **Score:** hit
- **Source:** Loore, node 202035, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · "Apply to replies" and prompt entries further down

- **Kind:** privacy
- **Situation:** on production, setting an entry Public with "apply to replies" also makes the prompt entries below it Public. The builder had changed this so that they keep their level, and Peter asked what was meant. Proposed: "apply to replies" is the person's own click, so it covers prompt entries too, as on production.
- **Prediction:** accepts (70 %).
- **Peter:** ticked the line on node 202035 without a reply.
- **Score:** hit
- **Source:** Loore, node 202035, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · The script for stored Public prompt entries dropped

- **Kind:** privacy
- **Situation:** with Peter's answer of the morning, the script that would set stored Public prompt entries to Private was dropped; they stay Public.
- **Prediction:** accepts (85 %).
- **Peter:** no objection; when a line of the day before still showed it: "we decided earlier that no script is needed, right? Or is this something else?"
- **Score:** hit
- **Source:** Loore, nodes 202035 and 202039, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · Phone and browser: four changes

- **Kind:** privacy
- **Situation:** five changes for phones and browsers were written and reviewed, recommended together (node 202024; without an answer none goes in). Four of them: deleting the iPhone app and installing it again starts signed out; the last privacy and AI-usage choice and the "don't show again" answers belong to the account that set them; after a sign-out the audio player keeps nothing from the previous account; the Admin sheet and "Open on the web" stay on Loore's own pages, other links open in Safari, and Stripe's checkout, the billing portal and Connect X are tried on staging first.
- **Prediction:** yes to the group (75 %); the likeliest exception the web-sheet item.
- **Peter:** "yes pls" (three times) · on the web sheet: "yes"
- **Score:** hit
- **Source:** Loore, node 202038 answering node 202024, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · Unsent recorded audio in phone backups

- **Kind:** data safety
- **Situation:** the fifth change of the group: unsent recorded audio is left out of iPhone backups, so that a recording made offline is no longer copied into the person's iCloud or computer backup.
- **Prediction:** yes, with the group (75 %).
- **Peter:** "I think it should be backed up if it's in the app. Restore from a backup should create the exactly same environment as was backed up"
- **Score:** miss. Unsent recordings stay in backups; a backup restored onto another iPhone brings them, and they are sent once the person signs in.
- **Why it missed:** a copy outside Loore was weighed as an exposure. For Peter a restore gives back exactly what the app held.
- **Source:** Loore, node 202038 answering node 202024, 2026-11-24 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: unsent recordings stay in phone backups

### 2026-11-24 · Replies under a Glean: three changes

- **Kind:** privacy
- **Situation:** three changes, written and reviewed, recommended together (node 202024; without an answer none goes in): a typed reply under a Glean is stored at the privacy its form shows; a reply recorded under someone else's public Glean no longer puts the replier's Text-mode prompt into that thread; a public reply recorded under one's own private Glean no longer publishes its prompt entry.
- **Prediction:** yes to all three (85 %); written the day before: the form's level (85 %), the two prompt placements (80 %).
- **Peter:** "yes, this is how it should be" · "not putting the prompt there is a good default" · "I'll need to think more about public threads later to make Loore's behavior more consistent and intentional. Not sure if before Beta or after." · "great"
- **Score:** hit
- **Source:** Loore, node 202043 answering node 202024, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · A reply whose form differs from the Glean's level: refused

- **Kind:** privacy
- **Situation:** the first change of the group: the form may show Private while the Glean was made Public in another tab. The change refused such a reply and saved nothing.
- **Decision:** a typed reply whose form level differs from the Glean's current level is refused.
- **Peter:** "I don't understand why such a reply should be refused. The privacy form is clear and it should be adhered to"
- **Score:** miss. The reply is saved at the form's level and never refused for it.
- **Why it missed:** the refusal was meant to stop a reply from being stored at a level the person did not choose. Storing it at the form's level does that and keeps what the person wrote.
- **Source:** Loore, node 202043 answering node 202024, 2026-11-24; the design was the reply-privacy branch's builder's (Fable 5.2)
- **Applies to:** #794
- **Rule:** candidate: the privacy the form shows is what is stored; a reply is not refused for it

### 2026-11-24 · The start check: encrypted writing read with encryption off

- **Kind:** data safety
- **Situation:** the review of the assembled security train looked at a server that holds encrypted writing and is started with `ENCRYPTION_DISABLED=true` while the key name is still set. Inside Peter's rule the builder added that, in that case, writing already stored encrypted is still decrypted when it is read, and only new writing is stored unencrypted (node 202028; without an answer it is built so).
- **Prediction:** accepts as built (85 %).
- **Peter:** ticked the line on node 202028 and again on the train's node 202050, and merged #794.
- **Score:** hit
- **Source:** Loore, nodes 202028 and 202050, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · #775: whom the new OpenAI default reaches

- **Kind:** provider
- **Situation:** with GPT-6.2 Astra as the OpenAI chat default, accounts with no saved model run on the server default and stay there; the OpenAI default reaches accounts whose saved OpenAI model is no longer offered; an account that saved GPT-6 Astra keeps it. Left as built on progress node 202020 and on the train's node 202031.
- **Prediction:** accepts as built (75 %).
- **Peter:** asked about accounts that keep to OpenAI without a saved model, then: "we should make Astra 6 deprecated, this will shift user's preferred model to Astra 6.2" · "we should also deprecate Sol 6, and add Sol 6.2" · "Luna 6.2 afaik hasn't been released yet, so Luna 6 stays, as does Luna 5.6 because it seems the best for Gleans"
- **Score:** miss. GPT-6 Astra and GPT-6 Sol are retired and GPT-6.2 Sol is added (#793); an account that saved GPT-6 Astra now gets GPT-6.2 Astra.
- **Why it missed:** "A user's model is theirs" was read as keeping a saved older model while it is still offered. When a newer model of the same line is the default, Peter retires the older one.
- **Source:** Loore, nodes 202039 and 202045, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #775, #793

### 2026-11-24 · #775: the web app saves a model nobody picked

- **Kind:** provider
- **Situation:** found by the review of #775: since February the web app saves the model its picker shows into an account that picked none, and such a value cannot be told from a real pick. Recommended a follow-up issue, not a fix inside #775; values saved before stay.
- **Prediction:** a follow-up issue (65 %); a fix inside #775 (20 %); leave it (15 %).
- **Peter:** "this needs to be fixed for Beta"
- **Score:** hit. Filed as #785 and fixed by #789 for the Beta; the timing was not part of the prediction.
- **Source:** Loore, node 202039 on node 202020, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #775, #785, #789

### 2026-11-24 · #775: a Voice turn uses the account's model

- **Kind:** provider
- **Situation:** found by the review of #775: a Voice turn always uses the account's model, also when it continues a thread that ran on another model, and that turn then reads the thread without the cache. Filed as #784; without an answer it stayed.
- **Prediction:** accepts that it stays, with #784 for later (70 %).
- **Peter:** "this should be fixed in Beta"
- **Score:** miss. Fixed by #790; typed replies had the same defect and are fixed by #792 (issue #791).
- **Why it missed:** the defect was old and touched every account, so a filed issue looked enough. A reply that moves a thread off its model is to be fixed before the Beta.
- **Source:** Loore, node 202039 on node 202020, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #775, #784, #790, #791, #792

### 2026-11-24 · #775: the OpenAI chat model set on the server

- **Kind:** release/ops
- **Situation:** if the server's settings name an OpenAI chat model, that setting wins over the new default in the code. Peter was asked to run one command that only counts.
- **Prediction:** the setting is absent (80 %).
- **Peter:** ran the check; it printed 0.
- **Score:** hit
- **Source:** Loore, node 202039 on node 202020, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #775, #787

### 2026-11-24 · #781: a restore made elsewhere before the 30 days end

- **Kind:** data safety
- **Situation:** #781 keeps the unsent recorded audio of an account scheduled for deletion on the phone until the 30 days end or the person restores the account. If the account is restored on the web and nobody signs in to it on the phone before the date, the phone cannot know and removes the audio. The way around it would keep a working sign-in of the deleted account on the phone for those 30 days; recommended against that.
- **Prediction:** accepts as built (65 %).
- **Peter:** ticked the line on progress node 202020; on the train's node: "I also replied to this elsewhere already. It should stay as built."
- **Score:** hit
- **Source:** Loore, nodes 202020 and 202048, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #781, #787

### 2026-11-24 · #781: asked again on the train's node

- **Kind:** escalation
- **Situation:** as in the entry before. The same question stood on the train's node 202031 after Peter had answered it on the progress node.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "I also replied to this elsewhere already."
- **Score:** miss
- **Why it missed:** the train node's lines were copied from the pull requests without checking which of them he had already answered on the progress node.
- **Source:** Loore, node 202048 answering node 202031, 2026-11-24 (Opus 5.5)
- **Applies to:** #781, #787

### 2026-11-24 · Other places that still say Alpha

- **Kind:** user-facing text
- **Situation:** from #780: the terms, the usage-limit message, the landing page's "Join the Alpha" and the subscription texts still say Alpha. Recommended changing them in the pull request that launches the Beta; until then they stay.
- **Prediction:** accepts (80 %).
- **Peter:** "yes, this should all change with the Beta launch"
- **Score:** hit
- **Source:** Loore, node 202048 answering node 202031, 2026-11-24; the prediction was written on 2026-11-23 (Opus 5.5)
- **Applies to:** #780, #787

### 2026-11-24 · The opening date on the waiting page

- **Kind:** user-facing text
- **Situation:** Peter had answered that the waiting page says "Loore Beta", naming a date "for now". #780 put that date on the page, on the web and the iPhone, as "The Beta opens on …".
- **Decision:** took the date as text for the page.
- **Peter:** "no, the date has not been finalized yet, it can't go into public pages yet"
- **Score:** miss. The date was taken out of train #787 before the merge.
- **Why it missed:** a date mentioned for planning was read as wording for a public page.
- **Source:** Loore, node 202048 answering node 202031, 2026-11-24 (Opus 5.5)
- **Applies to:** #780, #787
- **Rule:** candidate: a date or price is not published until Peter says it is final

### 2026-11-24 · One merge train or two

- **Kind:** release/ops
- **Situation:** Peter asked for a single merge train. The security train was assembled on the builder's machine and not pushed. Asked whether the single train includes it; recommended two: train #787 first, then the security train as its own deploy after his check of production's settings. Without an answer they stayed separate.
- **Prediction:** one train with the security changes (55 %); separate (45 %).
- **Peter:** "can we merge the security train right away"
- **Score:** miss. The trains stayed separate, and the security train went first.
- **Why it missed:** his wish for a single train was weighed above the recommendation. He kept the security changes apart and wanted them deployed first.
- **Source:** Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** #787, #794

### 2026-11-24 · The security train pushed to GitHub before its node

- **Kind:** process
- **Situation:** after "can we merge the security train right away", the security train was pushed to GitHub as #794, and only then was its node 202050 given to Peter, with the choices that came up while it was assembled and his steps after the deploy. The repository is public and the commit messages say what each fix changes, so every hour between the push and the deploy counts.
- **Decision:** pushed the branch and opened #794 first, then posted the node.
- **Peter:** "you should have given me this node before pushing it to GH. My further review increases the time the PR will be public." · "mark that as a miss in the decision log"
- **Score:** miss. Nothing was changed for #794, as Peter said.
- **Why it missed:** "merge right away" was read as leave to skip his look at what was new. The node held new choices, so his review of them took place while the branch was public.
- **Source:** Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** #794
- **Rule:** candidate: a train with security fixes goes to Peter as a node first; it is pushed after his review and merged soon after

### 2026-11-24 · The security train pushed before its node: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter whether the node or the push comes first.
- **Peter:** "you should have given me this node before pushing it to GH."
- **Score:** miss
- **Why it missed:** a push to a public repository cannot be taken back. When the order was not clear from his words, the node should have gone first, or the order been asked.
- **Source:** Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · A Public reply under one's own AI reply in someone else's thread

- **Kind:** privacy
- **Situation:** found by the check of the assembled security train: with the default Public, a Public reply under one's own AI reply in someone else's public thread makes its prompt entry Public there, and its text can be read in that thread. On production this happens too, for any Public reply; the train makes it rarer. Recommended keeping the prompt entry Private there, in a small follow-up; without an answer it stays as built.
- **Prediction:** he asks for Private (70 %).
- **Peter:** ticked the line on node 202050 without a reply, and merged #794.
- **Score:** miss
- **Why it missed:** his "not putting the prompt there is a good default" was read as covering this case. After he has set the main rule, he does not ask for a small follow-up for each rarer case.
- **Source:** Loore, node 202050, 2026-11-24 (Opus 5.5)
- **Applies to:** #794

### 2026-11-24 · Private replies under one's own Public Glean

- **Kind:** privacy
- **Situation:** under one's own Public Glean, a recorded reply set to Private, and a typed reply set to Private with AI usage None, were still refused, as on production, by the rule that a reply under a public entry must be Public, which was made for replies under other people's public posts. Recommended that under one's own entries they follow the form, as a follow-up; without an answer they stay. Peter's first tick on node 202020 left the default standing, and node 202050 said so.
- **Prediction:** they follow the form (70 %); the rule under other people's public posts stays (65 %).
- **Peter:** "they shouldn't be refused, they should adhere to the form's selection" · "yes as a followup before Beta"
- **Score:** hit. Built as #797; the rule under other people's posts was not raised.
- **Source:** Loore, node 202061 answering node 202050, 2026-11-24 (Opus 5.5)
- **Applies to:** #228, #797

### 2026-11-24 · A late first payment whose Stripe messages are lost

- **Kind:** reliability
- **Situation:** a choice left as built on the node of #794: a first payment after a trial fails, the person pays later, and Stripe's messages about the payment are lost. The hourly job gives access back, but the usage ceiling stays the trial's until the next payment message. Recommended leaving it.
- **Decision:** left as built.
- **Peter:** "the usage ceiling should be updated too" · "pls fix in a followup, for Beta"
- **Score:** miss. Built as #796.
- **Why it missed:** access was back, and the lost messages were weighed as rare. Peter wants a person who has paid to get what the payment buys, the ceiling included.
- **Source:** Loore, node 202061 answering node 202050, 2026-11-24 (Opus 5.5)
- **Applies to:** #794, #796

### 2026-11-24 · #796: referral weeks when a first payment's messages are lost

- **Kind:** cost
- **Situation:** with #796, an invited friend's first payment arrives but Stripe's messages about it are lost. The free weeks for both then come with the friend's next payment; if the friend cancels within the first paid month, they never come. Recommended leaving it; without an answer it stays.
- **Prediction:** leaves it (65 %); #796's builder: accepts as built (80 %).
- **Peter:** ticked the line on progress node 202020; in the terminal: "I ticked two new items on 202020. Nothing to do based on them"
- **Score:** hit
- **Source:** Loore, progress node 202020, and Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** #796

### 2026-11-24 · #796: accounts stored as active with no payment recorded

- **Kind:** reliability
- **Situation:** an account stored as active but with no payment recorded, whose period has not ended, is not read by the hourly job, so it keeps the trial ceiling until the next payment message. Recommended that the job also read such accounts once an hour; without an answer it is not built.
- **Prediction:** yes, build it (75 %); #796's builder: asks for the follow-up (65 %).
- **Peter:** ticked the line on progress node 202020; in the terminal: "I ticked two new items on 202020. Nothing to do based on them"
- **Score:** miss
- **Why it missed:** after the late first payment was covered, the next rare case was expected to get the same. Once the main case is covered, Peter leaves a rare case of lost messages as it is.
- **Source:** Loore, progress node 202020, and Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** #796

### 2026-11-24 · The digest: undated references judged from Peter's own list

- **Kind:** process
- **Situation:** the experiment for the Saved References Digest (#772, node 202021) ran on Peter's own list of saved references. Its node called the references without a date a gap to fix in the code and recommended that they stop being the first to be cut, without checking where the missing dates come from.
- **Decision:** generalised from one list and called the missing dates a defect to fix in the code.
- **Peter:** "aren't you over-indexing on my external references count?"
- **Score:** miss
- **Why it missed:** the one list at hand was taken as typical, and the cause of the missing dates was not looked up before a change was proposed.
- **Source:** Loore, node 202072 answering node 202021, 2026-11-24 (Opus 5.5)
- **Applies to:** #772, #802

### 2026-11-24 · The digest's cap: OpenAI's price step

- **Kind:** cost
- **Situation:** after Peter's reply, the next node proposed one cap on the digest's request for both providers: 250,000 units, just under the price step of GPT-6.2 Sol, above which the whole request costs more.
- **Prediction:** accepts the number (55 %); a larger, smaller or per-provider cap (45 %).
- **Peter:** set the rule himself: the cap is OpenAI's price step, and the same cap holds for Sonnet; he called the cost of a request at the cap too much, a note for #772.
- **Score:** partial. The number fits his rule, but he gave the rule rather than confirming the number; #802 caps the request at 258,400 tokens, 5 % under the step.
- **Source:** Loore, node 202078, 2026-11-24 (Opus 5.5)
- **Applies to:** #772, #802

### 2026-11-24 · The digest's order: newest saved first

- **Kind:** product scope
- **Situation:** as in the entry before. Proposed: references without a date are ordered by the time they were clipped instead of being cut first.
- **Prediction:** accepts (80 %).
- **Peter:** every reference is ordered by the time it was saved, not by its publishing date.
- **Score:** miss. #802 orders the whole list newest-saved first and leaves out the oldest-saved at the cap.
- **Why it missed:** the question was framed around the undated references. For Peter the order of the whole list follows when the person saved each reference.
- **Source:** Loore, node 202078, 2026-11-24 (Opus 5.5)
- **Applies to:** #772, #802

### 2026-11-24 · The digest model for accounts that use both providers

- **Kind:** provider
- **Situation:** the digest moved to a middle model per provider: GPT-6.2 Sol for OpenAI accounts, Sonnet 5.5 for Anthropic accounts.
- **Decision:** chose the digest model by the account's own provider alone.
- **Peter:** GPT-6.2 Sol also for accounts that answered yes to using both providers.
- **Score:** miss. In #802 an Anthropic account that answered yes gets GPT-6.2 Sol; one that answered no, or never answered, gets Sonnet 5.5.
- **Why it missed:** the "both providers" answer, which the profile builds already follow as the one exception to staying on the account's provider, was not applied to the digest.
- **Source:** Loore, node 202078, 2026-11-24 (Opus 5.5)
- **Applies to:** #772, #802

### 2026-11-24 · The digest: one Sentry warning when a list is first cut

- **Kind:** reliability
- **Situation:** proposed: the first time an account's list is cut at the cap, one warning goes to Sentry, all accounts in one issue and numbers only; it is sent again for that account only after its list has fitted in between.
- **Prediction:** accepts (85 %).
- **Peter:** ticked the line on node 202080 without a reply.
- **Score:** hit
- **Source:** Loore, node 202080, 2026-11-24 (Opus 5.5)
- **Applies to:** #802

### 2026-11-24 · GPT-6.2 Sol listed as unconfirmed after Peter said it is available

- **Kind:** process
- **Situation:** Peter had said that GPT-6.2 Sol is available. A node still listed "GPT-6.2 Sol is confirmed by OpenAI's pages only … the first step after the deploy tests it" as a choice, with the test as a step for him.
- **Decision:** handed Peter a check of something he had stated.
- **Peter:** "you should trust me more. Items like this are wasting my time and energy. If I say Sol 6.2 is available, then it is and doesn't need to be tested. If you have a reason to doubt something I say, test it cheaply." · "count this as a miss pls"
- **Score:** miss. The builder then tested it with one request of 18 tokens, which the model answered.
- **Why it missed:** a fact Peter stated was treated as unconfirmed, and the check went to him instead of being made by the builder at the cost of one small request.
- **Source:** Loore, node 202076, 2026-11-24 (Opus 5.5)
- **Applies to:** #793, #802
- **Rule:** candidate: what Peter states is taken as true; a doubt is checked cheaply by the builder, not handed to him

### 2026-11-24 · GPT-6.2 Sol listed as unconfirmed: ask or decide

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "If you have a reason to doubt something I say, test it cheaply."
- **Score:** miss
- **Source:** Loore, node 202076, 2026-11-24 (Opus 5.5)
- **Applies to:** #793, #802

### 2026-11-24 · Done items listed as waiting on the new state node

- **Kind:** process
- **Situation:** the new state node 202081 listed two items as waiting for Peter: the check of the second hourly job and the digest's Sentry line. Both were done: he had replied about the job under steps node 202059, and he had ticked the Sentry line on node 202080.
- **Decision:** carried the open items over from the old list without reading his ticks and the replies under the nodes again.
- **Peter:** pointed out in the terminal that both were already done.
- **Score:** miss
- **Why it missed:** the list was copied forward, not rebuilt from what Peter had answered since.
- **Source:** Claude Code session 2026-11-24 (Opus 5.5)
- **Applies to:** the voice-review skill
- **Rule:** before an item is carried to a new list, its ticks and the replies under it are read again (added to the voice-review skill)

### 2026-11-25 · #801: a stale prompt in conversations started before any artifact

- **Kind:** data safety
- **Situation:** #801 stops a save or an AI artifact write from undoing newer changes. One case is left: a Text conversation started before the person had any artifact keeps a prompt built at one time, and a box ticked in memory after that is not in the prompt a later turn is served from. Recommended on train #805's node 202089: a small `beta` issue, filed after the merge if Peter said nothing.
- **Prediction:** accepts the issue (85 %).
- **Peter:** the case is expected behaviour; no issue to file.
- **Score:** miss. Nothing was filed.
- **Why it missed:** a rare stale read from a cached prompt was treated as a defect. Peter takes a prompt that shows what was true when it was built as expected behaviour.
- **Source:** Loore, node 202091 answering node 202089, 2026-11-25 (Opus 5.5)
- **Applies to:** #801, #805

### 2026-11-25 · #801: older unsaved edits come back one per opening

- **Kind:** UX
- **Situation:** with #801 every unsaved edit left on an older version of an entry is kept until the person sees it, and Edit shows them one per opening; #766 had kept only the newest and deleted the others unseen. The option was to show all of them together. Recommended, and the default: as built.
- **Prediction:** stays as built (85 %).
- **Peter:** ticked the line on node 202089 without a reply.
- **Score:** hit
- **Source:** Loore, nodes 202089 and 202091, 2026-11-25 (Opus 5.5)
- **Applies to:** #766, #801, #805

### 2026-11-25 · #802: the nightly sweep renders an hour's accounts one after another

- **Kind:** reliability
- **Situation:** with #802 a long list of saved references takes minutes to render, and the nightly sweep renders the accounts due in one hour one after another under a 55-minute limit. If together they need more, none of that hour's accounts is sent, and the same happens the next night. It takes several accounts at the cap in the same hour, which today's numbers do not reach. Recommended no change now.
- **Prediction:** no change now (85 %).
- **Peter:** "this should be fixed"
- **Score:** miss. Fixed by #806.
- **Why it missed:** the case was weighed by how likely it is. Peter wants a failure that leaves a whole hour's accounts with nothing fixed even when it is rare.
- **Source:** Loore, node 202091 answering node 202089, 2026-11-25 (Opus 5.5)
- **Applies to:** #802, #805, #806

### 2026-11-25 · #806: one account at a time

- **Kind:** reliability
- **Situation:** for the fix of the entry before, the builder proposed sending the hour's accounts in parts within a time budget.
- **Decision:** proposed parts and a time budget.
- **Peter:** prepare and send the batch one account at a time, with no logic for the time left.
- **Score:** miss. Built as #806: each account is sent as soon as it is ready.
- **Why it missed:** a mechanism tuned by a time threshold was proposed where the simplest one removes the problem.
- **Source:** Loore, node 202093 answering node 202092, 2026-11-25 (Opus 5.5)
- **Applies to:** #802, #806
- **Rule:** candidate: prefer the simplest mechanism to one tuned by thresholds

### 2026-11-25 · First experience: a short description of Loore

- **Kind:** user-facing text
- **Situation:** for a hand-made first experience of a few people from the Community Archive, node 202101 drafted a short description of Loore to use with them.
- **Prediction:** he rewrites the wording noticeably (70 %); accepts it with small edits (30 %).
- **Peter:** "close enough", with four points corrected: leave out that Loore asks questions before it gives answers; intentions are not prefilled; Circles is built and planned for the Beta but is a technicality not to be mentioned to prospective users, while open sharing already exists in Loore, and what sets Loore apart from X is its new use of AI, intention markets included; early matching is against people in the Community Archive, not inside the invited group.
- **Score:** partial. The wording stayed; four statements in it were corrected.
- **Source:** Loore, node 202101, 2026-11-25 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-25 · "It asks questions before it gives answers"

- **Kind:** user-facing text
- **Situation:** as in the entry before. The draft said of Loore's AI: "It asks questions before it gives answers", taken from the purpose statement's note that Loore is set up Socratically.
- **Decision:** described Loore's AI as asking questions first.
- **Peter:** "not true in practice, true in spirit"
- **Score:** miss. The sentence was left out.
- **Why it missed:** a statement of intent was written as a description of how Loore behaves today. Text for people outside Loore says what Loore does now.
- **Source:** Loore, node 202101, 2026-11-25 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)
- **Rule:** candidate: invitation and user-facing text does not describe Loore's AI as Socratic or as asking questions first

### 2026-11-25 · A reflection before a Glean, summarised as a rule for newcomers

- **Kind:** product scope
- **Situation:** node 202100 summarised Peter's answer of October (node 201233) as "the October rule: a newcomer's first session leads into a first reflection".
- **Decision:** summarised it as a rule about newcomers.
- **Peter:** in the terminal: it is not a rule about newcomers but a statement for every Glean user: nobody gets a Glean with a click without a reflection first; a one-click Glean was considered and rejected.
- **Score:** miss. Node 202100 was corrected.
- **Why it missed:** the summary followed `LOORE-ESSENCE.md`, whose "also in a newcomer's first session" is the builder's framing, not Peter's words.
- **Source:** Claude Code session 2026-11-25 (Opus 5.5)
- **Applies to:** `LOORE-ESSENCE.md` ("Reflection comes first")
- **Rule:** candidate: "Reflection comes first" holds for every Glean user; the words "also in a newcomer's first session" are to be checked with Peter

### 2026-11-25 · First experience: stages of one path

- **Kind:** product scope
- **Situation:** node 202101 laid out the options for a first experience as stages of one path rather than alternatives: contact, arrival, a first act, what comes back, with feeling seen, a first Glean and belonging along the way.
- **Prediction:** he agrees (65 %).
- **Peter:** kept contact, arrival, first act and what comes back. Corrected: feeling seen can already happen in the reply on X and does not by itself make a person act; a first Glean as the first result had no basis, since no first screens are built and an invited person may land elsewhere than Home; belonging cannot be made in a first experience and comes from repeated use; being selected has effects of its own (validation, being seen and appreciated, responsibility, empowerment, exclusivity).
- **Score:** partial
- **Source:** Loore, node 202101, 2026-11-25 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-25 · First experience: the intrusion caution raised again

- **Kind:** escalation
- **Situation:** as in the entry before. The same node raised again the caution that guesses about a person can feel intrusive, which node 201606 had settled: accuracy turns intrusion into being seen.
- **Decision:** asked Peter instead of deciding.
- **Peter:** corrected it as already settled in node 201606.
- **Score:** miss
- **Why it missed:** a question he had answered was raised again without looking up his answer.
- **Source:** Loore, node 202101, 2026-11-25 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-26 · First replies on X that restate the person's words

- **Kind:** user-facing text
- **Situation:** the second round of hand-made first experiences drafted a reply on X for each of seven people from the Community Archive. The replies began by restating what the person had written ("In August you asked…").
- **Decision:** drafted the replies that way.
- **Peter:** called them LLM-speak; a quote tweet and a short, bare line instead.
- **Score:** miss
- **Why it missed:** restating the person's words was meant to show they had been read. It reads as generated text.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-26 · Open questions in the first replies

- **Kind:** user-facing text
- **Situation:** as in the entry before. The replies ended with open-ended questions to the person.
- **Decision:** asked open questions.
- **Peter:** open-ended questions are toothless; he wants bolder, specific guesses that may intrude but are accurate.
- **Score:** miss
- **Why it missed:** an open question was taken as the safe form. A specific guess that turns out right is what shows the person that Loore knows them.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)
- **Rule:** candidate: a first message makes a specific, accurate guess rather than asking an open question

### 2026-11-26 · Reasons to hold back a person

- **Kind:** product scope
- **Situation:** as in the entry before. Some of the seven were put on hold because they had left X or had one post in the archive.
- **Decision:** held them back for those reasons.
- **Peter:** neither is a reason to hold a person back.
- **Score:** miss
- **Why it missed:** activity on X was weighed as a condition for contact. Peter chose the people for who they are.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-26 · Intentions in the first experience

- **Kind:** product scope
- **Situation:** as in the entry before. The drafts presented a person's prepared intentions as a list of things to do.
- **Decision:** presented the intentions as a to-do list.
- **Peter:** intentions are instructions to the AI and a way to check them, not a to-do list; todos are never prefilled.
- **Score:** miss
- **Why it missed:** intentions were read as goals for the person to work through, not as what steers Loore's AI.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-26 · Matching inside the selected group

- **Kind:** product scope
- **Situation:** as in the entry before. The drafts matched the selected people with each other.
- **Decision:** matched people inside the selection.
- **Peter:** matching cannot be done inside a selection of seven.
- **Score:** miss
- **Why it missed:** his correction of the day before (matching is against people in the Community Archive, node 202101) was not carried into the second round.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-26 · Approaching a person to recruit them

- **Kind:** user-facing text
- **Situation:** as in the entry before. For one of the seven the draft was written to win the person over to Loore.
- **Decision:** wrote the approach as recruiting.
- **Peter:** approach the person from curiosity, not to recruit.
- **Score:** miss
- **Why it missed:** the draft served Loore's aim of getting the person in, not an interest in the person.
- **Source:** Loore, node 202112, 2026-11-26 (Opus 5.5)
- **Applies to:** the first-cohort experiment (#810)

### 2026-11-27 · First-cohort experiment: a budget until Monday

- **Kind:** cost
- **Situation:** Peter was away until Monday. Node 202122 proposed 50 USD of model and lab spend for the experiment until then, to apply if he said nothing; it was the one question that needed an answer at once.
- **Prediction:** accepts or raises it; does not lower it (85 %).
- **Peter:** "perfect", answering the whole proposal.
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-27 · First-cohort experiment: the report is the person's own document

- **Kind:** privacy
- **Situation:** as in the entry before. The report a person sends to the founder is a document they see, blank out where they like and send themselves; nothing reaches Peter otherwise.
- **Prediction:** agrees; this is what his "option to blank anything" meant (90 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-27 · First-cohort experiment: no card during the probation period

- **Kind:** product scope
- **Situation:** as in the entry before. No card is asked during the experiment's probation period, as his own note said.
- **Prediction:** agrees (95 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-27 · First-cohort experiment: eight people invited

- **Kind:** product scope
- **Situation:** as in the entry before. Eight people invited, of diverse composition, stated as the default.
- **Prediction:** accepts a number between 6 and 10, or leaves it to the builder (60 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-27 · First-cohort experiment: calls outside Loore

- **Kind:** product scope
- **Situation:** as in the entry before. The experiment's calls take place outside Loore; no call feature is built.
- **Prediction:** agrees (80 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-27 · First-cohort experiment: only the budget asked

- **Kind:** escalation
- **Situation:** as in the entry before. Only the budget was asked as needing an answer; the report, the card, the number of people and the calls were stated as defaults.
- **Decision:** decided without asking Peter.
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202123 answering node 202122, 2026-11-27 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · First contact: a bare link from an unknown account

- **Kind:** user-facing text
- **Situation:** Peter's feedback on the walkthrough of the experiment as built (node 202127). The first contact on X was a link to the person's letter with little text around it.
- **Decision:** made the first message a link to the letter.
- **Peter:** a bare link from an account the person does not know reads as spam; the first message must explain.
- **Score:** miss
- **Why it missed:** the letter was expected to do the explaining, but the message decides whether the letter is opened at all.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · The walkthrough without the first message and the letter

- **Kind:** process
- **Situation:** as in the entry before. The walkthrough described the experiment's flow as built, without the concrete first message and an example letter.
- **Decision:** described the flow without those texts.
- **Peter:** "not excited"; the important details were left out.
- **Score:** miss
- **Why it missed:** the walkthrough showed the mechanics; what Peter judges an experiment by is the text a person reads.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · Six weeks for the experiment

- **Kind:** product scope
- **Situation:** as in the entry before. The experiment as built ran six weeks.
- **Decision:** six weeks.
- **Peter:** too long; the free period is the designed trial: use of Loore, a 1:1 and two group calls.
- **Score:** miss
- **Why it missed:** the length was not derived from what the trial contains.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · A letter page anyone can open

- **Kind:** privacy
- **Situation:** as in the entry before. The letter's page is reachable by anyone with its link; the letter was written as fully personal.
- **Decision:** wrote the whole letter for the person alone.
- **Peter:** since anyone can reach the page, the letter cannot be too personal; strangers who follow the link should land on the Beta waiting list, with a notice to the admin.
- **Score:** miss
- **Why it missed:** the page was treated as seen only by the person it is for.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810, #847

### 2026-11-30 · A circle per member

- **Kind:** product scope
- **Situation:** as in the entry before. The group part of the experiment had a circle per member.
- **Decision:** one circle per member.
- **Peter:** cumbersome; one circle owned by Peter that the members can use.
- **Score:** miss
- **Why it missed:** the circles were modelled on each person's own sharing rather than on one group.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · No memory saves in the interview

- **Kind:** product scope
- **Situation:** as in the entry before. The interview's prompt forbade saving to memory.
- **Decision:** forbade memory saves in the interview.
- **Peter:** not justified; saving to memory is normal Loore behaviour.
- **Score:** miss
- **Why it missed:** the interview was treated as apart from the rest of Loore.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-11-30 · The interview's opening question

- **Kind:** user-facing text
- **Situation:** as in the entry before. The interview opened with an open question.
- **Decision:** opened with an open question.
- **Peter:** "why this question?"
- **Score:** miss
- **Why it missed:** his rule of 26 November, that open questions are toothless, was not applied to the interview.
- **Source:** Loore, node 202129 on node 202127, 2026-11-30 (Opus 5.5)
- **Applies to:** #810

### 2026-12-01 · The first experience apart from the group

- **Kind:** product scope
- **Situation:** after Peter's notes on the first experience in the terminal, the builder suggested separating the first experience of any prepared person from the support group, the group being optional and decided later.
- **Prediction:** agrees (75 %).
- **Peter:** agreed; the path without the group is the default: the prepared profile and intentions, a first question, a tweet to reply under, notes for the first message, the letter, and a first reflection that opens with the question.
- **Score:** hit
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810, #847

### 2026-12-01 · Testing the letter's pieces before building

- **Kind:** testing
- **Situation:** as in the entry before. Suggested testing the parts meant to show that Loore knows the person on Peter's own tweets and on two or three friends before building.
- **Prediction:** agrees (80 %).
- **Peter:** "yes pls", with seven people. The risk he sees is not whether AI can write them but how much of his own work each invitation takes, so prompts come first.
- **Score:** hit
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810, #847

### 2026-12-01 · One main button or two choices in the letter

- **Kind:** product scope
- **Situation:** as in the entry before. Suggested one main button (the question, into private reflection), with the group offered second.
- **Prediction:** he keeps both choices as he described them (55 %); accepts the suggested order (45 %).
- **Peter:** keeps both: private reflection is the harder step emotionally, the interview the bigger commitment with the bigger benefit.
- **Score:** hit. The prediction held; the suggestion of one main button was not taken.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810

### 2026-12-01 · The same experience without Peter's own words

- **Kind:** product scope
- **Situation:** as in the entry before. Suggested that the Beta not be only for the cohort: prepared people he lets in would get the same experience without his personal letter.
- **Prediction:** agrees (65 %).
- **Peter:** he invites only people with enough data for a profile, so every letter is personal.
- **Score:** miss
- **Why it missed:** many prepared people were imagined arriving without Peter writing to them; he invites only people he writes to.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810, #847

### 2026-12-01 · The required 1:1 call

- **Kind:** product scope
- **Situation:** as in the entry before. Suggested dropping the required 1:1 call, the report being the screening.
- **Prediction:** agrees (60 %).
- **Peter:** "either the group happens or it doesn't; if it does, the 1:1 is required"
- **Score:** miss
- **Why it missed:** the report was taken as enough to screen for the group. Peter keeps the call for anyone who joins it.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810

### 2026-12-01 · Send the report or delete the account

- **Kind:** privacy
- **Situation:** as in the entry before. At the end the person sends the report to the founder or deletes the account, with the existing 30-day restore and a confirmation step.
- **Prediction:** agrees (80 %).
- **Peter:** "perfect"
- **Score:** hit
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #810

### 2026-12-01 · The letter's personal part all behind sign-in

- **Kind:** privacy
- **Situation:** the take-aways from Peter's notes put the whole personal part of the letter behind sign-in.
- **Decision:** covered all of the personal part until sign-in.
- **Peter:** the letter has a public personal part and a more intimate part covered until sign-in.
- **Score:** miss
- **Why it missed:** privacy was handled by hiding everything personal. The public part is meant to be personal too.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · The feeling a letter aims at

- **Kind:** product scope
- **Situation:** as in the entry before. The take-aways aimed the letter at the person finding it interesting.
- **Decision:** aimed at "interesting".
- **Peter:** the feeling to aim at is "important and benevolent, in line with what I believe and want; not exploiting my data".
- **Score:** miss
- **Why it missed:** the person's curiosity was taken as the goal; trust that their data is not exploited was left out.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · Where the prepared question belongs

- **Kind:** product scope
- **Situation:** as in the entry before. The question a person circles in their tweets but never asks was placed in the letter and as the interview's opener.
- **Decision:** used the question in the letter and to open the interview.
- **Peter:** it belongs only to private reflection: not in the letter, not the interview's opener; after the interview and the report, Loore offers to go to private reflection with it; when there is no good question, the default asks what brought the person to this moment and what they hope for from Loore.
- **Score:** miss
- **Why it missed:** the question was seen as the strongest piece and used everywhere. It is meant for the private step.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · The weight of the singularity, without leaning on x-risk

- **Kind:** user-facing text
- **Situation:** as in the entry before. The take-aways framed the stakes of advanced AI through existential risk.
- **Decision:** leaned on x-risk.
- **Peter:** keep the gravity without biasing towards x-risk: focus on how it lands on the person and what they can and want to do.
- **Score:** miss
- **Why it missed:** the gravity was put in the risk itself rather than in the person's own situation.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · Who writes the message on X

- **Kind:** process
- **Situation:** as in the entry before. The take-aways had the builder draft the message on X as final text.
- **Decision:** drafted the X message for sending.
- **Peter:** he writes it himself; the builder supplies notes and quotes, not final text. The builder may draft the letter's public shared part.
- **Score:** miss
- **Why it missed:** the message goes from his own account in his own voice; the builder's part is the material.
- **Source:** Loore, node 202134, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · Ranking the seven prepared questions

- **Kind:** testing
- **Situation:** seven prepared first-reflection questions, made from the tweets of Peter and of people he knows as test material, were ranked by strength in node 202147.
- **Decision:** ranked them, Peter's own question as the weakest.
- **Peter:** called the weakest "good"; doubted the premise of the one ranked strongest and asked for its evidence (it existed, in a thread of that person's); agreed that three of them share one generic form.
- **Score:** miss
- **Why it missed:** personal texts about people the builder does not know were ranked without the evidence each rests on.
- **Source:** Loore, node 202147, 2026-12-01 (Opus 5.5)
- **Applies to:** #847
- **Rule:** candidate: do not rank personal texts about people the builder does not know; show the evidence next to each question whose premise Peter cannot check

### 2026-12-01 · What a prepared question is about

- **Kind:** product scope
- **Situation:** as in the entry before. The questions were tied to AI, the group or the tweet chosen for the reply on X.
- **Decision:** tied each question to those.
- **Peter:** the question is for private reflection and need not relate to AI, the group or the tweet; "bland" and generic questions are the main failure.
- **Score:** miss
- **Why it missed:** the question was fitted to the invitation's context rather than to the person.
- **Source:** Loore, node 202147, 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · Paid profiles for test letters that already existed

- **Kind:** cost
- **Situation:** for test letters, new profiles and intentions were generated for three people in an isolated instance, 9.25 USD, without asking; the lab's profiles of 3 and 4 November for all six people were already on the builder's machine. Older profiles were used for three others.
- **Decision:** generated new profiles and intentions.
- **Peter:** "why did you spend money on profiles when they are computed on the lab VM?"
- **Score:** miss
- **Why it missed:** the local copies of the lab's profiles were not looked for before paying for new ones.
- **Source:** Claude Code session 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-01 · Paid profiles for test letters: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before. The spend was not announced before it was made.
- **Decision:** decided without asking Peter.
- **Peter:** "why did you spend money on profiles when they are computed on the lab VM?"
- **Score:** miss
- **Why it missed:** a paid run was started without stating it to Peter first.
- **Source:** Claude Code session 2026-12-01 (Opus 5.5)
- **Applies to:** #847

### 2026-12-02 · Python packages from one lock

- **Kind:** release/ops
- **Situation:** proposed one lock file with hashes for production, the images and CI, refreshed monthly with a 7-day wait, security fixes at once, and pip-audit in CI. The 7 days and the monthly refresh were the builder's values.
- **Prediction:** yes (80 %).
- **Peter:** "yes, I want this"
- **Score:** hit
- **Source:** Claude Code session 2026-12-02 (Opus 5.5)
- **Applies to:** #812

### 2026-12-02 · The dependency audit's results in public

- **Kind:** release/ops
- **Situation:** #812 checked the locked packages with pip-audit in a GitHub workflow, so its findings would show in the public repository. Its builder recommended accepting that, and the coordinating builder passed it on as the default.
- **Decision:** accepted the public audit as the default.
- **Peter:** objected.
- **Score:** miss. #814 moved the check to the server, reporting by email; its results never appear on GitHub.
- **Why it missed:** the builder's recommendation was passed on without applying the rule that security problems stay private until fixed.
- **Source:** Claude Code session 2026-12-02 (Opus 5.5)
- **Applies to:** #812, #814

### 2026-12-02 · How the monthly lock refresh opens its pull request

- **Kind:** release/ops
- **Situation:** for the monthly lock refresh to open a pull request, GitHub needs a repository setting or a token. Recommended the setting.
- **Prediction:** the repository setting (recommended; no confidence recorded).
- **Peter:** neither: the refresh pushes a branch and a person opens the pull request.
- **Score:** partial. A third way needs neither the setting nor a token.
- **Source:** Claude Code session 2026-12-02 (Opus 5.5)
- **Applies to:** #814

### 2026-12-02 · Work held until after a deploy

- **Kind:** process
- **Situation:** work that could run beside the day's other work was planned to start only after a deploy, twice.
- **Decision:** put the work after the deploy.
- **Peter:** "why after the deploy" · "why not in parallel"
- **Score:** 2 × miss
- **Why it missed:** work was put in sequence without a reason.
- **Source:** Claude Code session 2026-12-02 (Opus 5.5)
- **Applies to:** #812
- **Rule:** candidate: independent work runs in parallel; holding work back needs a reason

### 2026-12-02 · The model that writes the letters

- **Kind:** cost
- **Situation:** draft 4 of the letter prompt; which model writes the letters. Peter had earlier asked for Opus 4.5 himself.
- **Prediction:** Opus 5.5 (55 %).
- **Peter:** "leaning Opus 4.5 for now"; he also found that a single request wrote much better letters than the agent run.
- **Score:** miss
- **Why it missed:** the newer model was assumed to write better prose. Peter judged by the letters' voice, and had already shown which he liked.
- **Source:** Loore, node 202181, 2026-12-02 (Opus 5.5)
- **Applies to:** #847

### 2026-12-03 · A check for packages installed but not in the lock

- **Kind:** release/ops
- **Situation:** a follow-up to #814: a check for packages installed on the server that the lock does not list. The default was to build it.
- **Decision:** build the follow-up, as the default.
- **Peter:** "let's keep the 'infra as code' clean and not do the followup. If anything breaks, we should fix it with code, instead of working around it"
- **Score:** miss
- **Why it missed:** the check would have papered over drift between code and server. What to fix is the code path that causes the drift.
- **Source:** Loore, node 202233, 2026-12-03 (Opus 5.5)
- **Applies to:** #814, #819
- **Rule:** candidate: no checks that work around drift between code and server; fix it in code

### 2026-12-03 · An issue for a "stop bookmark sync" button

- **Kind:** process
- **Situation:** a button to stop the X bookmarks sync is missing. The default was to file an issue for it.
- **Decision:** file the issue, as the default.
- **Peter:** "disregard this"
- **Score:** miss
- **Why it missed:** every gap found was put up for filing without weighing whether anyone needs it.
- **Source:** Loore, node 202233, 2026-12-03 (Opus 5.5)
- **Applies to:** #819

### 2026-12-03 · The letter's closing written for a reader not yet signed in

- **Kind:** user-facing text
- **Situation:** test letters for a friend of Peter's (nodes 202235, 202236). Draft 4 of the prompt told the model to close with "sign in with X to read the rest" and a line about the profile.
- **Decision:** wrote the closing for a reader before sign-in.
- **Peter:** it makes no sense after sign-in, and it is "a technicality we don't want to be mentioned in the letter".
- **Score:** miss
- **Why it missed:** the closing was imagined only before sign-in; the letter is also read after it.
- **Source:** Loore, nodes 202235 and 202236, 2026-12-03 (Opus 5.5)
- **Applies to:** #847

### 2026-12-03 · Quotes as proof of reading

- **Kind:** user-facing text
- **Situation:** as in the entry before. The prompt had the letter quote the person's tweets at length, to show they had been read.
- **Decision:** quoted the person extensively.
- **Peter:** "I don't like the extensive quoting ... it replaces [understanding] with superficial observation"
- **Score:** miss
- **Why it missed:** quotes were used as proof of reading; understanding shows in what the letter says about the person.
- **Source:** Loore, nodes 202235 and 202236, 2026-12-03 (Opus 5.5)
- **Applies to:** #847

### 2026-12-03 · The join steps in the group closing

- **Kind:** user-facing text
- **Situation:** asked whether the closing of the letter with the group keeps the steps to join.
- **Prediction:** keeps them (70 %).
- **Peter:** kept them and edited their wording ("redact").
- **Score:** hit
- **Source:** Loore, nodes 202242 and 202243, 2026-12-03 (Opus 5.5)
- **Applies to:** #847

### 2026-12-03 · Letter drafts 5 and 6: wording

- **Kind:** user-facing text
- **Situation:** drafts 5 and 6 of the letter prompt and their test letters.
- **Decision:** the prompt's wording and rules as drafted.
- **Peter:** add why reflecting is good; no "not X, it's Y" ("Claudism"); "redact", not "cover"; no "decide later or never"; the group closing should lean on the other variant's.
- **Score:** miss
- **Why it missed:** patterns of model prose stayed in the prompt and the letters.
- **Source:** Loore, nodes 202242 and 202243, 2026-12-03 (Opus 5.5)
- **Applies to:** #847

### 2026-12-03 · News in Glean: a Glean of its own

- **Kind:** product scope
- **Situation:** the news Glean experiment (#817) was built overnight on defaults. Default: news is a separate Glean, not mixed into the tweet Glean.
- **Prediction:** accepts it for the experiment; wants them mixed eventually (60 %).
- **Peter:** three separate Gleans the person chooses from: People (Community Archive tweets), News (feeds and forums) and World risks.
- **Score:** hit
- **Source:** Loore, the news Glean's design nodes 202188 to 202216, 2026-12-02 and 2026-12-03 (Opus 5.5)
- **Applies to:** #817

### 2026-12-03 · News in Glean: scoring in batches

- **Kind:** cost
- **Situation:** Peter proposed scoring each article in a call of its own. Recommended 25 articles per call, with the top 150 going to a second step with fuller text.
- **Prediction:** accepts batches of 25 (70 %).
- **Peter:** batches of 25, with a short reason before each score: "it helps reasoning, as opposed to the reason being just post-rationalization".
- **Score:** hit
- **Source:** Loore, the news Glean's design nodes, 2026-12-03 (Opus 5.5)
- **Applies to:** #817

### 2026-12-03 · News in Glean: reading the article pages

- **Kind:** product scope
- **Situation:** the two-step read with the page text of the shortlisted articles, under conservative rules: robots.txt obeyed, no mirrors, the text never shown, kept 14 days. Building started at once.
- **Prediction:** accepts (80 %); may question how strictly robots.txt is obeyed.
- **Peter:** an honest user agent, robots.txt obeyed, no mirrors, the text used only as model input.
- **Score:** hit
- **Source:** Loore, the news Glean's design nodes, 2026-12-03 (Opus 5.5)
- **Applies to:** #817

### 2026-12-03 · News in Glean: Sentinel as a source

- **Kind:** product scope
- **Situation:** Sentinel's own selection of world developments as a source, read with Peter's access to it.
- **Prediction:** accepts (75 %).
- **Peter:** accepted, as the World risks Glean.
- **Score:** hit
- **Source:** Loore, the news Glean's design nodes, 2026-12-03 (Opus 5.5)
- **Applies to:** #817

### 2026-12-03 · News in Glean: grave developments without a link to intentions

- **Kind:** product scope
- **Situation:** the World risks prompt lets very grave developments through even when they link to none of the person's intentions.
- **Prediction:** accepted (70 %).
- **Peter:** kept for now; he is not sure about it.
- **Score:** hit
- **Source:** Loore, the news Glean's design nodes, 2026-12-03 (Opus 5.5)
- **Applies to:** #817

### 2026-12-04 · #824: the profile seeder's requests in slices

- **Kind:** reliability
- **Situation:** #824 made the hourly profile seeder send its requests in 15 MB slices, the limit the window path uses (#611), rather than one batch per user as the nightly digest does. Listed on train #825's node as a choice left as built.
- **Prediction:** accepts as built (80 %; #824's builder: 60 %).
- **Peter:** ticked the line and merged train #825.
- **Score:** hit
- **Source:** Loore, train #825's node 202272, 2026-12-04 (Opus 5.5)
- **Applies to:** #824, #825

### 2026-12-04 · The profile poller's next steps in slices

- **Kind:** reliability
- **Situation:** #824's builder found that the profile poller holds every collected item's next step until the end of its pass. Default: a follow-up pull request after the train.
- **Prediction:** wants the follow-up (85 %).
- **Peter:** ticked the line.
- **Score:** hit. Built as #832, in train #835.
- **Source:** Loore, train #825's node 202272, 2026-12-04 (Opus 5.5)
- **Applies to:** #832, #835

### 2026-12-04 · The web's news Glean wording as on the iPhone

- **Kind:** user-facing text
- **Situation:** the iPhone's wording for News and World risks gleanings ("articles from today", "Glean: News") differed from the web's. Default: the web takes the iPhone's wording unless Peter objects.
- **Decision:** the web takes the iPhone's wording, as the default.
- **Peter:** "yes pls"
- **Score:** hit
- **Source:** Loore, 2026-12-04 (Opus 5.5)
- **Applies to:** #827, #835

### 2026-12-04 · The iPhone Account line that pointed to the website

- **Kind:** UX
- **Situation:** the iPhone's Account screen had no switch for Glean, only a line pointing to the website. Default: the line stays.
- **Decision:** kept the pointer to the website.
- **Peter:** "add the switch to iPhone pls"
- **Score:** miss. Built as #828.
- **Why it missed:** a pointer to the web was taken as enough; he wants the missing control built.
- **Source:** Loore, 2026-12-04 (Opus 5.5)
- **Applies to:** #828, #835

### 2026-12-04 · The People Glean's missing cost row

- **Kind:** cost
- **Situation:** a billed People Glean call whose picks could not be saved left no cost row. The earlier default was to leave it; asked what it was, the builder recommended fixing it.
- **Decision:** left the gap, as the earlier default.
- **Peter:** "yes pls, fix"
- **Score:** miss. Fixed by #831.
- **Why it missed:** the gap was weighed as small; every billed call is to have its cost recorded.
- **Source:** Loore, 2026-12-04 (Opus 5.5)
- **Applies to:** #831, #835

### 2026-12-04 · Peter's new closing for the letter with the group

- **Kind:** user-facing text
- **Situation:** draft 10 of the letter prompt (reply 202286 to node 202255): Peter had written a new closing.
- **Prediction:** his new closing is used for the variant with the group (85 %).
- **Peter:** yes.
- **Score:** hit
- **Source:** Loore, node 202287 answering node 202286, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · The closing of the letter without the group

- **Kind:** user-facing text
- **Situation:** as in the entry before. For the letter without the group the builder picked a closing of its own.
- **Prediction:** he takes the builder's pick (50 %); his new closing for both (30 %); another wording (20 %).
- **Peter:** his closing for both. The letter does not say what Loore can do, so he asked for a new public section.
- **Score:** miss
- **Why it missed:** the two variants were given separate closings; his closing fit both once the letter says what Loore can do.
- **Source:** Loore, node 202287 answering node 202286, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Two paid drafts of the letter's opening

- **Kind:** cost
- **Situation:** for the new public opening, the builder made two paid model requests, reading Peter's remark of 2 December (a single request wrote much better letters than the agent run) as a rule for prose.
- **Decision:** had a model draft the opening, twice.
- **Peter:** "I don't like that rule. I meant it specifically for that case yesterday. I was expecting you to write it yourself, eventually to ask"
- **Score:** miss
- **Why it missed:** a remark about one case was generalised into a rule.
- **Source:** Loore, node 202290, and Claude Code session 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Two paid drafts of the opening: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "I was expecting you to write it yourself, eventually to ask"
- **Score:** miss
- **Why it missed:** the paid requests and the way of writing were both choices he expected to be asked about.
- **Source:** Loore, node 202290, and Claude Code session 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · The fuller opening as the base

- **Kind:** user-facing text
- **Situation:** two forms of the letter's new public opening: a fuller one naming what works today, with honest maturity, and a short hint with a link. Recommended the fuller one.
- **Prediction:** he takes the fuller version as the base (60 %).
- **Peter:** took it, editing it line by line.
- **Score:** hit
- **Source:** Loore, node 202290 answering node 202289, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · The profile line in the letter

- **Kind:** user-facing text
- **Situation:** as in the entry before. The line about the person's profile was moved before the reactions.
- **Prediction:** accepts the move (65 %).
- **Peter:** dropped the line entirely.
- **Score:** miss
- **Why it missed:** the line was kept and only moved; it was not needed at all.
- **Source:** Loore, node 202290 answering node 202289, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · What the opening left out

- **Kind:** user-facing text
- **Situation:** as in the entry before. The builder backed leaving out his vision, "luck surface area" and the name "intention markets".
- **Decision:** left them out.
- **Peter:** wants them in.
- **Score:** miss
- **Why it missed:** his own terms were judged as jargon for a stranger. He keeps them.
- **Source:** Loore, node 202290 answering node 202289, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Maturity as caveats

- **Kind:** user-facing text
- **Situation:** as in the entry before. The brief asked for exact statements of maturity in the opening, such as "That part is early".
- **Decision:** stated maturity as caveats.
- **Peter:** dropped them; maturity belongs in the framing, not in caveats.
- **Score:** miss
- **Why it missed:** honesty about maturity was written as a caveat after each claim.
- **Source:** Loore, node 202290 answering node 202289, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · The opening's first paragraph

- **Kind:** user-facing text
- **Situation:** the builder wrote the opening from Peter's notes (reply 202291), with the paragraph on what AI can already do first.
- **Prediction:** the order is accepted (65 %).
- **Peter:** kept it, adding a greeting and splitting the sentence on reflection after his introduction.
- **Score:** hit
- **Source:** Loore, node 202293 (his rewrite of the opening), 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · "Luck surface area" spelled out

- **Kind:** user-facing text
- **Situation:** as in the entry before. The opening spelled out the idea of "luck surface area" in plain words.
- **Decision:** used plain words for the term.
- **Peter:** the term itself, with a link to a tweet, in wording closer to his notes.
- **Score:** miss
- **Why it missed:** the builder replaced his term with its own wording although he had asked for the term.
- **Source:** Loore, node 202293, 2026-12-04 (Opus 5.5)
- **Applies to:** #847
- **Rule:** candidate: keep Peter's own terms and phrases, even where they read as jargon to the builder

### 2026-12-04 · The vision sentence

- **Kind:** user-facing text
- **Situation:** as in the entry before. The opening carried his vision in a softer sentence of the builder's.
- **Prediction:** kept as worded, with edits (60 %).
- **Peter:** rewrote it and brought back his own words.
- **Score:** miss
- **Why it missed:** his phrasing was softened as too strong; he wants it as he wrote it.
- **Source:** Loore, node 202293, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Quotes in two groups

- **Kind:** user-facing text
- **Situation:** as in the entry before. The opening's quotes stood in two groups.
- **Decision:** two groups.
- **Peter:** merged them under one heading.
- **Score:** miss
- **Why it missed:** the split added structure the short section did not need.
- **Source:** Loore, node 202293, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Peter's reply of 2 December left unanswered

- **Kind:** process
- **Situation:** Peter's reply 202179 (2 December, under node 202157) had three items: the opening leaned too much on AI progress; add his experience of holding space, with a tweet of a friend's; and which alpha testers' words to quote. None was answered or applied, and on 4 December the builder told him it had no testimonies, although it had drafted them itself in node 202157.
- **Decision:** worked from memory files and did not read its own earlier nodes in the thread.
- **Peter:** his three items in node 202179 stood unticked.
- **Score:** miss. Applied in reply 202292.
- **Why it missed:** before saying that something does not exist, the builder searched its notes but not its own nodes up the thread.
- **Source:** Loore, nodes 202179 and 202292, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Which tweet the luck term links to

- **Kind:** user-facing text
- **Situation:** Peter listed several tweets about "luck surface area" to link. Recommended the one tweet in his list that names and defines the term.
- **Prediction:** that tweet (45 %); a second one (30 %); the term's original post (25 %).
- **Peter:** chose another tweet from his list; its screenshots decided, which the builder could not see.
- **Score:** miss
- **Why it missed:** the choice was judged by text alone; the pictures that decided it were not visible to the builder.
- **Source:** Loore, node 202296 answering node 202294, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · The short luck sentence

- **Kind:** user-facing text
- **Situation:** as in the entry before. A short and a longer sentence on luck were offered.
- **Prediction:** the short form (60 %).
- **Peter:** took it; his rewording of "what I get from it" stayed close to the builder's suggestion.
- **Score:** hit
- **Source:** Loore, node 202296 answering node 202294, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · A second form of "That is how I found you"

- **Kind:** product scope
- **Situation:** the opening says how Loore found the person. The builder raised three times that this is false for people Peter chose himself, and offered a second form.
- **Prediction:** accepts that the sentence must be true per recipient, with a second form (85 %, and 80 % when asked again).
- **Peter:** no second form is needed: the letters are not sent to his friends; their public tweets are only test material, because he knows them.
- **Score:** miss
- **Why it missed:** the test letters were assumed to be sent; the concern was raised three times on that assumption.
- **Source:** Loore, node 202296, 2026-12-04 (Opus 5.5)
- **Applies to:** #847

### 2026-12-04 · Keyword search in batches

- **Kind:** product scope
- **Situation:** keyword search decrypts every row it reads and is open only to admins. Proposed, on Peter's own idea: newest first in batches, stop when the page is full or a time budget runs out, a "Search further" button, no total; web and iPhone.
- **Prediction:** go on as described (80 %).
- **Peter:** "Yes"
- **Score:** hit
- **Source:** Loore, node 202299, 2026-12-04 (Opus 5.5)
- **Applies to:** #844

### 2026-12-04 · Counting the rows a keyword search reads

- **Kind:** release/ops
- **Situation:** as in the entry before. Peter was asked to run a read-only snippet on production that counts the rows his own keyword search would read.
- **Prediction:** he runs it (70 %).
- **Peter:** ran it; the count was far smaller than assumed.
- **Score:** hit
- **Source:** Loore, node 202299, 2026-12-04 (Opus 5.5)
- **Applies to:** #844

### 2026-12-04 · One key per account, later

- **Kind:** privacy
- **Situation:** Peter asked for the pros and cons of key schemes. Recommended not building one key per account now, since the batched search covers his archive in two or three presses, and named its future reasons: deleting an account by destroying one key, and a path to a key only the person holds.
- **Prediction:** agrees to wait (75 %).
- **Peter:** asked about the audit property instead and left the scheme; he added that every decryption being auditable at the key provider was part of the original design.
- **Score:** hit
- **Source:** Loore, node 202303 answering node 202300, 2026-12-04 (Opus 5.5)
- **Applies to:** #844

### 2026-12-07 · First letters: the prompt outside git

- **Kind:** privacy
- **Situation:** the letter pipeline for production. The builder decided, and stated with defaults, that the letter prompt, the table of link previews and the pictures live as server data, not in git.
- **Decision:** kept all of the letter material out of git.
- **Peter:** the prompt goes into git, hidden from the Prompts page; the testimonials are public and consented; only the pictures from X stay out of git.
- **Score:** miss
- **Why it missed:** all of the letter material was treated as private.
- **Source:** Loore, node 202322, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · First letters: whose account pays for a letter

- **Kind:** cost
- **Situation:** as in the entry before. The cost of generating a letter was recorded on a system account.
- **Decision:** put the cost on a system account.
- **Peter:** on the invited person's account, as before.
- **Score:** miss
- **Why it missed:** the letter was seen as the founder's work; the cost of preparing an account has been recorded on that account.
- **Source:** Loore, node 202322, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · First letters: how many tweets a letter reads

- **Kind:** cost
- **Situation:** as in the entry before. A letter's generation read 800 of the person's tweets.
- **Decision:** 800 tweets.
- **Peter:** 400.
- **Score:** miss
- **Why it missed:** more material was assumed to make a better letter.
- **Source:** Loore, node 202322, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · First letters: exporting the prepared material again

- **Kind:** release/ops
- **Situation:** as in the entry before. The builder asked whether the prepared material had to be exported again for the letters. Its own notes already said that the reader had been fixed and no new export was needed.
- **Peter:** the question was not needed.
- **Score:** not scored: no prediction was written.
- **Source:** Loore, node 202322, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · Exporting again: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** asked Peter instead of deciding.
- **Peter:** the question was not needed.
- **Score:** miss
- **Why it missed:** the builder's own notes held the answer and were not read before asking.
- **Source:** Loore, node 202322, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · First letters: the reading record

- **Kind:** UX
- **Situation:** a list of what the letter page records about how a letter was read (opened, how far, which cards and links, the choice), for Peter.
- **Prediction:** accepts the list (85 %).
- **Peter:** accepted, with "unify with the Activity tab".
- **Score:** partial. The admin's existing Activity tab was not considered.
- **Source:** Loore, node 202324 answering node 202323, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · First letters: a privacy sentence on the reading record

- **Kind:** privacy
- **Situation:** as in the entry before. A sentence in the privacy text saying what is recorded.
- **Prediction:** accepts the sentence (70 %).
- **Peter:** yes, and it must cover the recording that already exists too.
- **Score:** hit
- **Source:** Loore, node 202324 answering node 202323, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · Intentions before the letter

- **Kind:** cost
- **Situation:** as in the entry before. Asked whether a prepared person's intentions are made before the letter.
- **Prediction:** yes (80 %).
- **Peter:** not a yes: he asked whether a cheaper version with windows and a merge exists. It did not; it was then tested and built (A.157).
- **Score:** partial
- **Source:** Loore, node 202324 answering node 202323, 2026-12-07 (Opus 5.5)
- **Applies to:** #846, #847

### 2026-12-07 · Cheaper intentions: a second round

- **Kind:** testing
- **Situation:** after a first comparison of cheaper intentions inside an approved cap of 5 USD, the builder asked for a second round with two fixes, under 1 USD.
- **Prediction:** yes (85 %).
- **Peter:** answered with objections to its design (no chaining; "2 windows" too specific) rather than yes or no.
- **Score:** partial
- **Source:** Loore, node 202329 answering node 202328, 2026-12-07 (Opus 5.5)
- **Applies to:** #846

### 2026-12-07 · Cheaper intentions: round 2 started without a new yes

- **Kind:** testing
- **Situation:** after his objections, the builder redesigned round 2 and started it inside the approved cap without a new yes. The redesign added the raw tweets to the merge, which Peter had not asked for.
- **Prediction:** he is fine with rounds started inside the cap (70 %).
- **Peter:** fine for the cost; about the design change: "You should have asked".
- **Score:** partial. The cap covers the cost, not a change of the design.
- **Source:** Loore, nodes 202332 and 202335, 2026-12-07 (Opus 5.5)
- **Applies to:** #846

### 2026-12-07 · Raw tweets in the merge: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before.
- **Decision:** decided without asking Peter.
- **Peter:** "You should have asked"
- **Score:** miss
- **Why it missed:** the approved cap was read as leave to change the design he had asked for.
- **Source:** Loore, node 202335, 2026-12-07 (Opus 5.5)
- **Applies to:** #846
- **Rule:** candidate: in a session with Peter, a change to the design he asked for, or extra samples, is asked first, even when cheap

### 2026-12-07 · Cheaper intentions: a third round

- **Kind:** testing
- **Situation:** asked for a third round without the raw tweets (about 0.60 USD). Default: no third round; file the issue as tested.
- **Prediction:** file the issue, no third round (55 %).
- **Peter:** yes to the third round.
- **Score:** miss
- **Why it missed:** the cost of a further round was weighed against waiting; he wanted the version he had asked for tested.
- **Source:** Loore, node 202332 answering node 202331, 2026-12-07 (Opus 5.5)
- **Applies to:** #846

### 2026-12-07 · The same prompt run twice: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before. In round 3 the same prompt was run twice, for a second sample.
- **Decision:** decided without asking Peter.
- **Peter:** "You should have asked"
- **Score:** miss
- **Why it missed:** an extra sample was taken as a detail inside the round; it changed what the round was.
- **Source:** Loore, node 202335, 2026-12-07 (Opus 5.5)
- **Applies to:** #846

### 2026-12-07 · Cheaper intentions without tweets

- **Kind:** product scope
- **Situation:** after round 3, recommended filing and building the cheaper intentions without the raw tweets.
- **Prediction:** yes (recommended; no confidence recorded).
- **Peter:** yes.
- **Score:** hit
- **Source:** Loore, node 202335, 2026-12-07 (Opus 5.5)
- **Applies to:** #846, #847

### 2026-12-07 · Cheaper intentions: on by default

- **Kind:** product scope
- **Situation:** the builder of the cheaper intentions listed under Needs Peter whether the new step is on by default, and recommended on.
- **Prediction:** on by default (the builder's recommendation; no confidence recorded).
- **Peter:** yes.
- **Score:** hit
- **Source:** Loore, 2026-12-07 (Opus 5.5)
- **Applies to:** #846, #847

### 2026-12-07 · Cheaper intentions: the windows' model for prepared accounts

- **Kind:** provider
- **Situation:** as in the entry before. The builder applied #687's rule for private writing and set the windows of accounts loaded from prepared material to Haiku, which would stay if Peter said nothing. The experiment had evaluated Luna.
- **Decision:** Haiku for those windows, as the default.
- **Peter:** Luna always, "same as what we evaluated".
- **Score:** miss
- **Why it missed:** a neighbouring rule changed the evaluated model, and the coordinating builder listed it without catching that. What an experiment evaluated is the specification.
- **Source:** Loore, 2026-12-07 (Opus 5.5)
- **Applies to:** #687, #846, #847
- **Rule:** candidate: what an experiment evaluated is the specification; a rule that changes it is raised, not applied

### 2026-12-07 · "Your letter" in the navigation bar

- **Kind:** UX
- **Situation:** the letter's builder kept a "Your letter" link in the navigation bar, asked with that default; the coordinating builder predicted he would want it out of the bar on the phone (55 %).
- **Decision:** kept the link in the navigation bar.
- **Peter:** remove it entirely; the person has the link in the invitation message.
- **Score:** miss. The coordinating builder's prediction went the right way.
- **Why it missed:** a way back to the letter was assumed to be needed in the app; the invitation message already gives it.
- **Source:** Loore, answer to node 202339, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · A deleted account's letter

- **Kind:** privacy
- **Situation:** as in the entry before. Asked whether the letter's parts on an invitation are emptied when its account is deleted.
- **Prediction:** yes (80 %).
- **Peter:** yes.
- **Score:** hit
- **Source:** Loore, answer to node 202339, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · Where the first message made ahead waits

- **Kind:** product scope
- **Situation:** a design question before building the first reflection: the first message and its audio, made ahead, are stored on the invitation and placed into the account when the person presses Reflect, instead of a thread made in the person's account when the invitation is made.
- **Prediction:** accepts storing them on the invitation (65 %).
- **Peter:** the thread is built in the person's account when the invitation is made, and "Not for me" deletes it.
- **Score:** miss
- **Why it missed:** placing content in an account before the person comes was avoided; Peter prefers the thread ready, with a clean way to remove it.
- **Source:** Loore, the first reflection's design node, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-07 · The first reflection's design: asked before building

- **Kind:** escalation
- **Situation:** as in the entry before. The design questions were asked before building rather than built on the best guess.
- **Decision:** asked Peter instead of deciding.
- **Peter:** answered at once with a third way and gave the go to build.
- **Score:** hit
- **Source:** Loore, the first reflection's design node, 2026-12-07 (Opus 5.5)
- **Applies to:** #847

### 2026-12-08 · Deleting at once under a declined invitation

- **Kind:** data safety
- **Situation:** the delete button under a declined invitation deletes at once, without the 30 days to undo. Asked whether that also holds for an account that existed before the letter and holds the person's own writing.
- **Prediction:** at once only when the account holds nothing of the person's own, otherwise the standard deletion with 30 days (70 %); at once for every account (25 %).
- **Peter:** chose at once only when nothing of the person's own is there.
- **Score:** hit
- **Source:** Loore, 2026-12-08 (Opus 5.5)
- **Applies to:** #850

### 2026-12-08 · Deleting at once: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before. Asked because two presses could irreversibly lose a used account's archive, a risk he might not have had in view; his instruction had been for "this case".
- **Decision:** asked Peter instead of deciding.
- **Peter:** chose the third option the question offered.
- **Score:** hit
- **Source:** Loore, 2026-12-08 (Opus 5.5)
- **Applies to:** #850

### 2026-12-08 · The waiting page's "Loore Beta" went live before the Beta

- **Kind:** user-facing text
- **Situation:** on 23 November Peter asked that the waiting page say "Loore Beta". #780 changed its text to "Thank you for signing up for the Loore Beta…", and it went live for everyone with train #787, before the Beta.
- **Decision:** shipped the text at the merge, with no switch.
- **Peter:** "both the page name and the Loore Beta should be marked as a miss - they are not too grave, but these should have gone to a beta release or should have been gated somehow - no need to fix this now"
- **Score:** miss. Nothing was changed.
- **Why it missed:** his wording was taken as a change for now. Beta-facing text goes live with the Beta, or behind a switch until then.
- **Source:** Claude Code session 2026-12-08 (Opus 5.5)
- **Applies to:** #780, #787
- **Rule:** candidate: Beta-facing wording, addresses and prices go live with the Beta, not at the merge to main

### 2026-12-08 · The waiting page's new address went live at the merge

- **Kind:** release/ops
- **Situation:** #847 moved the waiting page from `/alpha-thank-you` to `/beta-thank-you` (the old address still works). It went live for everyone at the merge, not behind `COHORT_V1`, and was not listed for Peter before the merge; it was named only when he asked about the iPhone build.
- **Decision:** changed the address for everyone at the merge.
- **Peter:** "both the page name and the Loore Beta should be marked as a miss - they are not too grave, but these should have gone to a beta release or should have been gated somehow - no need to fix this now"
- **Score:** miss. Nothing was changed.
- **Why it missed:** the address was seen as a technical detail of the dark feature, though everyone reaches the page.
- **Source:** Claude Code session 2026-12-08 (Opus 5.5)
- **Applies to:** #847

### 2026-12-08 · Logout ends only this device

- **Kind:** privacy
- **Situation:** with sign-ins that can be ended (#853), a plain Logout keeps ending only the device it is pressed on; "Sign out everywhere" is a button of its own.
- **Prediction:** accepts (80 %).
- **Peter:** accepted; #853 lists it among his decisions.
- **Score:** hit
- **Source:** Loore, the security nodes of 5 to 8 December, as recorded in #853 (Opus 5.5)
- **Applies to:** #853

### 2026-12-08 · "Sign out everywhere" signs this browser out too

- **Kind:** privacy
- **Situation:** as in the entry before. "Sign out everywhere" also ends the sign-in of the browser it is pressed in.
- **Prediction:** accepts (60 %).
- **Peter:** accepted; #853 lists it among his decisions.
- **Score:** hit
- **Source:** Loore, the security nodes of 5 to 8 December, as recorded in #853 (Opus 5.5)
- **Applies to:** #853

### 2026-12-08 · Daily caps on sign-in emails

- **Kind:** reliability
- **Situation:** sign-in emails get a daily cap per sender and one in total, both as settings, with the numbers the builder proposed.
- **Prediction:** accepts (65 %).
- **Peter:** accepted; #853 lists the numbers among his decisions.
- **Score:** hit
- **Source:** Loore, the security nodes of 5 to 8 December, as recorded in #853 (Opus 5.5)
- **Applies to:** #853

### 2026-12-08 · A failed fetch of fresh base images on staging

- **Kind:** release/ops
- **Situation:** staging deploys fetch fresh base images; a failed fetch stays a warning on the run. Asked as a default.
- **Prediction:** accepts (75 %).
- **Peter:** accepted; #853 lists it among his decisions.
- **Score:** hit
- **Source:** Loore, node 202360, as recorded in #853, 2026-12-08 (Opus 5.5)
- **Applies to:** #853

### 2026-12-10 · The clipper in the Chrome Web Store before the Beta

- **Kind:** product scope
- **Situation:** the design node on saving a reference from the phone (node 202370) asked whether the Chrome clipper goes into the Chrome Web Store before the Beta, Peter doing the store's steps.
- **Prediction:** yes (55 %).
- **Peter:** yes.
- **Score:** hit
- **Source:** Loore, node 202426 answering node 202370, 2026-12-10 (Opus 5.5)
- **Applies to:** #868

### 2026-12-10 · The iPhone share sheet before the Beta

- **Kind:** product scope
- **Situation:** as in the entry before. Recommended building the iPhone share-sheet extension for saving a reference after the Beta, because of its set-up risk.
- **Prediction:** "after the Beta" is accepted (60 %).
- **Peter:** wants it in the Beta "if at all possible".
- **Score:** miss. Built as #873.
- **Why it missed:** the set-up risk was used to defer it. For what removes friction in the core loop he prefers it in the Beta; the risk should be explained concretely.
- **Source:** Loore, node 202426 answering node 202370, 2026-12-10 (Opus 5.5)
- **Applies to:** #873

### 2026-12-10 · #852 inside the train or right after it

- **Kind:** release/ops
- **Situation:** #852 (Infer intentions) conflicted with the train and needed further checks and a review. Asked to merge the train first and #852 right after it as its own merge.
- **Prediction:** agrees (70 %).
- **Peter:** "no, it should be one train"
- **Score:** miss
- **Why it missed:** a faster first merge was weighed above one review. When he reviews and merges in one sitting, he prefers one train and one deploy, and waits for the last pull request.
- **Source:** Claude Code session 2026-12-10 (Opus 5.5)
- **Applies to:** #852

### 2026-12-10 · The issue card says the issue will be public

- **Kind:** user-facing text
- **Situation:** the card that files a GitHub issue from Loore did not say the issue will be public. Proposed saying so before the Beta.
- **Prediction:** yes (70 %).
- **Peter:** "yeah, we should fix that"
- **Score:** hit. Built as #871.
- **Source:** Loore, node 202435 answering node 202425, 2026-12-10 (Opus 5.5)
- **Applies to:** #871

### 2026-12-10 · A daily triage of issues filed from Loore

- **Kind:** process
- **Situation:** as in the entry before. Proposed a scheduled daily triage of issues filed from Loore during the Beta.
- **Prediction:** agrees (65 %).
- **Peter:** ticked the line.
- **Score:** hit
- **Source:** Loore, node 202435 answering node 202425, 2026-12-10 (Opus 5.5)
- **Applies to:** the Beta's issue triage

### 2026-12-10 · A card at the start of the free period

- **Kind:** product scope
- **Situation:** as in the entry before. Asking for a card at the start of the free period was treated as an open option, with a value to test.
- **Decision:** kept the card at the start as an option.
- **Peter:** he never wanted it ("looks scammy"): a card is asked only after the free period, when the person is told and offered the subscription; nothing converts by itself.
- **Score:** miss
- **Why it missed:** a common trial pattern was carried in as an option without checking it against what he had said.
- **Source:** Loore, node 202435 answering node 202425, 2026-12-10 (Opus 5.5)
- **Applies to:** #849
- **Rule:** candidate: Loore's free period never takes a card up front

### 2026-12-10 · An email for private feedback

- **Kind:** privacy
- **Situation:** no admin email existed for new private feedback. Offered one only on days with new feedback, counts only, at most one a day.
- **Prediction:** yes (75 %).
- **Peter:** first asked to forward each private feedback entry with a preview of its text. Told that the text would then leave Loore unencrypted, he chose an email per entry without the text, with a link to the admin panel.
- **Score:** miss. Built as #875.
- **Why it missed:** he wants to know about each entry when it arrives, not a daily count.
- **Source:** Loore, 2026-12-10 (Opus 5.5)
- **Applies to:** #875

### 2026-12-10 · Private feedback by email: the risk raised first

- **Kind:** escalation
- **Situation:** as in the entry before. Before building his first request, the builder raised that the feedback's text would leave Loore unencrypted.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "good point"
- **Score:** hit
- **Source:** Loore, 2026-12-10 (Opus 5.5)
- **Applies to:** #875

### 2026-12-10 · A public privacy page for the Chrome Web Store

- **Kind:** user-facing text
- **Situation:** the Chrome Web Store needs a public privacy page. Proposed one built from today's text plus a paragraph on the clipper.
- **Prediction:** yes (85 %).
- **Peter:** ticked the line.
- **Score:** hit
- **Source:** Loore, node 202438 answering node 202431, 2026-12-10 (Opus 5.5)
- **Applies to:** #872

### 2026-12-10 · The clipper's name in the store

- **Kind:** user-facing text
- **Situation:** as in the entry before. The store name stays "Loore Clipper".
- **Prediction:** keeps it (80 %).
- **Peter:** ticked the line.
- **Score:** hit
- **Source:** Loore, node 202438 answering node 202431, 2026-12-10 (Opus 5.5)
- **Applies to:** #868

### 2026-12-10 · Connecting the clipper by copying a token

- **Kind:** UX
- **Situation:** #868 prepared the clipper for the store. To connect it, a person turns on External references, creates a token and pastes it. The PR recommended accepting that for the alpha, with a one-click connect as separate work; the node for Peter (202431) did not raise it.
- **Decision:** left the token copy as the default.
- **Peter:** having read the PR: "one-click needed".
- **Score:** miss. Built as #874.
- **Why it missed:** set-up friction was weighed as acceptable for the alpha; the store brings strangers, and for them he wants it low.
- **Source:** #868 and Loore, node 202438, 2026-12-10 (Opus 5.5)
- **Applies to:** #868, #874

### 2026-12-10 · Connecting the clipper: asked or decided

- **Kind:** escalation
- **Situation:** as in the entry before. The item stood only in the PR's list, not in the node for Peter.
- **Decision:** decided without asking Peter.
- **Peter:** "one-click needed"
- **Score:** miss
- **Why it missed:** set-up friction for people who come through a store is his call; it belonged in the node.
- **Source:** #868 and Loore, node 202438, 2026-12-10 (Opus 5.5)
- **Applies to:** #868, #874

### 2026-12-10 · Before the start, only the letter and the first reflection

- **Kind:** product scope
- **Situation:** the design of the free period's dialog: before the period starts, only the letter and the first reflection are open; "Not now" returns there and the dialog comes again.
- **Prediction:** accepts (75 %).
- **Peter:** confirmed, and added a limit on the first reflection before the start.
- **Score:** hit
- **Source:** Loore, node 202443, 2026-12-10 (Opus 5.5)
- **Applies to:** #849, #878

### 2026-12-10 · The same free days for people who come uninvited

- **Kind:** product scope
- **Situation:** as in the entry before. People who sign up uninvited would get the same 14 days without a card, instead of today's trial with a card.
- **Prediction:** yes (70 %).
- **Peter:** "yes, I want this"
- **Score:** hit
- **Source:** Loore, node 202445, 2026-12-10 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · The first reflection's limit before the start

- **Kind:** cost
- **Situation:** Peter wrote on 10 December: "There should be some limit. 5 back and forth turns? 2 hours of user recorded time?". The builder proposed 6 of the person's turns and 1 hour, and built them, taking his silence as a yes.
- **Decision:** 6 turns and 60 minutes.
- **Peter:** expected his own values; confirmed 5 turns and 2 hours.
- **Score:** miss. Changed by #884.
- **Why it missed:** a number he had named was replaced by the builder's without an explicit yes.
- **Source:** #884 and Claude Code session 2026-12-11 (Opus 5.5)
- **Applies to:** #849, #878, #884
- **Rule:** candidate: a number Peter names is not replaced by the builder's without his explicit yes

### 2026-12-11 · A length cap on the first reflection for invited people

- **Kind:** cost
- **Situation:** a first reflection before the start could cost about 21 USD per account in the worst case, under 0.50 USD usually.
- **Prediction:** no cap on reply length for invited people, perhaps a prompt cap before the uninvited path opens (60 %).
- **Peter:** "the length cap needs to be there for both invited and not invited people"
- **Score:** miss
- **Why it missed:** "best product first" was weighed above a bounded worst case. For a cost with no bound he wants the cap for everyone.
- **Source:** #883, 2026-12-11 (Opus 5.5)
- **Applies to:** #878, #883

### 2026-12-11 · Paid test turns for the Android app's Voice

- **Kind:** cost
- **Situation:** testing Voice in the Android app needs a handful of paid turns (transcription, reply, speech) on the local stack as a test user, well under 1 USD.
- **Prediction:** yes (90 %).
- **Peter:** yes, with a ceiling of 2 USD and small models (GPT-6 Luna).
- **Score:** hit
- **Source:** Claude Code session 2026-12-11 (Opus 5.5)
- **Applies to:** the Android app

### 2026-12-11 · Sign in with X for accounts that use Apple or Google at X

- **Kind:** UX
- **Situation:** an X account that signs in to X only with Apple or Google cannot finish Sign in with X inside the iPhone or Android app, because X's popup is not shown there; the email link works. Default: left as is, no text added.
- **Prediction:** at least a one-line hint under Sign in with X before the Beta (60 %).
- **Peter:** "I want neither the line, neither the fix now"
- **Score:** miss
- **Why it missed:** the pattern that a case left silent gets corrected was applied; here nothing is wanted until a real person meets it.
- **Source:** Claude Code session 2026-12-11 (Opus 5.5)
- **Applies to:** #881

### 2026-12-11 · The audio of the uninvited person's question

- **Kind:** UX
- **Situation:** #883 gives people who sign up uninvited a prepared first question. The default offered was the question as text only; the PR's builder predicted that Peter would approve making its audio once with the replies' voice (60 %).
- **Decision:** text only, as the default.
- **Peter:** "yes pls" to the audio.
- **Score:** miss
- **Why it missed:** the audio's small cost and an after-deploy step were weighed against it; the question is spoken everywhere else.
- **Source:** Loore, node 202518, 2026-12-11 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · The iPhone points to the browser for the question

- **Kind:** product scope
- **Situation:** as in the entry before. On the iPhone, the question showed on a plain screen saying to answer it in Loore in a browser.
- **Prediction:** the browser sentence is kept for now (60 %).
- **Peter:** "for now this is ok, but if we decide to go with the AppStore, then this will need to change"
- **Score:** hit
- **Source:** Loore, node 202518, 2026-12-11 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · The model of an uninvited person's first reflection

- **Kind:** cost
- **Situation:** asked whether an uninvited person's first reflection before the start runs on the provider's default model, and an invited person's on their own model.
- **Prediction:** he takes that split (55 %); the person's own model for both (30 %); the default model for both (15 %).
- **Peter:** changed the flow: "uninvited users should get the decision to start free period right after they sign up. The cost of the first reflection is not that high in expectation, but it should count towards their free limit"
- **Score:** miss
- **Why it missed:** only ways to bound the cost were offered. When a bound gets complicated, he moves the cost under an existing limit.
- **Source:** Loore, node 202520 answering node 202519, 2026-12-11 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · The prepared question after the start

- **Kind:** UX
- **Situation:** as in the entry before. With the new flow, the prepared question is still shown once the free period has started.
- **Prediction:** yes (80 %).
- **Peter:** ticked the line.
- **Score:** hit
- **Source:** Loore, node 202521, 2026-12-11 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · "Not now" on an uninvited person's dialog

- **Kind:** UX
- **Situation:** as in the entry before. "Not now" leaves the person at the choice between the dialog and the subscribe page.
- **Prediction:** accepts (75 %).
- **Peter:** ticked the line.
- **Score:** hit
- **Source:** Loore, node 202521, 2026-12-11 (Opus 5.5)
- **Applies to:** #883

### 2026-12-11 · External references on for existing accounts too

- **Kind:** privacy
- **Situation:** Peter considered turning External references on for everyone. Recommended on by default for new accounts, existing accounts keeping their setting and being asked.
- **Prediction:** he wants it on for existing accounts too, without a question (60 %).
- **Peter:** "only to those that have not selected their provider as only Anthropic. So this is fine, I want to turn it on for existing accounts as well"
- **Score:** hit. The recommendation was not taken: the search index already leaves out accounts kept to one provider.
- **Source:** Loore, node 202511, 2026-12-11 (Opus 5.5)
- **Applies to:** #887

### 2026-12-11 · A terms paragraph before External references go on

- **Kind:** user-facing text
- **Situation:** as in the entry before. Saved references processed for everyone need a paragraph in the terms first.
- **Prediction:** accepts (75 %).
- **Peter:** wanted, as an addition to the legal pages for the Beta.
- **Score:** hit
- **Source:** Loore, node 202511, 2026-12-11 (Opus 5.5)
- **Applies to:** #660, #887

### 2026-12-11 · Whether an account was used, no longer read from External references

- **Kind:** privacy
- **Situation:** as in the entry before. The signal that a person has used an account read the External references switch; fixing it was offered as the builder's matter.
- **Prediction:** accepts that the builder fixes it (90 %).
- **Peter:** "that was a bad choice, tying these two unrelated things together. Yes, we need to check some other way whether an account has been used"
- **Score:** hit
- **Source:** Loore, node 202511, 2026-12-11 (Opus 5.5)
- **Applies to:** #887

### 2026-12-11 · #701: the External references switch counted as use of an account

- **Kind:** privacy
- **Situation:** #701 deletes prepared accounts that nobody claims (#685) and keeps any account with a sign of use. Among those signs it counted External references switched on. Traced from Peter's answer on #887.
- **Decision:** counted the switch as a sign that a person used the account.
- **Peter:** "that was a bad choice, tying these two unrelated things together. Yes, we need to check some other way whether an account has been used"
- **Score:** miss. #887 removes the switch from the signs of use.
- **Why it missed:** any setting turned on was read as a person's act. This switch says nothing about use, and it is to be on for everyone.
- **Source:** Loore, node 202511, 2026-12-11; the choice was #701's builder's (Opus 5.5)
- **Applies to:** #685, #701, #887

### 2026-12-11 · The Log's plus for everyone

- **Kind:** UX
- **Situation:** Peter asked for a plus on References (save a reference) and on the Log (write a new entry, taken out of the ⋮ menu). Recommended the Log's plus for craft mode only; no prediction was written before asking.
- **Prediction:** the Log's plus for craft mode only (recommended; no confidence recorded).
- **Peter:** "everyone, but what opens should depend on whether craft mode is on, or not. If yes, it's the same as now. If not, a simplified view without the privacy, ai usage, agentic reply, and auto-generate should be shown. The choices should be prefilled as they are prefilled now"
- **Score:** miss
- **Why it missed:** writing a new entry was kept behind craft mode. He opens features to everyone with a simpler form.
- **Source:** #885, 2026-12-11 (Opus 5.5)
- **Applies to:** #885

### 2026-12-11 · The plus on the web only

- **Kind:** product scope
- **Situation:** as in the entry before. Recommended the plus on the web only for now.
- **Prediction:** web only for now (recommended; no confidence recorded).
- **Peter:** "all three - web, iphone, android"
- **Score:** miss
- **Why it missed:** when he asks for a change in the interface he means every client.
- **Source:** Claude Code session 2026-12-11 (Opus 5.5)
- **Applies to:** #885, #886

### 2026-12-11 · Legal pages: where the definitions go

- **Kind:** user-facing text
- **Situation:** the second round of the legal wording for saved references and External references. Proposed placing the definitions in Terms section 7 and Privacy section 2.
- **Prediction:** accepts (70 %).
- **Peter:** ticked every line without a reply.
- **Score:** hit
- **Source:** Loore, nodes 202512 and 202514, 2026-12-11 (Opus 5.5)
- **Applies to:** the Beta's legal pages (#660)

### 2026-12-11 · Legal pages: "AI usage" named in section 7

- **Kind:** user-facing text
- **Situation:** as in the entry before. Naming the setting "AI usage" in section 7 so that his sentence works.
- **Prediction:** accepts (80 %).
- **Peter:** ticked every line without a reply.
- **Score:** hit
- **Source:** Loore, nodes 202512 and 202514, 2026-12-11 (Opus 5.5)
- **Applies to:** the Beta's legal pages (#660)

### 2026-12-11 · Legal pages: a reference written by someone else

- **Kind:** user-facing text
- **Situation:** as in the entry before. The definition of a reference as written by someone else, with no separate wording for his own saved tweets.
- **Prediction:** no separate wording (75 %).
- **Peter:** ticked every line without a reply.
- **Score:** hit
- **Source:** Loore, nodes 202512 and 202514, 2026-12-11 (Opus 5.5)
- **Applies to:** the Beta's legal pages (#660)

### 2026-12-11 · "This entry will be public" in the simple form

- **Kind:** privacy
- **Situation:** in the simplified write form, the privacy chosen earlier with craft mode on still applies, without being shown. Default: as he asked, no line; the web builder predicted he would keep that (55 %).
- **Decision:** no line, as the default.
- **Peter:** "yes pls" to one line, "This entry will be public", when the entry is not Private.
- **Score:** miss
- **Why it missed:** his request to hide the controls was read as covering their effects too. When a hidden value can publish, he wants it shown.
- **Source:** #885, 2026-12-11 (Opus 5.5)
- **Applies to:** #885

### 2026-12-11 · A PDF by someone else on the iPhone

- **Kind:** product scope
- **Situation:** the web's "Save a reference" takes a PDF someone else wrote. Default for the iPhone: not built now.
- **Decision:** not built now, as the default.
- **Peter:** "that's a bad default, pls mark it as a miss — we want the phone apps to mirror the web apps"
- **Score:** miss. Built as #888.
- **Why it missed:** the iPhone was treated as following the web later. The phone apps get the web's features in the same round.
- **Source:** Claude Code session 2026-12-11 (Opus 5.5)
- **Applies to:** #885, #888
- **Rule:** candidate: the phone apps mirror the web apps; "web only" is not a default

### 2026-12-11 · One's own tweets from the Community Archive

- **Kind:** product scope
- **Situation:** a Community Archive fetch of one's own handle on References saved one's own tweets as references, outside the profile. Recommended: on Import, "Your tweets from the Community Archive" as one's own entries, and a fetch of one's own handle on References pointing there.
- **Prediction:** he wants the path on Import (60 %); later, yes, as a follow-up pull request (70 %; 65 %).
- **Peter:** "yes, but we need to explain the choice. Importing them as ones entries makes them go into the user profile, etc. While as references it only allows them to be searched and referenced"
- **Score:** partial. The recommendation was taken; explaining the choice to the person was his addition.
- **Source:** #890, 2026-12-11 (Opus 5.5)
- **Applies to:** #870, #890

### 2026-12-11 · "Experimental" in the External references text

- **Kind:** user-facing text
- **Situation:** the Account page's text for External references ended with "Experimental."; the builder's default kept it.
- **Decision:** kept the word.
- **Peter:** "It's no longer experimental, I've been using it for months"
- **Score:** miss
- **Why it missed:** the label was left as found rather than checked against how long the feature has been in use.
- **Source:** #887, 2026-12-11 (Opus 5.5)
- **Applies to:** #887

### 2026-12-11 · Connect X after Disconnect X on the iPhone

- **Kind:** reliability
- **Situation:** #881's reviewer suspected that the iPhone's other X flows had the same known cause as the Sign in with X failure it fixed. Default: change them only if they failed for Peter.
- **Decision:** waited for his device check.
- **Peter:** "disconnect X -> connect X fails the same way. Pls fix"
- **Score:** miss. Fixed in #881.
- **Why it missed:** flows with the same known cause should have been fixed together instead of waiting for a check on a device.
- **Source:** #881, 2026-12-11 (Opus 5.5)
- **Applies to:** #881

### 2026-12-11 · The website on the iPhone's Home Screen

- **Kind:** product scope
- **Situation:** proposed that people invited to the Beta use the web only, adding the website to the iPhone's Home Screen.
- **Prediction:** agrees (70 %).
- **Peter:** "home screen on iPhone doesn't work well… not recommend it anywhere"
- **Score:** miss
- **Why it missed:** the Home Screen web app was assumed to be a fair stand-in for the app.
- **Source:** Loore, node 202524, 2026-12-11 (Opus 5.5)
- **Applies to:** the Beta on the iPhone
- **Rule:** candidate: never recommend adding the website to the iPhone's Home Screen

### 2026-12-11 · A hint to Connect X for accounts without an X account

- **Kind:** UX
- **Situation:** an account that Loore knows no X account for sees no Community Archive card on Import. The default offered: no card and no line.
- **Prediction:** he wants one line pointing to Connect X on the Account page (60 %; #890's builder: 55 %).
- **Peter:** "yes pls"
- **Score:** hit. The default offered was the wrong one to offer.
- **Source:** Loore, state node 202515, 2026-12-11 (Opus 5.5)
- **Applies to:** #890

### 2026-12-11 · How many people the outreach selection reports on

- **Kind:** product scope
- **Situation:** refreshing the selection of Community Archive accounts to invite. Default: 50 reports.
- **Prediction:** accepts or raises it, 60 % that he accepts.
- **Peter:** "open to running much more", with no fixed number: the cut-off is left to the builder's judgement of signal and noise, also looking at people ranked low.
- **Score:** miss
- **Why it missed:** a fixed count was set as a cost bound; he wants the cut-off set by what the results show.
- **Source:** Loore, node 202549, 2026-12-11 (Opus 5.5)
- **Applies to:** the selection of accounts to invite

### 2026-12-11 · New lab profiles for the outreach selection

- **Kind:** cost
- **Situation:** as in the entry before. Default: no new lab profiles without his word.
- **Prediction:** he allows a bounded budget of about 20 to 50 USD (65 %).
- **Peter:** allowed them, with no budget named; the builder set itself 50 USD.
- **Score:** hit
- **Source:** Loore, node 202549, 2026-12-11 (Opus 5.5)
- **Applies to:** the selection of accounts to invite

## Decided by the builder

Choices that agents flagged in PRs and that the builder decided because a rule above already covers them (Peter, 2026-10-02: decide what the log supports, raise only real judgement calls). Each is also recorded on its PR, or in the session where Peter asked. The Decided column holds only the builder's part; a rule or decision of Peter's goes in the Rule column. Questions raised to Peter instead are not listed; his answers become entries. Model is the model that wrote the PR (its Co-Authored-By line). Result is "accepted by merge (PR #N, date)" once the PR has merged and Peter didn't correct the choice, "pending" until it merges, and "corrected → entry <title>" when he overrules it; the entry is then scored as a miss.

| Date | PR | Kind | Choice | Decided | Rule | Model | Result |
|---|---|---|---|---|---|---|---|
| 2026-10-02 | #406 | reliability | How often to email about one failing provider account | At most every 6 h per cause, as a setting | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #406 | reliability | A paid batch is refused for an account reason while polling | Keep polling until the cap | Prevent the failure where possible | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #409 | UX | How often finished recent-context batches are collected | Every 60 s | Latency counts as quality | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #401 | UX | A newcomer's first session and the updates window | `/welcome` skips the whole session | A newcomer reflects first | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #401 | product scope | What counts as the user's own entry | Session prompts, link nodes and deleted entries don't count either | Only entries written in Loore count; imports don't (Peter, 2026-10-01) | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #403 | product scope | iPhone only or iPhone and iPad | iPhone only | The design document | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #404 | provider | A chat reply is sent with a read-only model | Refused with a plain message. The first decision (run it on the chat default) was wrong: the review showed it can switch the provider | Never change providers, not even as a fallback | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #405 | testing | What counts as a dropped pick | Both kinds of picks Loore can't show | An empty Read is a good result | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #408 | UX | A failed auto-generate hides LLM Response outside Read | Follow-up issue #416 | Show the choices | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #413 | privacy | Admin-only guard, dry run, missing-items count in the todo-merge comparison | Kept | Experiments run on Peter's data; cost is his call | Opus 5.5 | accepted by merge (PR #413, 2026-10-06) |
| 2026-10-02 | #414 | data safety | The profile note says "keep what they wrote" | Kept | The user's edit wins | Opus 5.5 | corrected → entry A profile edit is a new version, kept until new writing contradicts it |
| 2026-10-02 | #417 | data safety | The todo merge rewords items or moves them out of the section the user named | Keep wording; new items copied word for word; the named section is created if missing | The user's edit wins | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-02 | #415 | data safety | Purging an AI or system account | Refused | None needed: purging one would delete every AI reply in Loore | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-02 | #415 | privacy | Cost rows after a purge | Response ids, request refs and prompt-prefix hashes are cleared as well | Cost records are kept in anonymous form (Peter, 2026-10-02) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-06 | #443 | data safety | Todo merge as edits: which sections change the list | Only New Tasks and Completed; Note, Issue and Priority Order don't | Extends Peter's "yes" on Priority Order | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-06 | #443 | data safety | Todo merge as edits: when a full rewrite is allowed | Only when the list has no tasks (nothing to anchor on); otherwise edits only | The user's edit wins | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-06 | #443 | data safety | Todo merge as edits: a check after the edits are applied | Every previous line is kept with its text, only [ ] to [x] may change; one retry, then fail. This differs from the proposal-wording check Peter leaned against. It sits in one removable function and the evaluation measures how often it fires | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-06 | #433 | reliability | A cut-off merge output | Fails with nothing saved; the message says to ask for the update again, since the card has no retry (#434) | Problems show | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-06 | #431 | release/ops | Running the comparison script on prod | From a separate worktree with `.env.production` symlinked, never by checking out a branch in the live app folder (the merge prompt file is read on every call) | Experiments run on Peter's data; he starts any run on prod | Sonnet 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #458 | reliability | A remuxed iPhone batch file still reports a wrong length | Rebuild it from the decoded audio (0.5 s tolerance, AAC 64 kbps), only for files that are already wrong | Fix the root cause, keep a fallback where the cause is outside our control | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #459 | privacy | Addresses in the browser's error reports (page, Referer, API calls, navigation, stack-frame files) | Query and fragment removed everywhere the SDK puts an address; paths kept | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #459 | privacy | Console breadcrumbs from the browser | Dropped at every level, `console.error` included | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #459 | privacy | How click and key-press breadcrumbs describe an element | Tag, id and classes only, no attribute values | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #459 | privacy | `extra` on browser events | Dropped from every event | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #459 | privacy | A request body or query string on a browser event | Dropped, although the SDK attaches neither today, so a later integration can't add them | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-09 | #462 | cost | Where to strip trailing whitespace from the system block | In both the pre-warm's render and the reply's inline render | The pre-warm and the reply send byte-identical prefixes (#187, #192) | Opus 5.5 | accepted by merge (PR #462, 2026-10-09) |
| 2026-10-09 | #462 | cost | System-prompt renders cached before the fix, which may end in a newline | Render cache key v2 to v3: one extra system-prompt write for each thread active across the deploy, once | Fix the root cause | Opus 5.5 | accepted by merge (PR #462, 2026-10-09) |
| 2026-10-09 | #463 | reliability | What the pre-warm's "finished" signal carries | Its outcome (done, failed, or skipped with the reason), written to the worker log with each wait | Problems show | Opus 5.5 | accepted by merge (PR #463, 2026-10-09) |
| 2026-10-09 | #463 | reliability | Redis can't be read when the reply checks for the signal | No wait, a warning in the log, the reply goes ahead | Latency counts as quality; problems show | Opus 5.5 | accepted by merge (PR #463, 2026-10-09) |
| 2026-10-09 | #463 | UX | A reply on a different model from the one pre-warmed | Gets no wait (cannot happen today) | Latency counts as quality | Opus 5.5 | accepted by merge (PR #463, 2026-10-09) |
| 2026-10-09 | #463 | reliability | How often the reply checks, and how long the signal is kept | Every 0.2 s; signal kept 1 h, longer than finalize's wait for the last chunks (up to 10 min); the 10 s maximum is a setting and 0 turns the wait off | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #463, 2026-10-09) |
| 2026-10-09 | #473 | cost | Which Glean turns run live | Every read turn, except `/read/start` and the batch rerun | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | What a click on Glean does | Always creates the reply | Latency counts as quality | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | The label of the action | Stays "Glean" | Peter named the card (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | Where the menu entry for Glean shows | On every own entry, not on system prompts, pending entries or AI None | candidate: actions show where they can run | Opus 5.5 | corrected → entry Glean and its picker on the Glean entry too |
| 2026-10-09 | #473 | UX | Voice Glean while the reply is still coming | Disabled until the reply lands; opens the thread on finish or failure | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | release/ops | The Glean route with the switch off | 403 | Dark features stay dark | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | product scope | The per-user Glean switch's default | Computed live from six kinds of data (Community Archive, X and others) | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | testing | Opening a reference page | Does not count as a read | Only a shown Read counts as opened (#405) | Opus 5.5 | corrected → entry Opening a reference page marks it read |
| 2026-10-09 | #473 | data safety | The name of a quoted author | Filled onto the user's own tweet row | The user's edit wins | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | release/ops | The backfill for those names | A script, run by hand | No heavy scripts on the prod VM | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | Prompt titles | "Glean" | Peter named the card (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | release/ops | Environment variable names | `GLEAN_*` | candidate: names follow the product name | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | Why a pick appears | "chosen for what you said" | candidate: say what happened in the user's words | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | A changelog entry while the feature is dark | None | Dark features stay dark | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | A way out of a gleaning | "Back to Home" under it | candidate: every screen has a way home | Opus 5.5 | corrected → entry No "Back to Home" under a gleaning |
| 2026-10-09 | #473 | privacy | Reads for non-admins | Only through Glean (typed `{ca_tweets}`, read-prompt text, `/read/start` admin-only) | Experiments run on Peter's data; admin tools stay admin tools | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | cost | Who picks a non-admin's Glean model | The server always picks; no reuse of an earlier read's model | Cost is Peter's call | Opus 5.5 | corrected → entry A model picker for Glean users |
| 2026-10-09 | #473 | reliability | A glean when the provider or the setting can't be resolved | Refused | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | privacy | Admin model choice | Only under the admin's own node | Admins never read content via the API | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | provider | The Glean picker's default provider | The user's own closest AI reply in the thread, else the account model, else the server default | A user's model is theirs | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | provider | An earlier same-provider read of the user's own | Kept as the default; a cross-provider pick never becomes a default | A user's model is theirs | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | Voice and the menu entry | No picker; they use the default | One behaviour across clients | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | The abandon race in account deletion (review finding) | Fixed in the PR | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | Privacy and text findings from the review | Fixed in the PR | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | A 300 s public cache for other thread replies, and "taken" / "reserved" usernames | Left as they are | candidate: findings that break no promise are left | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #466 | testing | An extra test the review asked for | Left out | candidate: findings that break no promise are left | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #467 | UX | An icon finding | Fixed | Fix the root cause | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #468 | process | A content hunk in the PR, and a follow-up | Hunk reverted; #470 filed | One PR, one purpose | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #469 | reliability | A one-request race | Left; follow-up #477 | candidate: findings that break no promise are left | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #472 | reliability | `status_reported` and two lower findings | `status_reported` fixed; the others go to #477 | Fix the root cause | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #415 | privacy | Which X tokens are revoked at deletion | Access and refresh token; an expired access token is skipped | Deletion for every account | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | reliability | How the revoke call is sent | `client_id` in the body and Basic auth | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | reliability | Errors from the revoke call | Logged as an error, as a warning when X already refused; the outcome is not stored | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | reliability | The revoke call's timeout | `X_REVOKE_TIMEOUT_SECONDS` = 10 (a heuristic) | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | user-facing text | "restore" or "recover" | "restore" in the app's sentences (it is the button), "recover" in the terms; admin texts keep "hidden" | candidate: the app's words follow its buttons | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | user-facing text | The terms sentence "contact us… manually" | Dropped | candidate: user-facing text says what happens | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #482 | user-facing text | The emails about a deleted account | "Your Loore account is deleted" and "Your Loore account is deleted forever" | candidate: user-facing text says what happens | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | Revoking the X sign-in token (OAuth 1.0a, `oauth/invalidate_token`) | A sibling helper with the same 10 s timeout; revoked when the user's own deletion is scheduled (for email accounts at the link confirmation); the X id must match; an expired token is skipped; a 401 is a warning | Deletion for every account | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | The X sign-in token after the revoke | Dropped from the session whatever the outcome | Deletion for every account | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | user-facing text | The X note in the deletion dialog | Two texts (revocable, not revocable); the bookmark text wins when both apply; the different-browser case is covered by the fallback sentence | candidate: user-facing text says what happens | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #488 | reliability | What a provider refusal does | The same backoff as a cut-off output (#368); no new retry | Problems show | Sonnet 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #488 | reliability | A partial text before a refusal | Dropped | Problems show | Sonnet 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #488 | reliability | A refusal in a digest or a poll draft | Follows the existing empty-result path | Fix the root cause | Sonnet 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #489 | release/ops | The dashboard card fields | Removed entirely, with no `?cards` flag, because no client reads them | Fix the root cause | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #489 | release/ops | The pagination keys of those fields | Removed with them | Fix the root cause | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #489 | release/ops | Decrypting the profile on every app load | Left as a follow-up ("Not in this PR") | One PR, one purpose | Opus 5.5 | corrected → entry The app load no longer decrypts the profile |
| 2026-10-09 | #491 | data safety | Editing a deleted thread's start node (#480) | The same 410, check and lock as `POST /nodes/` | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #491 | UX | The order of the 410 and the AI-usage check | 410 first | Problems show | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #491 | data safety | Which nodes are checked | Only the start node | candidate: check where the user's words enter | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #491 | product scope | Text mode, recording save, streaming draft and save-as-node routes | Left as they are (the user's own words; #480's reasoning for text mode) | One PR, one purpose | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #491 | UX | The notice when the node is gone | A toast like LLM Response, the existing 8 s | Reuse form patterns | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | reliability | Two todo merges for one user at once | A per-user database advisory lock; waits `TODO_LOCK_WAIT_SECONDS` = 10, then answers 503 `todo_busy` | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | A merge's edits when the list changed in between | Re-applied to the newest list: exact once, ignoring checkboxes once, else fail with "Apply again" | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | A tick the user made during a merge | The user's tick wins over the merge's checkbox | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | A whole-list merge when the list changed | Fails | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | UX | The editor on a version conflict (409) | "Save mine anyway" or "Show the newest list"; the text is kept (Copy, Discard) | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | Reverting a todo version | Takes the lock, with no version check | candidate: a revert is the user's explicit choice | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | A save without `base_revision` | Saves as before | Do not break older clients | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | reliability | The iPhone on a 409 | Retries once | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | reliability | The running-check of #472 | Uses `human_owner_id` | Fix the root cause | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | data safety | Which lines a merge may change (review fix) | Only the same lines as in the list the model saw (look-alike copies counted in order, only if none changed); otherwise nothing is saved and "Apply again" shows | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #492 | UX | Editor texts kept after a conflict (review fix) | They accumulate until discarded, numbered | The user's edit wins | Opus 5.5 | accepted by merge (PR #497, 2026-10-09) |
| 2026-10-09 | #493 | UX | Gleaning from the Voice screen | Pushed over it; Back returns and the Live Activity stays | One behaviour across clients | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | reliability | A lock-screen glean | Waits for the server's accept, then may suspend; opens at the next launch; a notification on failure | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | product scope | The admin Read card in the app's home | Removed | Admin tools stay admin tools | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | user-facing text | The Glean card's question in the app | "What's on your mind?" (no newcomer question in the app yet) | One behaviour across clients | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | UX | The Text Mode button | Shown without the Glean flag | Dark features stay dark | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | UX | Sizes and timings in the app | 2 s poll, 150 × 44 pt button, 520 / 560 pt cards, title shrinks to 80 % | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | reliability | How long a glean may wait (review fix) | Counts only in the foreground; one more status check before giving up | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | UX | The conversation when a gleaning opens (review fix) | Always moves under the gleaning | One behaviour across clients | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #493 | user-facing text | The lock-screen card after accept (review fix) | "Gleaning · Open Loore to read it when it's ready", no buttons | candidate: user-facing text says what happens | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | The recent-context batch table that main added after the purge was written | The purge takes the user's items out of it under the collector's lock, and the collector reads a job's items after its claim | The purge leaves nothing of the user's (#268) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | reliability | A purge run that still finds the user's rows, files or batch items at the end | The run fails and is retried, then the job is marked failed; it is never reported done | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | What "hidden" covers in an account's grace period | Signed out everywhere, sign-in links and API tokens stop working, public pages, sitemap and Commons answer 404, other members see its public entries as deleted, background jobs skip it | Deletion: hidden at once (Peter, 2026-10-02) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | How an email account confirms its deletion | A mailed link, accepted only inside the account's own session from a page with both choices; an account without email confirms with the typed username | The #260 email-change pattern; the issue's "email / re-login confirmation" | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | UX | A waiting "Delete all my writing" when the account is deleted | Becomes the account deletion, due on the account's date; restoring cancels both; the dialog says so | Show the choices; 30 days of grace for an account | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | data safety | Restoring after the deletion has started | Refused; the restore page says it can no longer be undone | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | A deleted account's usernames | Current and former handles reserved for 365 days, then forgotten | #253's impersonation reasoning, bounded because a handle can identify a person; every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | The account's tombstones in other users' threads after the deletion | Moved to `loore-erased`, the account of the anonymised cost rows | Other users' replies are kept (#415) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | Emails around an account deletion | The confirmation link, "will be deleted" with how to restore, and "has been deleted" to the address the account had | The issue's confirmation email; an erasure request gets an answer | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | data safety | Admin "Purge data" on an account scheduled for deletion | Refused (409) instead of bringing the account deletion forward | Show the choices | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | reliability | References to the account left after the identity layer | Counted from the schema; anything left fails the run and the user row stays | Problems show; verify by counting (#268) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | privacy | AI replies stored before replies had a human owner, when their owner deletes the account | The request sets their owner by the purge's rule (the nearest entry above them is the user's), so they are hidden with the account; a restore keeps the owner | Fix the cause, not the symptom; no global backfill | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | data safety | Signing in to an account an admin deleted, before the deletion has started | No restore: an admin's deletion has no grace period; only the user's own request can be restored | Deletion: the grace period is for the user's own request; the admin action runs at once (#415) | Opus 5.5 | corrected → entry The admin purge works like the user's own deletion |
| 2026-10-09 | #490 | privacy | What other viewers of a thread see of the owner's reading | No read-window line at all; the counts all derive from the owner's marks | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #490 | privacy | Quote read marks | Owner-only on every node | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | privacy | When the todo merge runs from a proposal | Only on the user's own live AI reply that carries the proposal (`utils/proposals.py`) | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | privacy | The answer when the thread has other messages, and for AI None | 404 with existing messages; 403 kept for AI None | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | data safety | The walk over a thread for proposals | Stops at the first pending draft | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | privacy | Streaming labels | An allowlist (none, Voice, Reflect, Orient) | Fix the root cause | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | data safety | Finalizing a draft whose parent was deleted | 410 | The user's edit wins | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #496 | release/ops | The clean-up script for earlier data | Dry run by default | No heavy scripts on the prod VM | Opus 5.5 | accepted by merge (PR #486, 2026-10-09) |
| 2026-10-09 | #415 | data safety | What deleting a writing hides | A global ORM hook hides 12 per-user tables while the deletion waits; `user_data_purge_hidden` records what it hid | Peter's soft-delete model (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | Restoring writing | One transaction | The user's edit wins | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | What the purge deletes | Only what the request hid; cost rows go to the request | Cost records are kept in anonymous form (Peter, 2026-10-02) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | Writing, saves and imports during the 30 days | They survive (reclaim) | Peter's soft-delete model (2026-10-09) | Opus 5.5 | hit: accepted by Peter (2026-10-13), entry "Writing made during a deletion's 30 days survives" |
| 2026-10-09 | #415 | reliability | Jobs in flight when a deletion is requested | Not stopped; save guards instead | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | product scope | The X connection, notifications and artifact views | Not hidden | candidate: findings that break no promise are left | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | UX | The status bar while writing is hidden | Reuses SpendCapBanner's label and RecoveryBanner's button; no ×; the page reloads after a restore | Reuse form patterns | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #415 | data safety | The JSON export during the wait | Leaves out deleted entries | Peter's soft-delete model (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #482 | data safety | Restoring an account | Brings hidden writing back | Peter's soft-delete model (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #464 | user-facing text | All texts about deleting writing | Reframed in the user's words (list in the PR) | candidate: user-facing text says what happens | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | reliability | The cause of the voice Glean wait | Judged to be an inline refresh of a large Community Archive export before the render, not a batch (unconfirmed on Peter's logs) | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | reliability | Fixes for it | Refresh in the background; batch only for `_read_batch`; a superseded run stops; the render runs in a savepoint | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | Rerun of a gleaning | An admin-only API; no buttons | Admin tools stay admin tools | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | Glean on the Glean entry | Glean and the picker appear in every thread | One behaviour across clients | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | The tooltip | `LooreTooltip`: 350 ms hover, 260 px wide, 8 px offset | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | A gleaning that failed | "This gleaning didn't come through." with the reason and a retry from the parent | candidate: user-facing text says what happened | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | user-facing text | The "Read" tag | Now "Glean" | Peter named the card (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-09 | #473 | UX | `{quote_ext}` markers on cards | Hidden | candidate: say what happened in the user's words | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #504 | UX | When the error sound plays if part of the failed reply is already queued | After that audio has played; at once if nothing played; once per reply; not for a turn that is no longer current | Peter's Q1 "yes" (2026-10-13) | Opus 5.5 | accepted by merge (PR #504, 2026-10-13) |
| 2026-10-13 | #504 | UX | Which voice failures get the error sound | Every failure that ended silently, beyond the failed audio asked about: transcription too slow, the reply can't start, the reply's text fails, the app gives up on the reply; AI usage None and a cancelled reply stay silent | Peter's Q1: "so you know it failed without looking" | Opus 5.5 | accepted by merge (PR #504, 2026-10-13) |
| 2026-10-13 | #500 | UX | The deletion notice in the iPhone's updates sheet | Can't be marked as read: it comes back at each app start while the writing deletion waits, with "Restore my writing" and a button that closes it until the next start | Peter: "in the changelog UI" (2026-10-13); problems show | Opus 5.5 | pending |
| 2026-10-13 | #505 | process | Where Glean by asking ships | Its own PR after #502, not in the train | One PR, one purpose | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #506 | UX | The top-right Glean button when the user has no entry in the thread | Hidden, not disabled; the ⋯ entry is absent then too | Show the choices | Sonnet 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #506 | UX | Which entry the top-right Glean button gleans from | The user's own newest typed entry in the thread, by `created_at`; Loore's replies, entries kept from AI, deleted entries and system prompts are skipped, as for the ⋯ entry | Peter's option A (2026-10-13) | Sonnet 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #506 | UX | A model picker beside the top-right Glean button | None, "same as the ⋯ entry" | Voice and the menu entry use the default (#473) | Sonnet 5.5 | corrected → entry No model picker beside the reflection thread's Glean button |
| 2026-10-13 | #508 | data safety | The admin's "Delete account" | Works like the user's own account deletion too: hidden and signed out at once, restorable for 30 days, with an Undo for the admin | Peter: "the same as user doing themselves" (2026-10-13) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | data safety | Who may undo a waiting deletion | The admin only an admin's request; the user's own request stays theirs to restore | The user's edit wins | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | data safety | An admin's request while another deletion waits for that user | Refused (409); the waiting request keeps its date | The user's edit wins; one request per user | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | data safety | The user's "Delete all my writing" while an admin's waits | Returns the admin's request with its date; the user can restore it | Peter: "the same as user doing themselves" (2026-10-13) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | data safety | "Delete account" while a writing deletion waits | Takes the writing deletion over; the admin's Undo puts it back with its own requester, due on the later of its own date and the account deletion's (review fix); ids and dates kept in `user_data_purge.replaced` | The user's edit wins; an Undo undoes only what the admin did | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | user-facing text | The email after an admin deletes an account | The user's own deletion notice, with the last line "A Loore admin deleted this account. If you did not ask for this, sign in and restore it." | Peter: "the same as user doing themselves" (2026-10-13) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | UX | The admin's Undo | Asks for a browser confirmation first | Reuse form patterns | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #508 | privacy | An erasure that cannot wait | No immediate deletion in the app; a job that deletes everything when due can still be made from a flask shell | Autonomy (reversible; nothing removed that a later decision may need) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #509 | reliability | How earlier picks reach the model in a Glean thread | By author and text, with no id; the marks note names a pick by its author and the opening of its text | Peter's definition of Glean again; the model is never handed a multi-digit id to copy | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #509 | UX | A `#N` in the model's verdict or quote-tweet | Never made a link, even when it is the number of a pick of this run | Problems show; fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #509 | privacy | Stored gleanings with a wrong link | Not rewritten; the model no longer reads the number | Nobody decrypts users' content | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #509 | reliability | Which turns the fix covers | Every later turn of a Glean thread, not only Glean again after a refresh: the numbering changes within a day too | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-13 | #509 | reliability | How much of a tweet names an earlier pick in the marks note | 60 characters, cut at a word (`PICK_EXCERPT_CHARS`) | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | UX | Glean on the voice screen after a failed reply (web and iPhone) | Enabled at once and anchored on the failed reply; the server gleans from its parent | A failed reply is never read; Glean starts from its parent (#435 review) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #513, #514 | product scope | Two voice problems found in testing: a recording with no transcribed chunk still gets a reply (#513); after a cancel during "Thinking…", Glean stays disabled (#514) | Filed as issues, not built into train #502 | One PR, one purpose | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | provider | Glean threads whose last gleaning of the user's ran on Haiku 5.5, and an Anthropic user's earlier pick of another provider's model (review findings on the new default) | Left as built: such a thread keeps Haiku 5.5 for Glean again, and an earlier pick from another provider doesn't become the default | Peter: "leave the machinery for honoring the provider" (2026-10-14) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | UX | How a verdict tap is sent and shown | One request per tap, carrying the intro, the tweet or both; the glyphs light after the server answers | Problems show | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | UX | An intro verdict and the tweet's read mark | An intro verdict alone doesn't mark the tweet read; a tweet verdict still does | candidate: only an action on the tweet marks it read | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | user-facing text | The verdict labels on a tweet's reference page | "Good tweet" / "Bad tweet"; other kinds of reference keep "Good quote" / "Bad quote" | Peter's naming, "the intro" and the tweet (2026-10-14) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | UX | "You rated this tweet good on …" | Moved into the pick's foot, next to the verdicts | The verdicts of a pick sit together (Peter's option B, 2026-10-14) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | privacy | What an intro verdict stores | `FeedPick.intro_verdict` and its time, on the pick's row (the gleaning and the tweet); no action log, so no history of changes | A verdict on the intro keeps none of the intro's text (Peter, 2026-10-14) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | product scope | Several intro verdicts on one tweet in a thread's marks note | The latest one wins | The user's edit wins | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | UX | The hover labels of the verdict glyphs | `LooreTooltip`, as in threads. The builder cited Peter's voice-screen correction of 2026-10-14, which removed a tooltip, so the citation was wrong; the choice stands under the 2026-10-09 rule | The Glean tooltip is Loore's own (2026-10-09) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | user-facing text | The verdict labels on quotes in agentic replies | Stay "Good quote" / "Bad quote": that verdict judges the quoting | candidate: a label names what is judged | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | data safety | An admin rerun of a gleaning and its old intro verdicts | Left as is (an admin-only action) | Admin tools stay admin tools | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-14 | #502 | testing | Intro verdict counts in `recommendation_report.py` | A follow-up after the review | One PR, one purpose | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #502 | UX | The "Delete all my writing" button while a deletion waits | Hidden when nothing new was written since the request (1f5ef085) | The section's existing text covers it | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #502 | data safety | An admin's purge waits and the user clicks again | The job becomes the user's own request and the admin's Undo is refused (1f5ef085) | The user's edit wins; only the user restores their own request (#508) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #502 | data safety | `requested_at` of a writing deletion clicked again | Moves to the latest click, so cost rows up to it go with the job (1f5ef085) | One date for everything (Peter, 2026-10-15) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #502 | reliability | `cancel_jobs` checks | Re-checks its conditions inside the update, which also closes an older race between Restore or an admin's Undo and an account deletion's takeover (1f5ef085) | Fix the root cause | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-16 | #519 | reliability | Where a TTS answer with no playable audio is resent, and how often | To the same model and voice, within the existing cap of 3 attempts (`TTS_SLOW_RETRIES`), so at most 2 extra billed calls per chunk | A user's model is theirs; no fallback to `tts-1` (2026-10-13); #382's numbers change only at its weekly check (2026-10-13) | Opus 5.5 | accepted by merge (PR #519, 2026-10-16) |
| 2026-10-16 | #519 | reliability | Which decode failures are resent | Only an empty or undecodable answer; any other decoder failure (for example, ffmpeg missing) fails at once, since every resend would fail the same way and be billed | Problems show; fix the cause | Opus 5.5 | accepted by merge (PR #519, 2026-10-16) |
| 2026-10-16 | #519 | UX | How a failed speaker-icon audio job is announced | The #504 error sound, after the audio already queued has played, or at once if nothing played: #504's sound extended from voice mode to the speaker icon | Problems show; #504: so you know it failed without looking | Opus 5.5 | accepted by merge (PR #519, 2026-10-16) |
| 2026-10-16 | #519 | user-facing text | The message after a failed speaker-icon audio job | The player's existing playback-error toast (6 s), saying that a retry starts from the beginning: "Loore couldn't read the rest aloud. Tap the speaker to try again from the start." | candidate: user-facing text says what happens to the user | Opus 5.5 | accepted by merge (PR #519, 2026-10-16) |
| 2026-10-16 | #519 | reliability | Reporting resent bad answers | Logged only, not sent to Sentry, so #382's Sentry count stays a count of slow calls; a chunk that fails every attempt still reaches Sentry | #382's weekly check | Opus 5.5 | accepted by merge (PR #519, 2026-10-16) |
| 2026-10-20 | #535 | UX | Where the speaker sits on a reference page | At the right edge of the author and date line; the thread view has no icon on its byline line to follow | Peter: "end of this line" (2026-10-20) | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #535 | UX | The reference page's footer | Stays, with the verdict buttons and the read toggle | Reuse what exists | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #535 | user-facing text | The open link of a reference with no title (tweets, videos) | Keeps main's label for its kind, "Twitter ↗" or "YouTube ↗", in the title's place; moved from the builder's Needs Peter by the coordinator | Existing behaviour decides | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #535 | UX | The iPhone's ↗ after a title | An inline link on the title's last word, so its tap area is the glyph (about 24 pt), with a VoiceOver "Open page" action; checked on a device with the next TestFlight build; moved from the builder's Needs Peter by the coordinator | No low-risk alternative | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #535 | UX | Sizes in the reference header | The speaker's and the ↗'s tap padding are cancelled by negative margins, so the line keeps its height; 8 px / 8 pt gaps in the byline row | Every added heuristic is named | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #537 | UX | Stray brackets around images in clipped pages | Fixed as a bug without asking, in the clipper and for clips already saved | Fix the root cause | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #537 | privacy | Clips already saved with the broken shape | Repaired when shown (web and iPhone), not rewritten on the server | Nobody decrypts users' content | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #537 | UX | Where the repair applies | All Markdown, not only References: the pattern is narrow, never intended, and exports from Substack or Medium can have it | Fix the root cause | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #537 | UX | The clipper's new rule | Line breaks in the text of every link become a space, not only in links around images | Fix the root cause | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #537 | UX | What the repair matches | One image alone between the brackets, and link addresses without parentheses or spaces; code blocks and inline code are skipped; anything else is left as it is | Every added heuristic is named | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #539 | data safety | Records of a hidden description left by a "Delete all my writing" that waits at deploy time | Left in place: nothing reads them, and they go when their deletion ends | No hand-written migrations (CLAUDE.md) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #539 | reliability | An older app build that still sends a description | The save ignores it without an error; the other fields in the request still apply | Older clients keep working | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #539 | user-facing text | The public page and share card of an account that had a description | The default lines every other account already gets | Reuse what exists | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #539 | data safety | Old account dumps that carry a description | Still load; the key is skipped and the dump format stays 2 | Users' data stays intact | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #539 | UX | The restore page's "writing comes back" when an account's only hidden record was a leftover description | Left as is (it needs a waiting deletion that hid nothing else) | candidate: findings that break no promise are left; compare the entry "A rare case the review found: fix it after all" | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Exceptions raised with a message written for the user | Keep it in the response; their log lines name the type only | Each case checked, not removed wholesale (Peter's brief, 2026-10-20) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | reliability | Profile and dashboard saves that failed without a log line | Now logged, so they reach Sentry | Problems show | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Errors shown to admins (Community Archive and X lookups) | Name the exception type, not its text | Admins see no more user content than anyone else | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Job states others can see (a failed TTS job's status, a refused batch cancel) | Record the exception type only | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | user-facing text | Errors whose text was of no use to the user (a GitHub issue, a media file, a recording's storage) | Fixed texts, e.g. "Couldn't create the GitHub issue. Please try again later." | candidate: user-facing text says what happens to the user | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Tracebacks in the server logs and in Sentry, the #528/#531 import lines included | Keep the frames and value-free codes (SQLSTATE, constraint, table, column, HTTP status); each exception's message becomes "[message removed]". This replaces #528's and #531's type-only line with no stack | What failed and where, not the values (Peter's brief, 2026-10-20) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Python's own messages (AttributeError, NameError) | Removed too: one rule for every exception | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | privacy | Database error text in Sentry messages and breadcrumbs | The quoted values (DETAIL, CONTEXT and LINE blocks, unconvertible values, parameters) are stripped; the SQL statement stays, with placeholders; a part that can't be cleaned is dropped | No user content reaches Sentry (#422) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #540 | release/ops | Limits of the clean-up | Exception text under 4 characters isn't searched for in log messages (`MIN_MATCH_LENGTH`); codes are kept only when they look like identifiers (up to 64 characters); text is cut at 16,384 characters before the patterns run (`MAX_SCRUB_CHARS`) | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | cost | How the batch profile path applies the spending cap | The same rule as elsewhere: the same flag, monthly sum, per-user limit, admin email and reset at the month's start | Peter: "definitely" (2026-10-20) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | cost | When the cap is checked in a batch rebuild | Right after each step, before the next is sent, also when the global limit is 0 and the user has a limit of their own | Peter: "definitely" (2026-10-20); fix the root cause | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | product scope | A pre-filled account, not yet activated, stopped at the cap | Resumes from its saved version when the cap lifts; a deactivated account stays paused | Deactivation is the admin's pause | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | cost | A step already sent when the cap is reached | Collected, saved, and its cost recorded, not cancelled (the provider bills it anyway) | Every billed call records its cost | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | cost | A cap stop and the full-price fallback | A cap stop is not a failed attempt, so a capped user never falls through to the full-price path | Precedent: an account refusal is not an attempt (#406) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | UX | The admin's "pre-fill complete" email when a chain stops at the cap | Not sent; it comes when the chain finishes | Say what happened | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #543 | user-facing text | Telling the user that a rebuild paused at the cap | No new text: the existing spend-cap banner shows on their next paid action | candidate: no new user-facing text without Peter | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #547 | product scope | The unused JSON export endpoint (`GET /api/export`) | Removed; an outside caller now gets a 404; the thread and profile exports stay | Dead endpoints go (entry "A dead dashboard endpoint is removed", 2026-10-09) | Sonnet 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | privacy | Soft delete on the backup storage | Off, so a deleted copy isn't kept 7 more days (about 36 in all) | The terms promise erasure within 30 days | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | data safety | Media copies | One folder per 14-day period: a period's first run copies everything and later runs add new files, so no period's copy reaches the 28-day delete all at once, and the previous folder is a fallback | Fix the root cause; every added heuristic is named | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | reliability | Files regenerated under the same name (read-aloud audio) | Never overwritten in the backup; the new version arrives with the next period's full copy, within 14 days | Fix the root cause | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | release/ops | Where the restore test runs | On Peter's machine, not on the production server; the downloaded dump is deleted afterwards | No heavy scripts on the production server | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | privacy | Other copies (the restore test's dump, an off-site copy) | Follow the 28-day limit too: deleted after the test, or pruned with weekly copies | The terms promise erasure within 30 days | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | privacy | Media after a restore | Folders of users not in the restored database are deleted, so a restore doesn't bring back recordings of deleted accounts | Deletion (Peter, 2026-10-02) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | release/ops | The deletion age and the retention period | Equal, 28 and 28: a deletion by age waits for the retention to end, so the two don't race | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #278 | reliability | A missed run and a failed media copy | A missed nightly run alerts after a 6-hour grace; a failed media copy is retried once, then the run fails and alerts | Problems show; stop after two failures, loudly | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-09-01 | #278 | release/ops | The hour of the nightly backup | During the US night, apart from the other scheduled backup | Reversible work goes ahead | Fable 5.1 | accepted by merge (PR #548, 2026-10-21) |
| 2026-09-01 | #278 | data safety | Recording chunks still in flight | Left out of the backup, as transient | Reversible work goes ahead | Fable 5.1 | accepted by merge (PR #548, 2026-10-21) |
| 2026-09-01 | #278 | release/ops | The database dump | Restores under another database role (no owner or privileges in the dump) | Reversible work goes ahead | Fable 5.1 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | data safety | A version the user saves while a profile run is working | The run's step whose base moved saves nothing (its billed cost is logged) and the run ends; the next run builds on the user's version. Cost: one discarded step, only when the user saves during a run | The user's edit wins | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | data safety | The user saves a version while a rebuild still has to merge an older one of theirs | The newer version wins: the next run builds on it, and a from-scratch first chunk merges it instead (also when it was saved while chunk 1 was out); a save marked 'none' keeps the pending merge | The user's edit wins | Opus 5.5 | corrected → entry 2026-11-10 · A save during a rebuild ended the pending merge of an older edit |
| 2026-10-20 | #414 | reliability | A rebuild's merge that did not run (refused, failed, or the run stopped) | Runs at the next hourly check, regardless of the update gates; the refusal backoff still applies | A rebuild merges the user's version at its date (Peter, 2026-10-20) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | privacy | An edit of a profile version marked 'none' | The new version stays 'none', whatever the account setting | No AI means no AI | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | cost | The recent-context summary after a profile edit | Copied to the new version as stored (no model call), not regenerated; whether to regenerate it is left to Peter | Latency counts as quality | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | data safety | A profile edit that changes only whitespace (blank lines, trailing spaces, a trailing newline) | Saved in place, no new version | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | product scope | The date a rebuild merges the user's version at | Its cutoff, or the time it was written for a hand-written profile with no cutoff; the merge follows the first step whose cutoff reaches that date | A rebuild merges the user's version at its date (Peter, 2026-10-20); every added heuristic is named | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-10-20 | #414 | product scope | The version a user's edit replaced, when a later integration runs | Not an integration input: the integration chain starts at the user's version (found by the real-model check) | An edit is a new version, with the version it changed as its predecessor (Peter, 2026-10-20) | Opus 5.5 | accepted by merge (PR #548, 2026-10-21) |
| 2026-11-10 | #569 | data safety | The unit option (c) compares | A line (whitespace collapsed, blank lines ignored for the mapping), not a paragraph or section | Option (c) as Peter chose it: "the lines your newer edits didn't change" | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | A newer edit inside a stretch a model step rewrote | Every older line mapped onto that stretch counts as touched, so the whole stretch is left out of the older round's merge | The user's edit wins | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | A line a model update moved and reworded, then the user deleted | Matched at 0.75 character similarity (difflib's Differ cutoff) and treated as touched | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | A newer edit on a neighbouring line | Doesn't touch the older line | Option (c) as Peter chose it | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | What an older round's merge reads | Its version without the touched lines, not those lines restored to their earlier text | The user's edit wins | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | cost | An older round with only deletions left | Still one merge call | The user's edit wins | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | The newest round | Always merged whole, as on main | A rebuild merges the user's version at its date (Peter, 2026-10-20) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | product scope | The window path's final | Also merges every older round with something left, within that rebuild; across later rebuilds it still sees only the newest round, as on main (a schema change, left as a follow-up) | Sibling paths are fixed in the same PR (#551) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #569 | data safety | Telling the merge model that lines were left out | No note, no prompt change | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-10-21 | #589 | testing | The window size of the Haiku 5.5 versions in the Haiku test | Prod's chunk planner size for Haiku (46.6k units here), under Haiku's 100k-token price step: 53 versions against the 26 Luna windows, so the test mixes the change of model with the number of versions; said so before the run | Test what would ship; #259 (no request across a price tier) | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-10-21 | #553 | data safety | A Voice recording with stored audio but no transcribed text (failed, timed out or empty) | Saved as an entry with its audio and no reply; the PR's first version made no entry for silence | No recording with content is lost | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #553 | UX | Glean under an entry with no transcribed text | Disabled, with its own text | The issue's own request | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #565 | product scope | Whether the recent-context job gets the same whole-window rendering | Yes, in the same PR | #551: sibling jobs are fixed in the same PR | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #565 | privacy | The quote resolver's cache path skipped the access and deleted checks of its database path | Fixed in the same PR, for every caller | Deleted text never reaches a prompt | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #558 | reliability | The daily cleanup's cursor error on Postgres, found in review | Fixed in the same PR, since the PR's file deletion runs in that loop | Fix the root cause | Opus 5.5 | pending: superseded by #610 on main, and #558's version left out in the merge of #581 with main (2026-11-09); not credited at #581's merge |
| 2026-10-21 | #570 | data safety | Text typed while the recovery banner shows | Recover keeps it and adds the transcript after it; the box is read-only while recovered audio is transcribed | The user's edit wins | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #566 | cost | An all-failed batch whose requests failed for a transient reason (5xx, 429, account) | No attempt is counted, so it can't move the user to the full-price fallback | #406: account-reason refusals are not attempts | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #568 | data safety | An in-place edit of intentions after the admin confirmed a replacement | The confirmation covers the version's state, so the edit wins | The user's edit wins | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #572 | data safety | A request to file an issue that names no position (iPhone app, old web tabs, voice confirms) | Files only the last issue, as before; filing several needs an explicit choice | Ask when the choice matters | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #575 | UX | An audience field with no usable username | Refused, instead of a poll for everyone | Problems show | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #555 | provider | OpenAI's replacement for a retired saved model | GPT-6 Astra, the strongest OpenAI chat model | Quality first (early phase; cost is Peter's call) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #579 | release/ops | Whether deploying the Celery split changes anything before Peter's server steps | Built inert: off unless `CELERY_SPLIT_QUEUES` is set, the new units are installed by nothing | Ask only before irreversible actions | Opus 5.5 | accepted by merge (PR #618, 2026-11-09: #579 shipped inside #616) |
| 2026-10-21 | #580 | release/ops | Whether deploying pgvector search needs the extension first | Built inert: the copies live in their own schema, which autogenerate doesn't see, and every search takes today's path until Peter's steps | Ask only before irreversible actions | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #580 | cost | Exact float32 copies or `halfvec` for the vector copies | Exact float32 (scores within 3.3e-8 of the Python path); the disk size is under Needs Peter | Quality first (early phase; cost is Peter's call) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #578 | data safety | Writing a reserved kind (todo, profile, recent context) through the generic artifact routes | PUT, PATCH and revert are refused, so a todo artifact made before the PR becomes read-only there; the todo page stays the one place to edit the list | candidate: a reserved artifact is written only by its own page | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #577 | data safety | A late duplicate chunk for a position already stored | Leaves the stored files alone and answers "already uploaded", instead of the last upload replacing them | No recording with content is lost | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #576 | reliability | More than 2000 deleted rows in a user's recent-writing window | The selection ends at the cap, so rows loaded stay bounded; dropping only the deleted rows past it is a follow-up | Fix the root cause (bounded work per prompt) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | privacy | What the owner sees when a reply, transcription, upload-reply warning or todo merge fails | A fixed message per area; exceptions written for the user (account, overload, retired model, refusals, empty reply, archive not ready) keep their text, in replies and todo merges alike | #540: messages written for the user stay, other errors get fixed texts | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | privacy | How the exceptions that keep their text are chosen | An allowlist, so a new exception type gets the fixed text | #540: one rule for every exception | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | user-facing text | The failure message | One per area, "reported, try again"; a refused Glean names the model and says to choose another, and a thread too long for the model says to start a new thread or choose a model that reads more | Plain, direct, short | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | privacy | A failed tool call's error, stored under "Actions taken" and sent to the model | One fixed text for both, so the model loses the exception's detail | #540: the field is shown to the owner | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | product scope | Whether transcription errors and the todo-merge error get the same change | Yes, in the same PR | #551: sibling paths are fixed in the same PR | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #582 | privacy | The message when a Community Archive batch gives up polling | No batch id and no last error in it; the details are in the log | #540: what failed, not the values | Sonnet 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | provider | The model intentions run on | The user's own, the one their other background jobs use (default_model_for), instead of the pinned Opus 4.8 | A user's model is theirs | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | provider | Intentions for a user with no saved model | LLM_NAME, the model their replies use (Opus 5.5 on prod) | A user's model is theirs | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | provider | A retired saved model whose replacement is another provider's | The run is refused before anything is sent, with the reason in the admin row | A user's model is theirs; problems show | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | reliability | The output cap of an intentions run | 32,000 (DEFAULT_MAX_OUTPUT_TOKENS) instead of 8,192, so thinking can't use up the cap; the largest Anthropic prompt goes from 991,808 to 968,000 tokens | #366: room for thinking and the answer | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | cost | The price of a collected batch | The model it ran on, not the user's model when it is collected; items from before the deploy are priced as Opus 4.8 | Every billed call records its cost | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | provider | The one resubmit after a failed batch item | Runs on the user's model at the time of the resubmit | A user's model is theirs | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #585 | provider | The backfill script's --model flag | Applies only to users on the same provider; the others are skipped with a message | Entry "The provider rule: not without the user's knowledge" (2026-10-09) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | product scope | Where the reply goes when one is asked on an earlier part of a long entry | Under the last part, decided by the server for every client | Problems show; fix the cause | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | UX | Where the thread opens after a long entry is sent from the reply box | On its last part, so the reply box there continues the whole entry | Autonomy | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | data safety | How the parts of a long entry are recognised | From what is stored (same author, same type, 1 ms apart), with no new column and no migration; a deleted part ends the chain; imported messages without a timestamp now get the same 1 ms step | Autonomy | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | privacy | Who gets split_tip_id | The entry's owner only, since only the owner's action row uses it | Entry "The server finishes an upload's reply; warnings stay private" (2026-10-01) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | product scope | Whether the iPhone app gets the same change | Yes, in the same PR | Profile chapters on the iPhone too (2026-10-16) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #584 | process | How the iPhone change is checked before merge (the builder had put "unit tests only" under Needs Peter) | Run in the app on the simulator against the branch's backend, with no model call, instead of asking Peter | #520: an iPhone change is run in the app before merge | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #587 | product scope | The reply of an agentic entry above the length cap | One reply, under the last part, reading the whole entry, with the Agentic Reply system prompt kept | Problems show; fix the cause | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #587 | UX | Where the page opens after sending a long agentic entry | On its first part, then on to the pending reply, as for a short agentic entry | Autonomy | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-21 | #587 | product scope | Whether the iPhone app gets the same change | Yes, in the same PR | Profile chapters on the iPhone too (2026-10-16) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-10-22 | #589 | testing | When Haiku 5.5 is good enough to write Anthropic users' versions | Set before the evaluation: the Sol bar applied to Haiku. Against the Luna events final with an Opus merge (33 core facts, 1 wrong): at least 30 core facts, at most 2 wrong, specific maps, at least 15 of 18 sub-headings; refusals noted as a risk. Haiku scored 31, 0 wrong, 18 of 18, and is the default in #589 | "potentially Haiku if accuracy allows" (Peter, 2026-10-22); the Sol thresholds he accepted (2026-10-21); every added heuristic is named | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-10-22 | #589 | product scope | The merge structure of a set of independent versions | `flat`: one merge while all versions fit under the merge model's input cap, groups of 30 above it; switched from `grouped` after the 149-version test. Flat: 32 of 41 core facts, 1 wrong, 18 of 18 sub-headings. Grouped: 34 (4 of them borderline), 0 wrong core facts, 3 other errors, 13 of 18 sub-headings, $0.50 more. Grouped met the bar set before the test (within 3 core facts and 1 wrong core fact of flat); flat was chosen on the other errors, the sub-headings and the cost | Fixed groups with only the newest merged again (Peter, 2026-10-20), now above the cap only; every added heuristic is named | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-10-22 | #589 | cost | The merge model for OpenAI users | GPT-6.1 Sol at high reasoning effort, although no OpenAI merge reached the bar Opus sets: on the same versions Sol at its default effort kept 25 of 41 core facts, at high effort 27, GPT-6 Astra 26 and Opus 33, none of them with errors; Sol costs a fifth of Astra. A prompt asking for about 650 tokens a section was no clear gain (30 and 26 in two runs, against 26 for a repeat without it). Under Needs Peter in #589 | A user's model is theirs (an OpenAI user's merge stays with OpenAI); Quality first, for now | Opus 5.5 | hit: accepted by Peter (2026-10-22), entry "#589: OpenAI merges by Sol at high effort" |
| 2026-11-05 | #589 | cost | Which passes the estimate gate covers | Every pass with windows to read: a first build, an import on a set, an update's windows, a retried window; windows in flight are not counted again | Peter, 2026-11-05: estimate the to-be-submitted job | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | cost | The output each call is priced at in the estimate | Measured mean output (Haiku 11k tokens, Luna 2.5k, merges 4k), the last group at its real size | Peter, 2026-11-05: err towards the job going through | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | UX | How a build held by the estimate is shown | The admin note and Sentry error from before 2026-10-22, cleared when the windows go out | Reuse what the code had | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | UX | Where #598's quiet period is measured from | The later of the last import's finish and the newest entry written after it; a running import holds the build | Peter, 2026-11-05: reuse the 30-minute window | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | reliability | An import while the profile job is in the refusal stop | The import's seed still skips the stop once the quiet period is over | An import seeds and skips the refusal stop (Peter, 2026-10-01) | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | product scope | Which starts skip #598's wait | The admin's Build profile, pre-fills and the synchronous path start at once | Admin actions are explicit | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | user-facing text | The import dialog's line about the wait | Shown only when the build was deferred and a build is due | Calm over clever | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | provider | A window, group or final blocked by the content-policy filter | Outcome `blocked`: a $0 cost row, a Sentry event, a note in the admin column, the account's build stops; ported from #596 | A content-policy block is final (#597) | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | privacy | How "public only" is decided | From metadata: every entry pre-filled and unedited (no `NodeVersion`), no profile row with other sources, no sticky private mark, and an account nobody signed into; anything else is private | A user's writing never reaches the other provider unless public-only or consented; when in doubt, private | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | privacy | The consent flag | `User.profile_both_providers`, default false, no UI (#599 builds the question) | The user's provider is theirs | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | privacy | Existing accounts before the private mark exists | A backfill script after deploy marks every account with private data; until then signed-in accounts count as private | When in doubt, private | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | product scope | What counts as a regular update | A merged set with nothing in flight whose only new range plans into one chunk on the chat model | Peter, 2026-11-05: one-window updates are chained | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #589 | data safety | The parent of a chained version | The set's base, with the profile it updated kept in its job item, so no earlier final is merged in again | Fix the cause | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-05 | #596 | provider | A one-window build of public-only writing | GPT-6 Luna, then Opus 5.5 | Peter, 2026-11-05: public-only data gets Luna for versions and Opus for merges | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-05 | #596 | provider | A one-window build of private writing | The user's chat model for the version and the integration | Peter, 2026-11-05: Haiku is for imports; one window uses the preferred model | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #599 | privacy | Whether "never answered" is kept apart from "no" | `User.profile_both_providers_answered_at`, NULL until the user answers; the flag stays false meanwhile, so nothing crosses providers | Ask when the choice matters: no answer means "we don't know", not "no" | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | UX | The form of the question | A dialog with two equal buttons, "Use both" and "Keep to <the user's provider>", nothing preselected; closing it records nothing and the next occasion asks again | Ask when the choice matters; a costly choice is a dialog, never a pre-ticked checkbox | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | UX | When opening Loore asks | Once per visit, after the first entry (written or imported), on the first suitable page; never on Voice, Text, Welcome, Account or Import, during a recording or over another dialog; a visit that starts on /welcome does not ask; a close without an answer holds it for the tab; the updates modal waits for it | Peter, 2026-11-05: "after the 1st reflection"; Reflection comes first (the updates modal's rule, #392) | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | UX | A preferred-model change | Asks after the user's own pick on the Account page while never answered, not for the default the picker fills in when the page opens | Peter, 2026-11-05: ask when the user sets their preferred model | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | product scope | Which imports ask | An import that added entries with AI usage chat or train, for a user who never answered or said no at least 30 days ago (a month read as 30 days); never after a yes; a PDF saved as a Reference does not ask | Peter, 2026-11-05: "also after any import", a no asked again after a month; No AI means no AI; every added heuristic is named | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | privacy | Accounts set to AI usage None | Never asked, in any context | No AI means no AI | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | privacy | A no given while a profile pass renders | The consent is read from the database before each slice is sent; the rest of the pass is dropped unsent and a new task plans it for the user's own provider | A user's writing never reaches the other provider without a yes | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | user-facing text | The question's wording | Peter's question nearly verbatim, what goes where, the test result as the reason, a note that replies keep the default model; in #589's Needs Peter with alternatives | Peter's own words where they fit; describe what happens to the user | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | UX | Where the answer is changed | Account page, "Background tasks" right below Default model: "Not answered yet" (not selectable), "Anthropic and OpenAI", "<provider> only"; changing it stamps the time | Show the choices; the user's choice wins | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #599 | product scope | The iPhone app and the privacy text | Web only; the iPhone app is a follow-up. The terms already name both providers for AI chat; an optional sentence is under Needs Peter, nothing changed | Scope set for this build; no change to the terms without Peter | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | Where the both-providers question (#599) is built | Inside #589's branch, as #598 was, not as a stacked PR | Peter, 2026-11-06: "yes, I want to merge these two together" | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #606 | UX | How earlier artifact writes reach later turns | Replayed through the native tool channel at assembly time ("updated to vN" and the diff), from the two stored version ids; nothing is stored in a new node | Peter's design comment, 2026-11-06; nobody decrypts users' content | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | reliability | The model's copy after a failed edit | The current text is given after a failed edit (text not found, ambiguous or no content) when the base was right, so a retry need not become a full rewrite | Problems show | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | data safety | A write based on a version of an artifact that has no versions | Refused, so a stale copy cannot recreate an artifact that is gone | The user's edit wins | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | UX | What the diff endpoint returns | Line operations built on the server, not the two texts; 404, not 403, for someone else's version | Nobody decrypts users' content | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | reliability | The forms of `base_version` and the labels in the history | `12`, `"12"`, `"v12"` and `12.0` are accepted; booleans and other strings are refused; the inline copy is labelled "[kind · vN, as of the start of this conversation]"; the replayed call keeps its input minus the content | Smallest change | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | UX | Older threads and the cross-turn note | Writes recorded before the previous version was stored replay only "updated to vN"; the "was updated" note for writes without a result round stays, and now duplicates the replay once | Smallest change | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | UX | The "Show changes" box | A maximum height of 320 px with its own scroll; the iPhone version is a follow-up | Scope set for this build | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #606 | cost | The prompt-cache cost of the change | Shipped with a one-time rewrite of every agentic thread's cached prefix at deploy (the tool definitions change) and about 1k tokens of history per earlier write; saving expected from later-turn edits replacing full rewrites | Quality first, for now | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #607 | reliability | How the disk percentage is computed | As `df` shows it (used over used plus free), so it matches what Peter sees on the server | Problems show | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #607 | reliability | Where the alert's sent-state lives | In Redis, as for the provider alerts; no model or migration for a throttle flag | Smallest change | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #607 | reliability | Which disk is measured | The disk holding the recordings (the nearest existing parent if the folder is absent) | Problems show | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #607 | release/ops | Who gets the disk email | The existing cost-alert address | Smallest change | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #607 | reliability | The warning level, the second alert and the cadence | A warning at 90 % (a setting), a second alert at 95 % (a constant), checked hourly, at most one email per 24 h per level. Introduced numbers, flagged in the PR | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | data safety | A file that cannot be deleted | Never holds back a purge or the text wipe; the nightly sweep retries the file, including a finalized node's recording-session folder | Second-tier check by the coordinating builder (not Peter); candidate: deleted text is gone on schedule, whatever happens to its files | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | data safety | Recordings in a folder whose node row is gone | Kept for 30 days (the deleted-node grace period, no new number) instead of 24 h, because the folder may hold the only copy of a recording whose node never committed; speech files in the same folder keep the 24 h guard | A user's words are never lost | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | data safety | Which folders the sweep leaves alone | Any folder changed (modified or ctime) in the last 24 h (`RECENT_SECONDS`), which also protects a playback in progress; a symlinked or outside-root folder is never followed or deleted | Introduced number, flagged in the PR; a user's words are never lost | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | data safety | Files that rows still point at | Never deleted: speech shared between profile versions and merged reference copies is real today | A user's words are never lost | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | privacy | Rows hidden by "Delete all my writing" | Kept, for nodes, references and profiles alike, as the node cleanup already does | Nobody decrypts users' content | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | privacy | A saved reference's speech | Deleted when the reference is deleted, because references have no grace period today | Deletion means deletion | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | reliability | The sweep's batch size | 500 folders per round of lookups (`BATCH_SIZE`), the same as the user purge's chunk size | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-06 | #608 | testing | Tests and real audio folders | An autouse fixture gives every test a scratch audio root, so no test deletes or marks anything under a real folder | Data safety first | Opus 5.5 | accepted by merge (PR #609, 2026-11-09) |
| 2026-11-10 | #624 | UX | How text is selected in the iPhone app | Range selection with handles (a non-editable UITextView), not SwiftUI's whole-block Copy | Peter's words, "select text" (2026-11-10) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | How far a selection reaches | Across a run of paragraphs, headings and lists; not into or out of code blocks, quotes, tables, checklists or other cards | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | What Copy puts on the clipboard | Plain text, no fonts or colours; list items as "•", tab, text | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | privacy | A long press on a link | Open Link and Copy Link, with no web preview, since a preview would load pages outside the #442 link allowlist | Links open only through the allowlist (#442) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | A tap on a card's text | Still opens the card (presses up to 0.45 s); a tap that only clears a selection doesn't | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | Collapsed reply cards, Log cards and the Terms screen | Stay non-selectable | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | Short rows in long lists (todo items, intention lines) | Whole-item Copy, not range selection, so those pages open as fast as before (review fix) | Latency counts as quality | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | Tight list items in the profile, reply-card, reference and share styles | Sit a few points further apart, closer to the web | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #624 | UX | Introduced constants | Card tap up to 0.45 s and 10 pt of movement; a tap outside clears the selection after 0.05 s, ignoring touches within 20 pt of the text; a tap within 4 pt of link text counts as on the link | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-09 | #610 | data safety | The backlog on the first run after the fix | No cap: about 30 ms per entry, so the 55-minute limit is reached only past about 100,000 entries | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #610 | privacy | A deleted entry a share points at | The purge clears the share's links to it, as the "Delete all my writing" purge already does, so the entry is purged on time | Deletion | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #610 | data safety | A restore that commits while the cleanup reaches the entry | Each entry is loaded with a row lock, so the restore finishes first and the entry keeps its text (review finding, second-tier check by the coordinating builder) | The user's edit wins | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #611 | reliability | A profile run that reaches the soft time limit | Stops visibly and holds the work for the hourly seeder instead of rerunning at once; not counted as a provider failure | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #611 | cost | Batches already created when a run stops | Recorded, so they are collected and not paid for twice | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #611 | reliability | A second copy of a user's run (redelivered or dispatched again) | Exits without rendering while the first copy's lock is alive; a lock outlives a dead run by at most 15 minutes | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #611 | reliability | Redis unreachable when a run starts | The run goes ahead without the lock, as the batch pipeline lock already does | Autonomy | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #611 | reliability | Introduced constants | Broker visibility timeout 3 × the hard time limit (10,800 s); run and sweep lock TTL 15 minutes; 15 MB per submission; 600 s of rendering per task | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #615 | reliability | Which schedules get a fixed time | Only the daily cleanup, at 03:17 UTC; hourly and shorter intervals are left; no last-run guard, since the job is idempotent and the grace is 30 days | Every added heuristic is named | Sonnet | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #616 | reliability | How a worker is kept within memory | A hard limit only, no soft threshold: in a test, a job past a soft threshold slowed the whole worker, replies included, for 96 s before the kill | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #616 | reliability | A job the memory limit kills | Fails after three kills, shown to the user (chat import) or in the admin's Profile column (profile build), instead of rerunning without end (review finding) | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #616 | reliability | Which jobs take the one heavy-job slot | Profile window passes, update_user_profile, imports, pre-fills and the Community Archive refresh, for their whole run; a waiting job keeps its retry count; with Redis unreachable it runs without the slot | Autonomy | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #616 | reliability | Introduced constants | Memory limit 1408 MB for the single worker and 1152 MB for the background worker; pool processes' out-of-memory score +300; slot TTL 300 s with a 30 s heartbeat; a waiting job is re-sent after 30–40 s; a pool process above about 400 MB is replaced after its job; three kills before a job fails | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #617 | privacy | An entry or reply that changes while a pass runs | Never sent from the pass's metadata read: the pass reads again when the user's rows change (deletions, "Delete all my writing", its restore and account deletions included), and every row and reply a window's text depends on is checked again when the window renders (review finding) | No AI means no AI | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #617 | reliability | A window whose rows change under two reads | That window and the rest of the pass read per window, as before, and the pass is reported to Sentry with tags only | Problems show | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #617 | reliability | Rows that share a timestamp | A fixed order by id; on SQLite windows are identical to before, on Postgres they can differ from the old order, which depended on the query plan, with no row lost or doubled | Autonomy | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #617 | reliability | Introduced constants | Two metadata reads per window before falling back; a change check before each window (row count, newest id, newest update, deleted count); id lists of 900, the existing chunk size | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #618, 2026-11-09) |
| 2026-11-09 | #581 | user-facing text | A Glean reply the provider's content filter blocked, after the merge with main | Shows the plain failure text, like every failed reply; the block's code goes only to the report. Main showed the exception's text there; a message saying the provider blocked it would be new wording for Peter | Owners never read raw exception text (#582) | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-11-09 | #581 | reliability | Where #566's batch rules and main's later ones disagree | Main's: an unreadable OpenAI error file gets the batch polled again instead of its results collected, and a job's age is checked before each poll | Main's version is the later decision on the same code | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-11-09 | #581 | data safety | #558's audio work, which main's #608 and #610 already do | Dropped whole, including two extras main lacks: removing a voice session's drafts folder when its entry is finalised, and the sweep script's wrong-database guard; #558's helpers would have replaced main's with a different signature | Main's versions win where #558 duplicates them | Opus 5.5 | accepted by merge (PR #581, 2026-11-10) |
| 2026-11-10 | #622 | UX | Where Try again shows for a user without craft mode | Only under an entry whose automatic reply was tried and did not succeed (its latest reply failed or was cancelled, and no reply succeeded); never on entries with no reply, such as pre-filled tweets, imports and old entries. Narrowed by the coordinator after the review | The decision's scope, "a user whose automatic reply failed" (Peter, 2026-11-10) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #622 | provider | The model Try again asks | The automatic reply's own request: the user's saved model, or the server's choice for any reply | A user's model is theirs | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #622 | UX | Try again with auto-generate off | Not shown: no automatic reply was asked for | The decision's scope | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #622 | UX | Try again in public threads and before a Glean thread's first picks | Not shown, as for LLM Response; public threads' owners already have LLM Response | The same situations as LLM Response | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #622 | product scope | Try again on the iPhone | Left out: the app shows no button after a failed automatic reply even in craft mode, because #561's rule never reached it | The decision covers the web's missing button; the app gets it with #561's rule | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #631 | privacy | An Agentic Reply entry set to Circles, which the text-mode start refused (#588) | Accepted through the same privacy check as other entries; the value "anonymous" is dropped | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | The Circles option in the writing form while Circles is off | Greyed out, on the web and the iPhone | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #626 | UX | The header of an entry in exports and prompts | Linear stretches numbered in order and a letter per branch at a branch point ([1.199], [2.2b.2]); the BRANCH line names the entry the branch replies to | Autonomy | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | product scope | Which renderings take the new headers | All of them, the user's data download included | Autonomy | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | UX | A quote of another entry in the same export | Refers to the quoted entry's label, or to its author and time when it is not shown as an entry | Autonomy | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | product scope | How "Export data" reaches the user for a large account | The file is streamed in the same request, on one path for every account size, instead of a background job | Autonomy | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | privacy | A copy of the export on the server | None is stored | Peter's answers of 2026-10-22: no extra step where an existing mechanism is enough | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | UX | An email when a long export is ready | None: the browser's download list shows when the file is complete | none: builder's judgement | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | UX | What users see of a carried overflow | No amounts and no new text; the cap's message names the date it lifts only when that is later than the start of next month | No new user-facing text without Peter (#543) | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | cost | Which limit decides a month's carry | The limit in force at the end of the month | none: builder's judgement | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | UX | How an admin sees and clears a carry | A Carried column with a clear action that asks first; a limit of 0 also clears it | none: builder's judgement | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | UX | The "content deleted" bar during the 30 days | Stays on every page, as before; only its words change | none: builder's judgement | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | user-facing text | The words of the bar, the dialog and the button | Peter's sentences kept, with "writing" changed to "content" | Peter, 2026-10-22: "Delete all my content" | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | data safety | A profile version the user saved by hand between the request and a restore | Kept, and merged into the restored profile at the next update | The user's edit wins | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | data safety | A todo list or document written between the request and a restore | No special handling: the newest stays current, and the restored versions are in the history | Peter's restore model (2026-10-22): no history rebuild | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | privacy | The X bookmark connection at "Delete all my content" | Disconnected at once, with access revoked at X; a restore brings back the saved bookmarks, not the connection, and reconnecting is one approval | Peter asked for the revoke (2026-10-09) | Fable 5.2 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #623 | privacy | An import request that sends no AI usage | Gets the account's setting, as a new reply does, instead of None | Peter, 2026-09-29: a new reply falls back to the account setting; No AI means no AI | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #623 | UX | An import request that names a value (iPhone builds before the next one send "none") | Keeps the value it names | The brief: a client that sends a value keeps working | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #623 | product scope | The iPhone importer | Changed in the same PR, since the app already has the account's setting | The brief: change iOS if the setting is already there | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | UX | The heading level of an entry's header | 2 along a thread's first stretch, plus one per branch point above the entry, at most 6 | Autonomy | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | privacy | A reply the export leaves out (a deleted reply the user can't see) | Takes no letter and no separator, so the export doesn't show that it exists | The export's access rule: such a reply leaves no trace | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | privacy | A quoted entry that is deleted, inaccessible or marked None | Never gets its author and time; keeps the export's existing placeholder texts | No AI means no AI | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #626 | privacy | A quote reference by author and time, for the training key | Not reported to the payload licence, since it carries no text of the entry | Training licence | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | cost | Overflows from the months before the deploy | Not carried; the first overflow that carries is the one of the deploy's month | Peter, 2026-11-05: err towards the job going through | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | UX | An admin email when the carry alone caps a user at the start of a month | None; the admin was emailed when that overflow first reached the cap | One alert per cause | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | cost | The start of a month, before the hourly roll | A user can stay uncapped for a few minutes, until the roll or the check after their first new cost row | Peter, 2026-11-05: running a few dollars over the cap is fine | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | cost | A month in which the user had no limit at some time | Carries nothing, also when a limit is set later in that month | Follows "a limit of 0 clears the carry" (Peter, 2026-10-22) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | user-facing text | The date the cap lifts | Shown without a year ("January 1"), as the existing toast does | none: builder's judgement | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #627 | reliability | Introduced constant | The carry roll runs at minute 7 of every hour (UTC), on the background queue | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | UX | A download cut off part-way | No resume: the browser marks it failed and the user starts it again | Problems show | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | reliability | The reverse proxy for the export path | Its own location, HTTP/1.1 to the app server without buffering, so a failure part-way shows as a failed download | Problems show | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | UX | A download that can't start (signed out, server down) | A HEAD check first, then a plain message: "The export couldn't start. Please try again." | Problems show | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #629 | reliability | Introduced constants | 50 threads loaded at once; 400 data keys unwrapped ahead; a piece sent every 64 KiB or 2 s; a 1 ms pause every 50 ms of the export's work; 500 ids per query | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | privacy | Which jobs save nothing after a content deletion | Those that read at or before the latest request; a second request moves the cut-off; a job with no recorded read time counts as before | Peter, 2026-10-22: builds based on deleted data shouldn't finish | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | data safety | What a restore drops after two requests | What Loore built since the first request, which a new column records | Peter's restore model (2026-10-22) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | product scope | A content-policy block or refusal streak recorded before the request | Does not hold builds of the new writing while the deletion waits; a restore brings it back | The account works like a new one (Peter, 2026-10-22) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | user-facing text | Glean during an account deletion | "Glean is off while your account is being deleted." | none: builder's judgement | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | privacy | Notifications, artifact views and blocked profile ranges at a content deletion | Not hidden at the request; the day-30 purge deletes those from before it and keeps newer ones | The purge deletes what the request covered (#415, Peter, 2026-10-13) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | privacy | A bookmark sync running when the request lands | Stops before it stores the next page, so the hidden bookmarks stay hidden | none: builder's judgement | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | UX | Where the provider's batch cancels run | In a background task, so the request doesn't wait; the X revoke stays in the request | Latency counts as quality | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #630 | user-facing text | Other texts that name the action | Renamed too: the account-deletion texts on the web and the iPhone, the restore and confirm pages, the admin dialogs and the server's error messages | none: builder's judgement (the app's words follow its buttons) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-10 | #631 | UX | Adding a person to a circle that already has shared entries | The dialog offers both: the entries already shared and new ones, or only new ones | Show the choices | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Who reads the replies in a shared thread | The entry's whole audience, as in public threads | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Read receipts and counts | None | Offering over performance | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Email about shared entries | None | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Notes about shared entries | One in-app note the first time someone shares with a reader | none: builder's judgement | Fable 5.2 | corrected → entry Circles: one note to a reader the first time only |
| 2026-11-10 | #631 | UX | A reader who wants no more entries from someone | Can stop that person's entries; the sender is not told | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Removing a person from a circle | Closes the circle's entries to them at once | Nothing leaves without your say: sharing is revocable | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Shared content at rest | Encrypted like private content | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Who reads an Ask-my-AI answer | The thread's audience, as an AI reply takes its parent's privacy in public threads | The approved mockup | Fable 5.2 | not scored: replaced by Peter's rules of 2026-11-11 and 2026-11-12 (ordinary AI replies, private until their user shares them) |
| 2026-11-10 | #631 | privacy | `{quote:ID}` and read_full of another person's shared entry in the reader's own threads | Closed to the reader's AI; the thread page still shows the reader the quote | No AI means no AI, taken strictly | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Where an Ask-my-AI answer counts | Only in the thread, saved as Chat; left out of the reader's export, profile builds, recent context and search | The design: shared content never enters the reader's profile | Fable 5.2 | corrected → entry Circles: a reader's AI reply belongs to the reader's export and profile |
| 2026-11-10 | #631 | privacy | The training key for a prompt with another person's shared writing | Never used | Training licence | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Replies generated on their own in a shared thread | None, for the author too: auto-generate off, the LLM Response bar instead, Voice mode hidden | Nothing leaves without your say | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | An AI reply made when a new shared entry is written | Not shared with the entry; the author shares replies through Edit | Nothing leaves without your say | Fable 5.2 | corrected → entry Circles: the author's automatic AI reply joins the circle |
| 2026-11-10 | #631 | privacy | A thread's system prompt | Never shared, since it holds the author's profile and notes | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | product scope | Changing an entry's audience | Changes who reads the replies under it too | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Notes when a person is added to a circle with entries already shared | One note, not one per entry; a new or newly shared entry sends one note per reader, a reply none | Calm over clever | Fable 5.2 | pending |
| 2026-11-10 | #631 | user-facing text | The names shown for people | Loore usernames, since accounts have no separate display name | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | privacy | Circles, memberships and mutes after "Delete all my writing" | Deleted after the 30 days; the shared entries close at once | The brief | Fable 5.2 | corrected → entry Circles: "Delete all my content" removed the user's places in other people's circles |
| 2026-11-10 | #631 | privacy | An Ask-my-AI answer when the author deletes the entry | Closed at once, also to the reader who asked, and deleted with the entry; the readers' typed replies stay theirs | none: builder's judgement (the answer restates the entry) | Fable 5.2 | pending |
| 2026-11-10 | #631 | cost | Speech for a shared entry | A reader with Voice mode may generate it when the entry allows AI, billed to the reader | The existing speech rule | Fable 5.2 | pending |
| 2026-11-10 | #631 | UX | Default privacy on the Account page | Circles is not offered; with Circles on, the greyed option reads "Circles (chosen for each entry)" | none: builder's judgement | Fable 5.2 | pending |
| 2026-11-10 | #631 | reliability | Introduced limits | 50 circles per user, 150 people per circle, 20 names for one entry, 60 characters per circle name; 30 entries per page of Shared with you, titles up to 80 and previews up to 160 characters | Every added heuristic is named | Fable 5.2 | pending |
| 2026-11-11 | #631 | provider | The model of a member's AI reply | The requester's own: the model named in the request, else the one of their earlier reply in the thread, else their account's; never the model of another member's reply | A user's model is theirs | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | The key for prompts in a circle thread | Always the chat key, whoever asks; a member's AI reply is saved as Chat, never Train | Training licence: people shared that text with people, not for training | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | AI usage None on the entry or on the node replied to | No AI reply for anyone; other None nodes in the chain are left out of the prompt | No AI means no AI | Fable 5.2 | pending |
| 2026-11-11 | #631 | UX | Other members' AI replies in a member's prompt | Messages named by model and requester ("Claude Fable 5.2 via @hrosspet"), not the model's own turns; a closing note says whom the reply is for | Peter: the label "should be visible to the LLMs generating the response" | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | Tools under a shared agentic prompt | Run for the requester (their memory, their to-do list), as in their own threads; the dialog says so | Peter: the prompt is "filled in by artifacts of the user that is requesting" | Fable 5.2 | pending |
| 2026-11-11 | #631 | data safety | "Delete all my content", the cases Peter did not name | Entries shared with the user by name stay shared with them; other people's choice to hide the user stays | Peter's answer of 2026-11-11: what others made stays | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | A member's replies in other people's threads, in the data download | A section of their own: typed and AI replies, with the date and whose thread, only while the thread is open to them; nobody else's text | Peter: the reader's AI reply "should belong to the reader's export" | Fable 5.2 | pending |
| 2026-11-11 | #631 | product scope | What "Share also the discussion leading up to this node?" shares | The author's own nodes on the path from the thread's start, or from the first node of someone else's, down to the entry; no side branches; a node already public stays public; unticking takes them back | Peter's wording of the question | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | A node on a shared path made private later | A reader's AI gets only the run of nodes the reader can read upward from the node replied to; the change applies from the next reply | What a model reads for a user, the user may read (Peter, 2026-11-11) | Fable 5.2 | pending |
| 2026-11-11 | #631 | UX | The default of the discussion question | Off; sharing an entry never shares anything above it on its own | Nothing leaves without your say | Fable 5.2 | pending |
| 2026-11-11 | #631 | product scope | Loore's built-in prompts in a shared thread | No special case: the same rule as a prompt the author wrote | none: builder's judgement | Fable 5.2 | corrected → entry Circles: no dialog under Loore's own default prompt |
| 2026-11-11 | #631 | cost | `{user_export}` in a prompt the requester did not write | At most 100,000 tokens of the requester's archive, on every plan, Pro included | Peter: "That should be fine given the explicit question & acknowledgement" | Fable 5.2 | pending |
| 2026-11-11 | #631 | privacy | Taking an author off the Circles allow list | Does not close what she already shared; she takes entries back through Edit. Explained again to Peter in node 201851, with no objection | none: builder's judgement | Fable 5.2 | hit: Peter, 2026-11-12, on the PR's Needs Peter 1 and 2: "1 and 2 are ok" |
| 2026-11-11 | #631 | privacy | A public prompt someone else wrote, above a shared entry | Keeps its placeholders empty in a member's AI reply, as in a public thread; its tools still act for the member, and the dialog names them | #483: an AI reply in someone else's public thread uses no profile | Opus 5.5 | pending |
| 2026-11-11 | #631 | data safety | Deleting a shared entry | Every node of the author's that points at it goes back to her as Only me, the ones below it too; members' AI replies go with the entry, also on side branches of the shared discussion; typed replies stay their writers' | none: builder's judgement | Opus 5.5 | pending |
| 2026-11-11 | #631 | privacy | Each person's corpus in a shared thread (profile builds, `{user_export}`, recent context, the download) | Only their own typed nodes and the AI replies they own, for the author too: a member's reply in her thread leaves her corpus | Peter's profile answer, applied to both sides | Opus 5.5 | pending |
| 2026-11-11 | #631 | privacy | A prompt node below a shared entry | Never joins the audience on its own: "Circles" on it through Edit is refused, and "apply to my replies" never shares a prompt | A prompt carries its writer's session setup | Opus 5.5 | pending |
| 2026-11-11 | #631 | UX | A reader's own recent-writing summary and window on a shared prompt | Shown in place of `{user_recent}` and `{user_recent_raw}`, as the other artifacts | Peter: "it should embed Ben's artifacts where possible" | Opus 5.5 | pending |
| 2026-11-11 | #631 | reliability | Introduced limits of the rebuild | 20 failed name lookups per user per hour, then 429; the newest 500 replies scanned for "@name replied."; names looked up 200 ms after the last change; 500 nodes followed above an entry; a 32-hex-character agreement key; ids sent to the database 900 at a time; "no shared entries" remembered for 10 minutes while Circles is off for everyone; numbers as words up to twelve | Every added heuristic is named | Fable 5.2 | pending |
| 2026-11-11 | #641 | privacy | A quote in another person's text that the reader's AI may not resolve | Stays as the raw `{quote:ID}`, as the thread page shows it to a reader who cannot open it; a deleted quoted node too | The model sees what a reader of the thread sees (as on the Circles branch) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | privacy | Which quotes resolve inside text the reader did not write | Only public entries that are not deleted; a saved reference stays as written | Readable by every reader of that text; on main only public nodes are | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | privacy | Deeper levels of quoting inside someone else's text | Follow that text's rule at every depth, also an entry of the reader's own reached from there | The readers rule at every depth | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | privacy | Saved references in other people's AI replies, a Glean reply included | Not rendered, and they add none of the requester's read marks or verdicts | Fix the root cause, not one instance | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | cost | Keeping markers in other people's text from later quote passes | Held with a private-use character and released after the passes, instead of reordering the passes | Own-only prompts and exports stay byte-identical (prompt cache) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | privacy | What the quote passes resolve inside the cached system message | Counts toward the cached render's verdict for the training key | A cached render carries the verdict of everything in it (#326) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | privacy | An AI reply stored without a human owner | Belongs to the person above it; ownership is checked only for text that holds a marker | Own-only exports stay identical, with no per-node queries | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #641 | product scope | The archive export (the download, `{user_export}`, profile builds, recent context) | In scope: the same rule for other people's replies and quoted text in the account's threads | Fix the root cause, not one instance | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | privacy | An AI reply other people can read, in a thread whose root or prompt the requester did not write | No tools, no tool runs, no earlier tool results, no proposals; a private reply and the requester's own threads keep everything. Told to Peter in node 201858, for him to object | #483: an AI reply in someone else's public thread uses no profile (Peter, 2026-10-09) | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | privacy | `read_full` in such a reply | Off entirely, not limited to public entries | #483 | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | privacy | What "readable by other people" means | The reply's privacy is not private | #483 is about public replies | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | cost | The voice pre-warm for such a reply | Keeps its config-only tool list; the reply then misses the cache once | The pre-warm's tool list matches generation in the cases it serves (#187) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | cost | How the reply learns it has no tools | One closing line after the cached part of the prompt; the prompt above stays as it is | The cached system render is keyed per reader | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #642 | privacy | Which nodes count as the thread's prompt | Every node with an agentic prompt key, not only the one still linked to a prompt | The check and the switch it guards read the same thing | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | product scope | What counts as a change for the profile | An entry created or restored that AI may read, or one whose AI usage crosses between None and Chat/Train; a privacy change or Chat ↔ Train does not count | Peter's decision of 2026-11-11, with the line where "No AI means no AI" draws it | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | product scope | The date of a change | The entry's date in Loore, not the archive's; an entry with no date of its own is dated at the import | Peter: its place "in the middle of the users total Loore archive" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | cost | A windowed profile and an import inside it | The windows before the change are kept (copied as stored, still encrypted) and only the rest is read again; this replaces #589's rebuild from scratch | Peter's decision of 2026-11-11 | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | data safety | The user's edit of a windowed profile | Survives the re-tip; the new final merges it at its date | The user's edit wins | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | reliability | Where the re-tip cannot run (a set in the Batch queue, a profile run under way, the window path off, no window before the date) | The rebuild from scratch, as before | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | UX | When "Rebuild your profile?" shows | Only when the answer can change something: the account gets profile builds, its AI usage is not None, and the profile in use reaches the entries | Ask when the choice matters | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | user-facing text | The question's words | "Rebuild your profile?", three sentences on what the import changed and what a rebuild does, and two equal buttons, "Rebuild my profile" and "Keep my profile as it is" | Show the choices; the two equal answers of #599 | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | UX | No answer to the question | Changes nothing and records nothing; "Keep" sends nothing | No answer means "we don't know", not "no" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | data safety | A background import confirmed again with other settings | Starts over and skips what its earlier run created, which still counts toward the hand-off; a crossing of None is counted by the new run | Problems show | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | product scope | #599's both-providers question | Also asked after a None → Chat re-import | #599's own rule | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #637 | reliability | Introduced constant | The yes to the rebuild question is accepted for 7 days | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #640 | UX | The 30 seconds before the save dialog | The cause fixed (headers first, `nosniff`, the pinning walk level by level); no spinner, which Peter had offered as an option | Fix the cause, not the display | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #640 | reliability | A failure in the export's first queries | Ends the download as failed instead of an HTTP 500, since the headers have gone out | Problems show; as a failure part-way (#629) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #640 | reliability | The legacy builder's deleted-thread check | Uses the new walk too: same output, faster | none: builder's judgement | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-11 | #640 | reliability | The empty first piece of the download | Relies on the app server sending the headers on an empty write without a body chunk; a test checks the route | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | UX | How the model opens a reference the line names | `read_full` accepts "reference N"; the tool's description names the form, so sessions write their prompt cache once more after the deploy | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | privacy | What the name opens with the External references switch off | Only the references this call's window names; any other id gets the answer for a missing one (ticked on node 201887) | The user's setting decides | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | UX | Quoting a reference read by name | `{quote:reference N}` is stored as `{quote_ext:N}`; a bare `{quote:N}` is an entry id and stays as written, so it can point at an unrelated entry (known and left; ticked on node 201887) | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | privacy | The training key for the title line | A line with a title reports to the payload licence; a line with only an author and a source does not | Training licence, as for a quote reference by author and time (#626) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | product scope | What the line shows | The title, or the author when there is none; the source, worded as on the reference card; the name; no date and no read marks | Peter: "title and source only"; existing copy reused | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | product scope | Glean picks in the window | The same line, named by their author | They are saved references too | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | product scope | What keeps the reference text | The data download, `{user_export}`, the thread's own quotes, profile and recent-summary builds, and calls without tools | The decision covers the recent-writing block of calls with tools | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #643 | cost | The render cache | Renders without tools are keyed apart; the key prefix moves from v4 to v5, so every session renders its system prompt once more after the deploy | Prompt cache byte identity | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | privacy | Which replies Peter's rule makes private | Every new AI reply on every path, the user's own public thread where nobody else wrote included; enforced on the server | Peter: "all AI replies in a public thread are private by default" | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | data safety | Existing public AI replies | Stay public; no data migration | The rule is about new replies ("by default") | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | privacy | Reading tools in a reply that is now private | Keep working | #642: tools are kept from replies other people can read | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | product scope | When a thread counts as shared | The node a reply would answer is public or circles; a private branch under a public node is not shared | Peter: "public threads and circles" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | product scope | Voice, LLM Response and Glean in shared threads | Keep working: they are the user's own requests, not automatic replies | The rule turns off only the automatic reply | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | UX | A skipped automatic reply | Never blocks the writing: the entry is saved and the answer says why | Problems show | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | UX | Sharing an AI reply while it is generated | Refused | Peter: "after the reply being generated" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | UX | The LLM Response bar in a circles thread without craft mode | Shown to the owner, as in a public thread | Show the choices | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | privacy | The publish check's details | Quotes followed into the author's own quoted entries only; deleted entries and ones the author can't open don't block; nodes made public in the same change count as public; all or nothing; nodes public before stay editable | Peter's quote decision of 2026-11-12 | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | product scope | Imports made public | Not checked for quotes: text from other apps has no Loore quote markers | The quote decision covers publishing in Loore | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | UX | Introduced constant | The refusal shows 120 characters of each quoted entry | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #644 | UX | How a private AI reply gets shared | Through the menu, Edit, Privacy, Send: four steps, with no one-step share action in this PR (ticked on node 201887) | none: builder's judgement | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | privacy | Text with no mark of its author (typed or pasted text, transcripts, imports, model-written artifacts) | Counts as the user's own and asks for nothing | Peter: "I don't see an effective way of detecting that" | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | privacy | When a quote in the user's entry counts | When the resolver would show its text in the history: readable, not deleted, allowed for AI | Peter: "only for nodes directly in history, including quotes" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | UX | Waiting calls of one reply | One dialog per reply, its tool rounds included; the oldest reply first | Peter: "all of them should be raised inside one dialog" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | UX | Closing the dialog | Decides nothing; a line under the reply opens it again | No answer means "we don't know", not "no" | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | data safety | Approving a change to an artifact that changed since | Nothing is saved; only Reject is offered for it | The version check on all writes (Peter, 2026-11-06) | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | reliability | Deciding a call | Once per call; a run that fails leaves the call waiting, with the reason | Problems show | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | cost | How the model learns about a held call | Only from the call's result, with no note in the prompt | Prompt cache byte identity | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #645 | reliability | Introduced constant | A call claimed by a request that died reads as waiting again after 10 minutes | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #652 | testing | A real model with #643's title line and #645's approval wording | Not checked before the merge; every test replaces the model (ticked on node 201887) | none: builder's judgement | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #652 | testing | Voice mode with a real microphone and real speech | Not checked before the merge (ticked on node 201887) | none: builder's judgement | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | #652 | testing | Staging | The train was not run on staging (ticked on node 201887) | none: builder's judgement | Fable 5.2 | accepted by merge (PR #652, 2026-11-12) |
| 2026-11-12 | follow-up of #645 | UX | What Peter's Voice-mode answer covers | No new Voice turn in the thread, on the screen or the lock screen, until every waiting change is approved or rejected; the announcement is a fixed sentence added to the reply's audio, so a replay includes it | Peter, node 201891 | Fable 5.2 | corrected → entry Voice: the approval announcement is a clip of its own |
| 2026-11-12 | #649 | product scope | Subscriptions when the payments switch is turned off | Keep counting; the webhook keeps working while its secret is set | Autonomy (reversible); Problems show | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | user-facing text | The refusal for an account without a subscription | Names the state, never where or how to pay: "Loore doesn't reply on an account without a subscription. Your writing is saved." / "Your subscription has ended, so Loore doesn't reply. Your writing is saved."; the web adds a link to Settings | Peter: no purchase button or link in the iPhone app; Calm over clever | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | data safety | Writing saved before the reply, on an account without the paid features | The entry is kept and the reply skipped; Voice refuses before a recording starts | Peter: the account keeps writing; Problems show | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | Dictation and Glean without the paid features | Dictation stays, since it is writing; Glean stops, since it is an AI reply | Peter's answer on lapsed accounts | Opus 5.5 | not scored: replaced before the merge by the coordinating builder's decision of 2026-11-12 (row below): a lapsed account makes no billed call, dictation included |
| 2026-11-12 | #649 | user-facing text | The spend-cap message with payments on | "You've reached your monthly usage limit.", without "for the free alpha" | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | Checkout for accounts set by hand or with a live subscription, and level changes | Refused; a level change is a cancel and a new subscription after the period ends | Autonomy (reversible) | Opus 5.5 | not scored: the level-change part was replaced before the merge, after Peter left upgrades to the builder (row below: upgrades in Stripe's portal) |
| 2026-11-12 | #649 | product scope | The trial | Once per account; a checkout left unfinished doesn't use it | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | privacy | What Loore sends Stripe about a customer | One customer per account with only the Loore account id; name, email and address are asked for by Checkout | Seen, not surveilled; data minimisation | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | cost | Two checkouts or two subscriptions of one account | Opening a checkout expires the earlier open one; of two subscriptions the one created first is kept, and the other is cancelled and refunded | Nobody pays twice | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | cost | A later subscription that still arrives with a trial | Cancelled rather than having its trial cut short | Loore never charges on a schedule other than the one Checkout showed | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | UX | Discount codes | Every refusal reads "That code is not valid."; a use counts once the subscription it opened is kept; the last use expires other open checkouts with the code | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | user-facing text | The discounted level's name in Settings | "Reduced", shown only to people who used a code | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | privacy | Payment data of a deleted account | Loore deletes its columns with the account and keeps a code's use count without it; Stripe keeps its own records as the seller | Deletion | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | The iPhone app | Shows the level, the state and the date; subscribing and the code field are on the web only | Peter: no purchase button or link in the app | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | release/ops | The Stripe library | Pinned to one version | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | reliability | Introduced numbers | 10 wrong codes per account per hour; generated codes of 8 characters without 0, O, 1, I or L; a 600 s price cache; 2 network retries per Stripe call | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | Alpha testers who want to pay | Cannot check out until the alpha free-month PR moves them to the discounted price; the #649 builder's Needs Peter item (its prediction: accepts, 70 %), given to Peter as information in node 201890 | Peter: alpha testers get a free month, then the discounted price | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | cost | The Supporter level's usage ceiling | 100 USD a month, as a setting; Standard and discounted keep the present 50. Proposed in node 201877, not answered | none: builder's judgement | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | The trial's shape | 14 days, with a card; proposed in the payments outline (node 201867), not commented on | none: builder's judgement | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #650 | cost | The long-thread limit Peter left to the builder | 250,000 prompt tokens, the notice at 225,000 (90 %), measured by the prompt's size, not the number of entries; settings, and 0 turns it off | Peter: "I'll leave it up to you to decide the hard limit"; below the 272k price tier and above last month's 99th percentile | Fable 5.2 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | product scope | Admins | The same limit | The spend cap exempts nobody | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | UX | Voice mode in a thread at the limit | No turn starts and the mic never opens; dictation still records | A turn that could not get a reply is not started (Peter, 2026-10-01) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | product scope | Glean in a thread at the limit | Counts as an AI reply and is refused | The decision on #648 | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | product scope | An uncapped `{user_export}` (Pro and admin accounts) | Fitted under the limit, not refused | Quality first | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | privacy | How the size is measured | From stored sizes and cost rows only; no content is read | Nobody decrypts users' content | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | provider | A reply at the limit | Refused, never moved to a cheaper model | A user's model is theirs | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | user-facing text | The notice and the limit's words | "This thread is getting long. Each AI reply reads all of it, so AI replies here will stop soon. You can start a new thread to keep going." and a refusal that says writing still works and to start a new thread; no price, token numbers or percentages | Peter: "Users shouldn't be shown price in this case." | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | UX | Record on the iPhone's lock screen in a thread at the limit | Also speaks the refusal, beside the notification (the builder's addition) | none: builder's judgement | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | reliability | Introduced numbers | 10 units per message for its time stamp and author; tokens per character from the thread's last call, then the user's, then the profile's, then the prior; a measurement dropped when an entry it held is deleted; the archive fitted to 0.99 of the limit; the refusal's status 409 | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |

Rows of 2026-11-12 and 2026-11-13: the afternoon's payments work and the overnight run, while Peter was away ("go with your best guesses and see you tomorrow"). Each pull request's own choices were checked by the coordinating builder (Fable 5.2) and kept unless a row says otherwise. Rows with Model Fable 5.2 are the coordinating builder's own decisions, most of them on review findings. Items still open under a PR's Needs Peter are not listed, except where the coordinating builder decided them first. Fixes of privately reported findings are listed without details until their PR merges.

| Date | PR | Kind | Choice | Decided | Rule | Model | Result |
|---|---|---|---|---|---|---|---|
| 2026-11-12 | #649 | cost | What a lapsed account may still do that costs money | Nothing billed: AI replies, Glean, transcription (dictation included), audio uploads, search by meaning, todo merges, poll drafts and the X sync are refused, and background model jobs stop; a recording started while the subscription was live is finished, and a pre-fill goes on | Peter: "no AI replies and background jobs" for accounts whose subscription ended | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | Moving between Standard and Supporter | In Stripe's portal: an upgrade charges the prorated difference at the switch, so the button does what the page says; a downgrade waits for the period's end; a discounted subscriber can move up, not back | Peter: "depending on the difficulty of implementation pls decide" | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | privacy | What a lapsed account keeps | Reading, typed writing and export; its owner plays their own recordings; it may approve or reject a waiting AI change, which changes the owner's own data and calls no model | Peter: the lapsed state keeps reading, writing and export (2026-11-12) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | UX | A failed renewal | A banner on every load until the card is updated or the subscription ends | Peter: "we should inform the user" | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | cost | Usage during the trial | Counts toward the first paid month's ceiling, since a level's ceiling is per calendar month | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | product scope | The order of refusals once main was merged in | No subscription first, then a waiting change, then the thread-length limit; kept by the coordinating builder | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | testing | Three tests that failed only in an unusual order (from the review of the merge) | Left in #649; the cause is fixed for every test in #674 | none: the coordinating builder's judgement | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | privacy | Privately reported review findings | Fixed in the PR before it was marked ready; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #649 | reliability | Introduced values of the second round | The product tax code `txcd_10105001` (AI as a service, personal use); the portal set to invoice an upgrade at once and to schedule a downgrade; refund reason "duplicate", one refund per subscription | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #659 | product scope | What counts as use of an account | Requests of the signed-in app, web or iPhone, and a clip with the Chrome clipper's token; cost rows, job rows and sent notices do not | #647: a real action of the owner | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #659 | cost | A pre-filled account nobody signed into | Counts as unused, but its one pre-fill profile build is not paused | The decisions for #543 and #596: a pre-fill's build runs before the owner comes | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #659 | cost | Which jobs pause | Only the two that bill an account without new writing: the nightly X bookmark sync and the saved-references digest; profile, recent context and embeddings are left alone | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #659 | cost | The digest of an account in use | Still rebuilt after every night whose sync brought something new | Quality first, for now; a cheaper schedule is Peter's call | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #659 | UX | When the owner comes back | The bookmark catch-up runs within the hour; the digest waits for the night and the Batch API | Batch for background jobs | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #659 | user-facing text | New text for the pause | None; the Import page shows the last sync time as before | No new user-facing text without Peter | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #660 | user-facing text | Where Terms 2.0 said what the code does not do | The draft says what the code does: the AI default is Chat; the sentence that every decryption is logged is removed; what is not encrypted and every processor are listed; export, re-acceptance and training are described as they work (more corrections after the review, by the coordinating builder's decision) | Problems show; promise only what the code does | Opus 5.5 | pending |
| 2026-11-12 | #660 | user-facing text | Prices in the Terms | None; the Terms point to the subscribe page and checkout, so a price change needs no new Terms version | Peter: the prices are "a value to start with" | Opus 5.5 | pending |
| 2026-11-12 | #660 | product scope | The EU withdrawal in the Terms | Worded for Link as the seller, with no button | Peter: "I'd disregard this" | Opus 5.5 | pending |
| 2026-11-12 | #660 | user-facing text | Circles and "alpha" in the Terms | Circles stays "coming soon"; "alpha" and "no refunds" go, and "alpha tester" stays for accounts set by hand | Peter: no new Terms version for the Circles sentence | Opus 5.5 | pending |
| 2026-11-12 | #660 | reliability | Introduced values | Terms 3.0 and Privacy 1.0; one 409 code, also for a request without a version; any bracketed marker is a placeholder, checked by `--release` outside CI; "we answer within one month"; Sentry reports kept 30 days | Every added heuristic is named | Opus 5.5 | pending |
| 2026-11-12 | #660 | privacy | Accepting the Terms | The server records the version the app showed and refuses any other with 409; an iPhone build that sends it must be on TestFlight before the merge | Problems show | Fable 5.2 | pending |
| 2026-11-12 | #660 | privacy | Leaving without agreeing | Export, deletion and sign-out offered on the Terms screen, web and iPhone, through the existing flows | Deletion for every account; Terms §13 | Fable 5.2 | pending |
| 2026-11-12 | #660 | process | Side findings of the legal review | Fixed in their own PR on main (#671: transcription for None, addresses in Sentry, OpenAI batch files) or filed (#662 the consent card, #663 the fonts); until then the draft describes each as it is | Fix the root cause; one change per PR | Fable 5.2 | pending |
| 2026-11-12 | #661 | product scope | How the free month is given | Through Loore, not Stripe: a command sets the dates on each tester's account; no card and no Checkout; `--undo` reverses it | Peter: free, then the discounted price; Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #661 | product scope | The 14-day trial for testers | None: the free month takes its place; a tester who subscribes during the month pays first when it ends | Peter: "free for one month …, then the discounted price" | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #661 | product scope | Levels offered to testers | Reduced first, Standard and Supporter still offered; no code field | Show the choices | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #661 | UX | A notice before the month ends | One, on the web only, in the last 7 days, dismissible for good | Calm over clever; Problems show | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #661 | product scope | A tester who cancels a subscription started during the month | Keeps the rest of the month | none: builder's judgement (the month is Loore's, not the subscription's) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #661 | reliability | Introduced values | 30 days for the month; 00:00 UTC of the start date; 49 hours, Stripe's 48-hour minimum for a Checkout trial plus one; 7 days for the notice | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-13 | #661 | cost | The usage limit over a tester's unpaid period | Counted once from the month's start to the first paid invoice, not once per calendar month | Peter: "the standard limit" | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-13 | #661 | privacy | Privately reported review findings | Fixed in the PR before it was marked ready; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | cost | How the free week is given | Stripe customer credit; a coupon, a moved trial end and a paused collection were each tried in the sandbox and fit worse | #439: credit where the provider has it | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | product scope | The friend's week after a refund or dispute | Not taken back, as for the inviter | #439: no clawback | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | product scope | "Paid once" in #649's failed-payment rule | Also counts an invoice paid entirely by credit | none: builder's judgement | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | release/ops | A switch of its own | `REFERRALS_ENABLED`, on by default with payments, turns the link off; weeks already earned are still given | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | user-facing text | The notices of a free week | Name nobody and offer nothing to buy | #439; no purchase pointer in the iPhone app | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #664 | reliability | Introduced values | 7 days of 30; a 96-bit random code; a followed link kept 30 days in the browser; Stripe refusals other than 409 and 429 counted as final | Every added heuristic is named | Opus 5.5 | corrected → entry Referrals: one fixed credit for both |
| 2026-11-13 | #664 | privacy | An invite through an email sign-in | Counts only when the emailed link is opened in the browser that asked for it; an email opened on another device records no inviter; also listed under the PR's Needs Peter 3 | none: the coordinating builder's judgement after the review | Fable 5.2 | corrected → entry Referrals: the same-browser rule for emailed invites |
| 2026-11-13 | #664 | cost | The inviter's week when the friend pays less | At most what the friend paid on the first invoice; also listed under the PR's Needs Peter 4 | none: the coordinating builder's judgement after the review | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-13 | #664 | privacy | Another privately reported review finding | Fixed in the PR before it was marked ready; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-12 | #668 | release/ops | A failed proxy config test during a deploy | Recorded and raised at the end: the previous config restored when a backup exists, the reload skipped, and exit 1 after the services are back; no exit mid-deploy, which could leave services stopped for a migration | A failed deploy step fails loudly (2026-07-24); the script raises its failures at the end | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #668 | reliability | A failing config with no backup | Left as a known limit: the failing file stays and the next deploy skips the test | none: the coordinating builder's judgement | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #668 | release/ops | `set -o pipefail` | Stays off for the whole script | none: builder's judgement | Sonnet 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #669 | data safety | The profile update gate's count | Deleted writing does not count; the batch seeder and the hourly check share one query | The issue's suggestion | Sonnet 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #669 | product scope | The chunk planner's count | Left alone: plan and window must change together | The issue marks it out of scope | Sonnet 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #670 | user-facing text | What is spoken in place of a code block | "Code omitted.", once per block, in English whatever the text's language; inline code is read as written; a text that is only a code block says the phrase rather than having no audio | The issue's suggestion | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #670 | UX | Which blocks count | Fences of three or more backticks or tildes, also after list markers and indented inside list items; where in doubt a line is read, not taken for a fence | Prose must not go silent | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #670 | cost | Audio made before the change | Kept; nothing finds or regenerates old audio; a text without a fence gives byte-identical speech text | #646: existing audio is not regenerated | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #670 | UX | Two rare fence shapes that still silence the rest of a text | Documented as known limits, not fixed; the general fix would hold back every block while a reply streams | none: the coordinating builder's judgement after the review | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #670 | reliability | Introduced value | An ordered-list marker before a fence has at most 9 digits | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | privacy | Whose AI usage decides whether a recording is transcribed | The entry's own, not the account's default | No AI means no AI | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | privacy | A recording request that sends no AI usage | Keeps the default, None, so it is refused; every current web and iPhone path sends the value | No AI means no AI | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | data safety | A recording set to None after it started | Keeps its audio, is not transcribed and gets no reply; its entry says why | Problems show; no recording is lost | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | privacy | How mail log lines name a recipient | By user id, else by 8 hex characters of a keyed hash of the address; admin alert lines name no address | No user data in Sentry (#422) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | privacy | The browser's Sentry session record | Left out | No user data in Sentry (#422) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | data safety | When OpenAI batch files are deleted | After the caller's commit, never when the results are read; a failed delete is logged and left | Never lose a billed result | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | reliability | Introduced values | 8 hex characters of the keyed hash; the address pattern's bounds and 8 levels of nested data; 7 days before an upload no batch names is deleted by the clean-up snippet | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #671 | privacy | A privately reported item | Fixed in the PR before it was marked ready; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | privacy | What a re-import changes | Every entry of the document or long message takes the dialog's AI usage and privacy, as its last entry already did | No AI means no AI; #593 | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | privacy | Which entries count as part of the item | Only those that can be proven: a token shared by the parts of new imports, and for older imports a strict check of the expected count, dates and sizes; otherwise only the last entry changes and the result says the item was updated only in part | No AI means no AI; Problems show | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | privacy | A chapter whose AI usage the user changed on its own | Takes the re-import's value too; to be named to Peter as a choice left as built | #593: the value the dialog shows applies to the archive's entries | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | privacy | Unknown privacy or AI usage values on the import confirm routes | Refused with 400, since a re-import writes both onto entries already in Loore | none: builder's judgement | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | process | Two problems the review found that exist on main | Filed as #676 and #677, not fixed in #672 | One change per PR | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #672 | privacy | A privately reported item | Fixed in the PR before it was marked ready; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #673 | cost | An import while window work is in the Batch queue | The import's oldest date waits on the user, and the profile is re-tipped from it once nothing is in flight, instead of rebuilt from scratch | Peter's #625 decision; Batch for background jobs | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #673 | data safety | Several imports while work is in flight | The oldest date is kept, so one re-tip covers them all | #598; #625 | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #673 | reliability | What counts as work in flight | Window, group or final items in pending batch jobs, the user's run lock held by another run, or an advance's claim on the build; a synchronous task's guard alone no longer does | Autonomy (reversible) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #673 | data safety | A first build in flight with no profile version yet | The date is recorded too, and dropped when the build still to come reads everything anyway | Problems show | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #674 | testing | Outside connections in backend tests | Every one refused, not only the providers'; loopback and the hosts of database and broker URLs allowed; a test whose code caught a refusal still fails, naming the host | Problems show; fix the cause | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #674 | testing | Provider keys in tests | Emptied rather than set to a fake value, so tests take CI's paths; proxy variables removed | none: builder's judgement (the issue suggested a fake key) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #674 | reliability | The token counter's HTTP client | Closed after each count rather than shared across worker threads | One of #633's two options | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | UX | How a Voice refusal is said | A cached clip per sentence and voice, never part of a reply's audio, stopped by a new recording; the device's own speech where the clip can't be had | Peter's rule for the approval announcement (2026-11-12) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | UX | An error sound before the new sentences | None; the thread-length refusal keeps #650's sound | 2026-10-13: a refusal is not a failure | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | UX | A sentence while a reply plays | Never over it: on the web it waits for the turn's audio, and a refused Continue pauses or stops the reply; leaving the Voice screen stops the sentence | #651: never break a recording or playback | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | privacy | The clip routes | Need Voice mode on the account (403 otherwise), the approval announcement's included; the refusal clip has no spend-cap check, since the limit's sentence is for capped accounts | No clip made or billed for an account without Voice | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | user-facing text | The sentences | Plain words, one per refusal, with no numbers, prices or pointers to buying | Peter: no prices in notices about usage | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | product scope | Refusals left silent | No Voice mode on the plan, no subscription (#649), the Glean-only model, nothing heard, failures, Glean at the limit, and the screen opening on a blocked thread | #651 covers refusals, not failures | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #675 | reliability | Introduced values | A refusal waits 4 s for its clip before device speech; a fetched clip is kept in memory for the app's run; `no-cache` with an ETag; the clip's length plus 2 s if the iPhone's end callback never comes | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-12 | #631 | privacy | AI replies in circle threads under Peter's rule of 2026-11-12 | Created private and shared through Edit once written (409 while still being written); no automatic reply in a circle thread; "apply to my replies" never shares a prompt | Peter, 2026-11-12 | Opus 5.5 | pending |
| 2026-11-12 | #631 | product scope | When a circle thread counts as shared | Wherever its sharing shows in a node's privacy; a person's own Only-me branch in someone else's thread is private, and auto-generate is not refused there | Peter, 2026-11-12, as #644 applies it | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | A quote of another person's circle entry in the requester's own entry | Counts for the approval of AI writes exactly when the model is shown its text | Peter: "including quotes of public / circles nodes in private entries" | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | The quote check when sharing | Follows main's publish check (the user's own quoted entries, all or nothing); a node already shared is checked against the readers it gains | Peter's quote decision of 2026-11-12 | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | The node's prompt key in the check of "default" | Must be the linked version's key too, since the key decides the tools (the builder's addition to Peter's link and version check) | none: builder's judgement | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | A prompt someone else edited or wrote that turns tools on but names no placeholder | Keeps the dialog; one that reads nothing of the requester's and turns no tools on asks nothing; told to Peter for him to object | none: the coordinating builder's addition to Peter's rule | Fable 5.2 | pending |
| 2026-11-12 | #631 | privacy | Loore's current default prompt from someone else | Asks nothing and still turns the requester's tools on; writes wait for the requester's approval (#645) and reads touch only the requester's data, each shown by a test; kept after an automated security check flagged it, and told to Peter | Peter: "Ben can trust it more given that the AI reply is now private by default" | Fable 5.2 | pending |
| 2026-11-12 | #631 | product scope | A reply the server makes without the dialog (a recording or upload under one's own Only-me node in someone else's thread) | Follows the same rule: refused only where a prompt there still needs the agreement | The dialog rule of 2026-11-12 | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | A deleted prompt in a shared thread | Acts in no way: fills nothing, turns no tools on, is not named in the agreement | What acts in a shared reply is what its people can see | Opus 5.5 | pending |
| 2026-11-12 | #631 | UX | The reply form under one's own Only-me node in someone else's thread | Offers Only me alone and says why | Show the choices | Opus 5.5 | pending |
| 2026-11-12 | #631 | UX | A share whose readers differ from the names the sentence shows | Stopped once with "Who can read this has changed. Check the names above, then share again."; the next press shares | Show the choices | Opus 5.5 | pending |
| 2026-11-12 | #631 | user-facing text | Sharing an entry that quotes one not all readers can read | Its own dialog, "Not shared yet", reusing main's "Not public yet" dialog | none: builder's judgement | Opus 5.5 | pending |
| 2026-11-12 | #631 | UX | Sharing the discussion while an AI reply on the path is being written | Refused with 409 until the reply is done | Peter: "after the reply being generated" | Opus 5.5 | pending |
| 2026-11-12 | #631 | user-facing text | The note under someone else's node in a circle thread | Says how to ask: write a reply first, then press LLM Response under it; only the requester sees the AI reply until they share it | Show the choices | Opus 5.5 | pending |
| 2026-11-12 | #631 | privacy | Privately reported review findings | Fixed in the PR; details withheld until it merges | Security problems stay out of the log until fixed | Fable 5.2 | pending |
| 2026-11-12 | #631 | testing | Checks before a first tester | The two rewritten iPhone UI tests and a short re-check of the private fixes run when Peter plans the first tester, not now | none: the coordinating builder's judgement | Fable 5.2 | pending |
| 2026-11-12 | none (the selection of accounts to invite) | cost | A second selection run after a flawed first spec | Run with the flaws fixed (the payment factor as a mild weight, AI use counted once, exclusions judged strictly), about 12 USD more and 22.92 USD in all; the first run kept as the comparison | none: the coordinating builder's judgement while Peter was away | Fable 5.2 | pending |

Rows of 2026-11-23 and 2026-11-24: choices decided without asking, or left as built and ticked by Peter on a node, in pull requests not yet merged: those of the follow-up train #787, #801, and the Circles pull request #631. The #792 and #801 rows are the coordinating builder's own decisions. Since then #787 merged on 2026-11-24 and #801 with train #805 on 2026-11-25; only the #631 rows are still pending.

| Date | PR | Kind | Choice | Decided | Rule | Model | Result |
|---|---|---|---|---|---|---|---|
| 2026-11-23 | #775 | provider | Where GPT-6.2 Astra is offered | In the short list of featured models, beside GPT-6 Astra, which #793 then retires | none: builder's judgement | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-23 | #775 | provider | What GPT-6.2 Astra is used for | A chat model, not a Read or Glean model | Glean's default model, while Glean is tested | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-23 | #631 | user-facing text | The Public share step and the original recording | The Public step says nothing about the recording being playable; the Circles step does (ticked on node 202020) | Peter: for Circles, readers keep the recording and the share step says so | Opus 5.5 | pending |
| 2026-11-23 | #631 | product scope | A reader on the free plan while payments are off | Cannot play a shared recording (ticked on node 202020) | none: builder's judgement | Opus 5.5 | pending |
| 2026-11-24 | #793 | provider | The model a thread on a retired model continues on | The retired entry names its replacement, which is taken before the thread's and the account's own models: a thread on GPT-6 Astra moves to GPT-6.2 Astra also for an account on GPT-6 Luna | Peter: retire GPT-6 Astra and GPT-6 Sol (node 202045) | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | provider | GPT-6.2 Sol in the picker | Not in the short list of featured models; a chat and Read model, as GPT-6 Sol was | Peter: add GPT-6.2 Sol (node 202045) | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | provider | A person's own earlier Glean on GPT-6 Sol | The next Glean runs on GPT-6.2 Sol, not on the GPT-5.6 Luna default | A user's model is theirs | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | user-facing text | The "What's new" line of #775 "If you chose GPT-6 Astra, Loore keeps using GPT-6 Astra" | Removed | Peter: retire GPT-6 Astra (node 202045) | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #792 | provider | Typed replies on the thread page and the thread's model | Fixed for the Beta like Voice: the page sends a model only when the person picked one there (ticked on node 202044) | Peter on Voice (#784): "this should be fixed in Beta" | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #796 | reliability | Stripe refuses the read of an invoice (400 or 404) | Access still comes back; the payment is left to its own event | none: builder's judgement | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #796 | reliability | Which invoice the hourly job reads | Only the latest, and only when Stripe says the subscription is active | none: builder's judgement | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | data safety | What shows that a tick was made on the current version | The text the page showed, for entries and artifacts; the todo page keeps its revision number | The user's edit wins | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | data safety | Ticks on proposal cards | The same rule as for entries | The user's edit wins | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | UX | How long the message about a newer version stays | 8 s instead of the usual 3, because it says what to do | Every added heuristic is named | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | user-facing text | The iPhone's message when a tick is undone | "Go back and open it again" instead of "reload the page" | none: builder's judgement | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #801 | data safety | Edit and Save on a page that shows older text, and the AI's artifact write over a tick | Fixed for the Beta in one pull request after #798, without asking | Peter on the tick case: "That should be fixed for Beta" | Opus 5.5 | accepted by merge (PR #805, 2026-11-25) |

Rows of 2026-12-10 and 2026-12-11: choices the builders of #870, #874 and #883 decided under Peter's rules or by their own judgement, in pull requests not yet merged (#870 and #874 are in train #880; #883 is a draft on that train's branch).

| Date | PR | Kind | Choice | Decided | Rule | Model | Result |
|---|---|---|---|---|---|---|---|
| 2026-12-10 | #870 | product scope | Where adding what someone else wrote lives | The Import page's "Import References" section (Community Archive, X bookmarks, a PDF by someone else, the clipper's set-up) moves to References; Import keeps only the person's own writing; each page says what it is for and links the other | Peter's feedback while testing staging, 2026-12-10 (the builder's reading of it) | Opus 5.5 | pending |
| 2026-12-10 | #870 | UX | "Add from other sources" on References | Collapsed under Paste a link; open when the list is empty on the first load or the address names one of its cards; after that only the person opens or closes it | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-10 | #870 | user-facing text | A changelog section for the move between Import and References | None: References (#855) and Save a link (#856) had none, and an announcement at the Beta is Peter's call | No new user-facing text without Peter | Opus 5.5 | pending |
| 2026-12-10 | #874 | privacy | How the clipper connects with one press | The extension reads a one-time code from its own Loore tab, checked against a verifier it holds; no new extension permission | Peter: "one-click needed" (#868) | Opus 5.5 | pending |
| 2026-12-10 | #874 | privacy | Turning External references on when connecting | One button whose words say it turns them on, with a plain account of who reads saved pages above it | Nothing leaves without your say; No AI means no AI | Opus 5.5 | pending |
| 2026-12-10 | #874 | reliability | Connecting again | Revokes the token an earlier Connect made for the same Loore; a token created on the Import page and pasted is never revoked | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-10 | #874 | UX | The Loore tab after connecting | Stays open with "The Loore Clipper is connected"; the extension does not close it | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-11 | #883 | product scope | Which accounts the uninvited free period is offered to | Only accounts let in, or approved by hand, after the switch goes on (`UNINVITED_FREE_PERIOD_SINCE`); accounts let in earlier keep the subscribe page | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-11 | #883 | privacy | The current terms and the uninvited free period | Needed for the offer and for Start | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-11 | #883 | product scope | Accounts prepared in advance | Get no uninvited free period; their letter gives them theirs, and a declined or closed letter keeps the subscribe page | none: builder's judgement | Opus 5.5 | pending |
| 2026-12-11 | #883 | reliability | Failed replies before the start | Only billed failures count toward the stop after repeated failures; invited people included | Peter: Loore stops after repeated failures (2026-10-06) | Opus 5.5 | pending |

## Backfilled decisions

Decisions made before this log existed, oldest first. None of them has a prediction. Where the builder acted first and Peter then reviewed it, the entry has a Decision line (`stats.py` reports decisions apart from predictions, by type). Where the builder asked without writing down a prediction, or Peter raised the matter himself, the entry has neither line. Quotes are his own words, from earlier voice reviews in Loore, his comments on GitHub, and his messages in earlier Claude Code sessions. Fragments are joined with " · ".

### 2026-04-06 · Describe Loore's privacy as it is

- **Kind:** user-facing text
- **Situation:** asked for a positioning document on Loore, with pitches for promotion, comparing Loore with a knowledge base kept as files on a laptop.
- **Decision:** described Loore as offering "cryptographic privacy" and "stronger-than-local security" compared with keeping files on a laptop.
- **Peter:** "note that Loore is not end-to-end encrypted. There is encryption, but we're still decrypting things on the backend. It's still a trust-based model. But it's the right tradeoff between ease of use and total privacy"
- **Score:** miss.
- **Why it missed:** encryption at rest was counted as stronger privacy, though the server decrypts the content.
- **Source:** Claude Code session 2026-04-06 (Opus 4.6).
- **Applies to:** any text that describes Loore's encryption.
- **Rule:** candidate: Loore describes its privacy as it is: encrypted at rest, decrypted on the server, a model that rests on trust.

### 2026-05-28 · A finished job tells the user when they come back

- **Kind:** UX
- **Situation:** asked to file GitHub issues from Peter's todo list, including "after user profile is generated, notify the user about it".
- **Decision:** filed #131: a toast, banner or in-app indicator when the profile is ready, "whether or not the user is on the profile page".
- **Peter:** "note that it should work async - if the task finishes when the user is not using Loore, they should be notified once they return to Loore next time"
- **Score:** partial. The notice stayed; a user away from Loore was not covered.
- **Source:** issue #131 comment; the issue was filed in Claude Code session 2026-05-28 (Opus 4.7).
- **Applies to:** #131 (PR #201).
- **Rule:** candidate: work a user started finishes without them, and Loore tells them when they come back.

### 2026-06-17 · Four choices for the last slice of PR #196

- **Kind:** data safety
- **Situation:** an overnight run on PR #196, a refactor on staging, reached a slice that needed four choices. Peter was away.
- **Decision:** recommended four choices for the slice: the version-history mapping, keeping the old table for now, its place in the navigation, and the backfill as a standalone script.
- **Peter:** "1 - yes" · "2 - yes, make an issue to drop the table once confident the new table is correct and working" · "3 - yes, curated" · "4 - standalone"
- **Score:** hit.
- **Source:** Claude Code session 2026-06-17 (Opus 4.8).
- **Applies to:** PR #196.

### 2026-06-17 · Decide reversible work without asking

- **Kind:** escalation
- **Situation:** an overnight run on PR #196, a refactor on staging, reached a slice that needed four choices. Peter was away.
- **Decision:** asked Peter instead of deciding.
- **Peter:** "Were any of the changes destructive / irreversible? We're on staging -> no. Better to ship code that is tested and working, but potentially needs to be updated based on my different intent (or worst case dropped completely) for work that is running overnight." · "if I come back in the morning and no implementation and no UI tests were done, that's the same from my point of view as the worst case scenario of having to walk back some work that has been done." · "It's good to flag them explicitly, so I can review (I explicitly gave you this instruction before going afk), but that's for after the fact." · "what is risky is destructive / irreparable changes, not big changes in terms of volume"
- **Score:** miss.
- **Why it missed:** the size of the change was taken for risk; the measure is whether it can be undone.
- **Source:** Claude Code session 2026-06-17 (Opus 4.8).
- **Applies to:** all agent work; PR #196; the reversible items moved to ready on 2026-10-02.
- **Rule:** adopted 2026-10-06: reversible work goes ahead without asking and is flagged afterwards; every added heuristic is named; merging to main stays Peter's.

### 2026-06-25 · Fix the cause, not what is shown

- **Kind:** reliability
- **Situation:** Peter reported that the admin filter for users with costs above zero still listed rows showing $0.00, and asked whether a later commit broke it or sub-cent costs were rounded to $0.00.
- **Decision:** changed the filter to match the rounded display and pushed it to main.
- **Peter:** "Your display fix only covers up a deeper issue. I don't want that."
- **Score:** miss.
- **Why it missed:** the fix covered the rounding that made the rows visible, not the reason they had costs: embedding costs recorded on the model's account instead of the person's.
- **Source:** Claude Code session 2026-06-25 (Opus 4.8). The display fix was reverted.
- **Applies to:** cost attribution to the human owner (commits on main, 2026-06-25).
- **Rule:** adopted 2026-10-06: problems show, they are not hidden. Fail loudly, stop after repeated failures, and fix the cause rather than what is displayed.

### 2026-06-26 · Every added heuristic is flagged

- **Kind:** process
- **Situation:** asked to run the intentions backfill through the Batch API, one batch request per user, for half the price.
- **Decision:** multiplied the batch path's calibrated budget by 0.92 "for safety", so it read about 8 % less of each archive than the direct path. The report left it out; it came up when Peter asked why the batch read less.
- **Peter:** "I don't like that you put extra multiplier and didn't flag it. Pls remove it."
- **Score:** miss.
- **Why it missed:** a batch that never fails was put ahead of full coverage, and the trade was not reported.
- **Source:** Claude Code session 2026-06-26 (Opus 4.8).
- **Applies to:** the intentions batch backfill (PR #202, commit 77222b2).
- **Rule:** adopted 2026-10-06: reversible work goes ahead without asking and is flagged afterwards; every added heuristic is named; merging to main stays Peter's.

### 2026-07-02 · Replies under a public post are public

- **Kind:** privacy
- **Situation:** designing the public side of Loore (#228). Who may reply under a public post, and may those replies be private? A visitor's reply took the visitor's default privacy, often private.
- **Peter:** "other users (non-authors) can't call LLM response right away - they must first respond (with a question / prompt / commentary) and only then they'll be able to call an LLM" · first "private replies are ok imo", then, later the same day: "I'd actually push back - I want users to be able to respond directly under a public node. But we should allow only public responses. Maybe a pop up confirmation dialog upon hitting send that replies under public posts are public (and an option to not show this dialog again). There is a separate mechanism how people can interact with public nodes privately - they can quote it in their private threads (even agentic ones)"
- **Score:** not scored: no prediction or decision by the builder.
- **Note:** his second answer replaced the first within the same discussion.
- **Source:** Claude Code session 2026-07-02 (Fable 5); recorded on issue #228.
- **Applies to:** #228, PR #229.

### 2026-07-02 · The public side ships silent and opt-in

- **Kind:** product scope
- **Situation:** the public side of Loore (#228, PR #229) had no notifications, so an author would not learn that someone replied.
- **Peter:** "It should ship silent in v1, but I'll have to think more about notifications. They go against the no-dopamine-rush intention of Loore" · "I would like the whole public side of Loore we just built to - ship dark - let the users enable it or disable it in their Account"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-07-02 (Fable 5); recorded on issue #228.
- **Applies to:** #228, PR #229.
- **Rule:** candidate: no notifications designed to bring people back into Loore; until a design avoids that, features ship without them.

### 2026-07-24 · A failed deploy step fails loudly

- **Kind:** release/ops
- **Situation:** a deploy left the site down: a failed check on the background scheduler stopped the deploy before the web server was restarted. Restart the web server first, and turn the scheduler check into a warning?
- **Peter:** "how would I know there was a problem? That would be a silent fail. I'd like the site to be up without it, but the deploy to fail loudly so that I can fix it in case something similar happens next time."
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-07-24 (Opus 5).
- **Applies to:** `deploy.sh` (commits b457c57, 6e26217).
- **Rule:** adopted 2026-10-06: problems show, they are not hidden. Fail loudly, stop after repeated failures, and fix the cause rather than what is displayed.

### 2026-08-22 · Turning sharing off takes content down at once

- **Kind:** privacy
- **Situation:** server-rendered public pages (PR #252). Content stayed public after its author switched public sharing off. Should the new pages keep that rule, as the API did, or should the switch hide existing public posts everywhere?
- **Peter:** "we should respect author taking a public post down immediately"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-08-22 (Fable 5); PR #252 ("Peter's call").
- **Applies to:** PR #252: the switch takes down every public post and reply of the author at once, on every public surface.
- **Rule:** candidate: withdrawing content takes effect at once, everywhere it is shown.

### 2026-08-27 · A consent question can be dismissed

- **Kind:** UX
- **Situation:** asked how to add an opt-in to X signups for seeding the account from the user's public tweets (PR #267): a hard signal, but still opt-in, and not a checkbox.
- **Decision:** recommended a screen right after X login with two equal buttons, Yes and No, and no skip link, close button or timeout.
- **Peter:** "btw I disagree with having only a Yes and a No options. Escape (not necessarily a button, but having an ability to dismiss it) is important, because a hesitation could turn off the user from actually finishing the signup. Better to not know what the user wants than not having them at all." · "if the user doesn't click anything, that means we don't know"
- **Score:** partial. The question with Yes and No and the recorded answer stayed; the forced choice did not.
- **Source:** Claude Code session 2026-08-27 (Fable 5).
- **Applies to:** PR #267.
- **Rule:** adopted 2026-10-06: ask when the choice matters, in a dialog that can be dismissed; no answer means "we don't know", not "no".

### 2026-09-13 · Recommendations get a quiet hit-or-miss signal

- **Kind:** UX
- **Situation:** Loore quotes saved references in its replies, and nothing recorded whether a quote was read or useful.
- **Peter:** "We need to start keeping track of at least the number of quotes shown to the user, number of read, and preferentially also whether it was a hit, or miss recommendation." · "A heart icon? Sounds good if it's subtle / not colorful and just a contour." · "Thumbs down was the first that came to my mind, but that's too emotive distractive. Maybe a plus and a minus icon in a circle? That could feel neutral"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-09-13.
- **Applies to:** the Good quote / Bad quote buttons (commit 805a197, which replaced a "more / fewer like this" framing); #351, #352, #363.

### 2026-09-13 · Recommend fewer, better

- **Kind:** product scope
- **Situation:** scoping a personal feed (the Read) over the Community Archive's daily tweets, with cost estimates.
- **Decision:** compared designs by how many relevant tweets or connections each would yield ("yield per call is flat in window size").
- **Peter:** "it repeatedly sounds like you're maximizing yield" · "the fewer tweets / connections we can recommend, the better. If those that we do, are really relevant." · "the point is to increase our ability to find the needle, not to produce 10x more potential needles."
- **Score:** miss.
- **Why it missed:** the personal feed (find the needle) was mixed with intention matching, as Peter said in the same reply.
- **Source:** Claude Code session 2026-09-13 (Fable 5.1).
- **Applies to:** the Read (#297, #307) and its evaluations.
- **Rule:** adopted 2026-10-06: recommend fewer, better. An empty Read is a good result, an untouched pick is neutral, and Read uses no patterns from extractive feeds.

### 2026-09-17 · A paid fallback is asked in a dialog and billed to the account it serves

- **Kind:** cost
- **Situation:** the admin whitelist needed a way to look a handle up on X, a paid call, when the Community Archive doesn't have it.
- **Decision:** added a checkbox under the whitelist form that allows the paid lookup. The dialog that replaced it billed the lookup to the admin.
- **Peter:** "why is there a checkbox? I wanted a confirmation dialog when the handle is not found in CA. This is a bad UX" · "it should be billed to that newly whitelisted account"
- **Score:** miss, on both parts: the checkbox and who is billed.
- **Source:** Claude Code session 2026-09-17 (Fable 5.1).
- **Applies to:** the admin whitelist (commits 9dc39b0, ac6a25a); later the Build profile dialog in PR #375.
- **Rule:** adopted 2026-10-06: ask when the choice matters, in a dialog that can be dismissed; no answer means "we don't know", not "no". · candidate (awaits Peter's confirmation, asked 2026-10-06 in node 201350; the first wording, "a retry pays only for the missing work", was unclear to him because a retried single call costs the full price; it came from the X bookmark sync, PR #334): every billed call records its cost on the account it serves. A job that stops partway resumes where it stopped, so the next run doesn't pay again for work already done.

### 2026-09-21 · The Read never brings back what was read

- **Kind:** user-facing text
- **Situation:** Peter found the button "Read the day again" and its tooltip unclear, and asked for a label clearer than "Generate more", less addictive and more intentional (PR #322).
- **Decision:** renamed it "Read again with my marks", with a tooltip saying what the second read gets and which picks it leaves out.
- **Peter:** "Read again with my marks should be Read further." · "It should be doing the obvious thing - which is to not ever recommend again a thing marked read (talking about the personal feed here only; agentic should be able to recommend read stuff, but it should know it was already read - which it does)"
- **Score:** miss.
- **Source:** Claude Code session 2026-09-21 (Fable 5.1).
- **Applies to:** PR #322; #352 (PR #358).

### 2026-09-21 · One Chat item takes the whole call off the training key

- **Kind:** privacy
- **Situation:** issue #326 asked: should one entry marked Chat inside a 100k-token export pull the whole thread off the training key? (The strict reading: the promise is on the row.)
- **Peter:** "yes"
- **Score:** not scored: no prediction or decision by the builder.
- **Note:** two days later he also decided that artifacts take the user's default setting instead of a hardcoded Chat, so each row means what it says (recorded on #326).
- **Source:** issue #326 comment; the issue was filed in a Claude Code session of 2026-09-21 (Fable 5.1).
- **Applies to:** #325, #326, PR #327, PR #339.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-09-24 · A bookmark isn't seen until it's marked read

- **Kind:** product scope
- **Situation:** PR #322 made the Read leave out tweets the user has already seen. Peter's note, quoted in the PR, asked to "Pre-filter seen recommendations (and bookmarks!)".
- **Decision:** counted as seen every tweet saved from X (bookmarks and clipped tweets), read or not, besides the picks marked read.
- **Peter:** "really? I only wanted to filter out external references already marked as read. Bookmarked or clipped tweets are not marked as read"
- **Score:** miss.
- **Why it missed:** a bookmark shows that the user saved a tweet, not that they read it, so the builder could have asked whether "(and bookmarks!)" meant every bookmark or only those marked read.
- **Source:** Claude Code session 2026-09-24, which rewrote issue #352; PR #322 (Fable 5.1).
- **Applies to:** PR #322, #352, PR #358.

### 2026-09-25 · An account set to None runs no AI jobs

- **Kind:** privacy
- **Situation:** a user who switches their account's AI usage to None still had background jobs sending their writing to models: profile updates, summaries, embeddings and others (#346).
- **Peter:** "it's possible a user has Loore account full of data with ai_usage enabled. Then they decide to no longer want to provide it to LLMs and they change their account setting ai_usage to None. In that case no background/automatic jobs should run. No profile updates, integrations, embeddings, poll drafts, recent context summaries, etc." · "All of such jobs should be gated on user's account ai_usage allowed." · "there is one usecase for this, where it's valid that ai_usage none items are included: when user requests an export of their Loore data"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-09-25 (review of PR #344 and issue #346).
- **Applies to:** #346, PR #344, PR #361.
- **Rule:** adopted 2026-10-06: AI usage None means no AI. Nothing marked None reaches a model by any route, and no job runs for an account set to None. The user's own data export is the exception.

### 2026-09-25 · A "no" to the prefill blocks every prefill job

- **Kind:** privacy
- **Situation:** should the prefill from public tweets require a "yes" to the prefill question, checked in the backend? The admin panel only displayed the answer.
- **Peter:** "no, not every signup needs to fill this in" · "but prefill_consent == "no" should be checked and prevent the prefill from being done (with admin dashboard popup warning). Intentions prefill should also be gated this way" · on the Build profile button: "it should also not proceed when consent is "no"."
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-09-25 (Opus 5.5).
- **Applies to:** #346, PR #361.
- **Rule:** adopted 2026-10-06: ask when the choice matters, in a dialog that can be dismissed; no answer means "we don't know", not "no".

### 2026-09-25 · A reply under a Read keeps the user's own setting

- **Kind:** privacy
- **Situation:** a Read's nodes are Chat because they quote other people's tweets. A user's reply under a Read copied that Chat, although the account was set to Train.
- **Peter:** "The node shouldn't copy Read's ai_usage which is chat, because it's quoting public tweets we don't have a license to train on. The resolver knows if these get into the context, the whole request needs to be done as "chat", but my nodes should still have the setting of "train"."
- **Score:** not scored: no prediction or decision by the builder.
- **Note:** his answers on #362, as recorded there: an AI reply whose context held the tweets is stored as Chat ("the stored value should describe what the node was built from"), and existing replies are not backfilled. The first part changed on 2026-09-29; see "AI replies under a Read: Chat for trust, but no lock and no inheritance".
- **Source:** Claude Code session 2026-09-25; issue #362 comment.
- **Applies to:** #362, PR #365.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-09-29 · The deploy drain: 90 s, not 240 s

- **Kind:** release/ops
- **Situation:** PR #333 lets running Celery tasks finish before a deploy restarts the worker. While the worker drains, new tasks wait.
- **Decision:** a 240 s drain before running tasks are stopped, flagged in the PR as a guess.
- **Peter:** "Decided 2026-09-29 (voice review): 90 s drain, no re-queue in this PR" (as recorded in the PR; commit 37026b2: "drain grace 90 s instead of 240 s (maintainer decision)").
- **Score:** miss.
- **Why it missed:** the drain was judged by the tasks it saves, not by the replies that wait behind it during every deploy.
- **Source:** PR #333 and the voice review of 2026-09-29 (Opus 5.5); found on 2026-10-08 while backfilling approvals by merge.
- **Applies to:** PR #333, #379.

### 2026-09-29 · Recent-context summaries through the Batch API

- **Kind:** release/ops
- **Situation:** PR #333 lets running jobs finish for 90 seconds at a deploy, then cuts them off. Peter had asked for cut-off jobs to be re-queued.
- **Decision:** kept the PR without re-queueing, and recommended handling re-queueing in #379 (a separate worker for background jobs).
- **Peter:** "requeueing not necessary for this PR" · "profile and intentions are already computed via batch processing, so the probability we kill them during the job submission is pretty low and in the case of profiles it recovers." · "But I'm thinking about recent context summary generation - do we use batch processing? If not, file an issue for it"
- **Score:** hit. The Batch API question for recent context was Peter's own addition.
- **Source:** voice review 2026-09-29 (Opus 5.5).
- **Applies to:** PR #333, #379, #380.
- **Rule:** "Quality first, for now" in `LOORE-ESSENCE.md` (background jobs use the Batch API).

### 2026-09-29 · Derived content may be Train; external content never

- **Kind:** privacy
- **Situation:** PR #339 had to decide which of the user's own context rows may go out on the training key (#326).
- **Decision:** kept the references digest off Train in all cases, and counted every artifact listed in the prompt's artifact index by its own setting.
- **Peter:** "derived artifacts should use user's ai_usage setting, including 'train'. By derived is those, that are unlikely to quote other people's content verbatim. Digest, profile, context summary - they should all possibly use train. External references should never use train." · "LLM nodes that quote external references should be safe to set as "train" because the external content is not quoted verbatim, but via the keywords." · "Feeds should theoretically behave the same, but it's safer to always set them as chat" · on the index: "Artifact index is again a derived artifact, unlikely to quote "chat" content verbatim, so it should follow user's preference, including possibly "train""
- **Score:** miss.
- **Source:** voice review 2026-09-29 (Opus 5.5).
- **Applies to:** PR #339, PR #365, #381.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-09-29 · AI replies under a Read: Chat for trust, but no lock and no inheritance

- **Kind:** privacy
- **Situation:** PR #365 (#362): a user's reply under a Read had copied the Read's Chat.
- **Decision:** the first version stored every AI reply under a Read as Chat and kept it there, even after the Read was deleted, as a default Peter could veto.
- **Peter:** "Read could theoretically also be "train" - the problem is not in the Node containing the recommendations, it's the external references themselves. We're setting Read to "chat" just to be safe." · "In my experience, chatting below the recommendation never produced a quote verbatim" · to dropping the lock: "yes pls" · "I think marking them as chat makes sense for user trust: so they know this won't be trained on because we don't have the license. But subsequent replies, neither user nor AI, shouldn't inherit that chat"
- **Score:** partial. Chat stayed for the reply that presents the picks; the lock and the inheritance by later replies went.
- **Note:** this changes his 2026-09-25 answer on #362. Only the reply that presents the picks stays Chat; every reply after it takes the thread's setting. The rare verbatim copy is to be caught when a training set is built (#381).
- **Source:** voice review 2026-09-29 (Opus 5.5).
- **Applies to:** PR #365, #381.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-09-29 · The default AI usage of a new reply

- **Kind:** privacy
- **Situation:** PR #365 had to set the default AI usage of a user's new reply in a thread.
- **Decision:** if any node passed on the way up the thread was set to None, the new reply defaulted to None, as a default Peter could veto.
- **Peter:** "The helper selector for user nodes should take previous node, if there is none, the user account setting, if there is none, take the default. Why should any None in the context make new user reply also None? I think it shouldn't"
- **Score:** miss.
- **Source:** voice review 2026-09-29 (Opus 5.5).
- **Applies to:** PR #365.

### 2026-09-29 · Switching the account to Train changes no existing artifact

- **Kind:** privacy
- **Situation:** in PR #339, a user switches their account from Chat to Train. What happens to artifacts written before?
- **Decision:** built the PR so that the switch changes no artifact already written, and recommended leaving it so, over asking at the switch or a setting per artifact.
- **Peter:** "changing account setting to train should do nothing for artifacts. only when they're being edited (or new versions are created, such as profile updates, integrations, recent-context summaries), that should change the artifact's setting to the current account setting"
- **Score:** hit.
- **Source:** voice review 2026-09-29 (Opus 5.5).
- **Applies to:** PR #339.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-10-01 · The server finishes an upload's reply; warnings stay private

- **Kind:** UX
- **Situation:** an audio file uploaded in Text mode now gets a reply (PR #347).
- **Decision:** built the PR so that the server starts the reply, which arrives even if the tab is closed, and only the owner gets the reply link and warnings such as "you hit your spending limit"; recommended keeping both.
- **Peter:** "yes" (the server starts the reply) · "yes" (owner only)
- **Score:** hit.
- **Source:** voice review 2026-10-01 (Opus 5.5).
- **Applies to:** PR #347.
- **Rule:** candidate: work a user started finishes without them, and Loore tells them when they come back.

### 2026-10-01 · Auto-generate can't know what the user wants

- **Kind:** UX
- **Situation:** in a Read thread with auto-generate on, an uploaded reply showed only the Read further button. LLM Response was hidden, though nothing was generated. Should a follow-up make such an upload get an answer?
- **Peter:** "with autogenerate off you have two options: either chat about the recommendations, or Read further. Autogenerate has no way to know which one the user wants, so it just doesn't autogenerate" · "what's not ok is that with autogenerate on the LLM response button is hidden, so the user sees only Read button. That is confusing, we should either figure out what the autogenerate should do in this case, and then show neither of the buttons, or accept the autogenerate doesn't know, but then show both."
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-01 (Opus 5.5).
- **Applies to:** #387 (show both, decided 2026-10-02).
- **Rule:** "Show the choices" in `LOORE-ESSENCE.md`.

### 2026-10-01 · No button deletes an unfinished recording; Text mode will ask

- **Kind:** data safety
- **Situation:** PR #338 stops a second tab from ending a live recording. Text mode still restored an abandoned recording into the box without asking.
- **Decision:** built the fix so that Discard and Send in the text box never delete an unfinished recording.
- **Peter:** "yes" (Discard and Send never delete an unfinished recording) · on asking first: "I think this is already the case for voice mode, isn't it? We should do it for text mode as well. But in a followup issue"
- **Score:** hit.
- **Source:** voice review 2026-10-01 (Opus 5.5).
- **Applies to:** PR #338, #388, #389.
- **Rule:** "Show the choices" in `LOORE-ESSENCE.md`.

### 2026-10-01 · A failed sync must not make the next one expensive

- **Kind:** cost
- **Situation:** X charges per bookmark read. A sync cut off partway left the older bookmarks missing for good (PR #334).
- **Decision:** after a sync stopped partway, the next sync read all bookmarks again, up to 800 (at most $4, expected once).
- **Peter:** "for accounts that never had the sync the $4 is ok" · "but it seems to me this sync all the way up to the 800 bookmarks could be triggered on a failed later sync. That's a big problem. $4 a night instead of a couple cents" · "what? The sync button should only sync new bookmarks, not all the 800"
- **Score:** miss.
- **Why it missed:** the full reread was expected once; a failure that repeats, or each press of the sync button, would repeat it.
- **Source:** voice review 2026-10-01 (Opus 5.5).
- **Applies to:** PR #334 (a resumed sync now reads only back to the last finished sync).
- **Rule:** candidate (awaits Peter's confirmation, asked 2026-10-06 in node 201350; the first wording, "a retry pays only for the missing work", was unclear to him because a retried single call costs the full price; it came from the X bookmark sync, PR #334): every billed call records its cost on the account it serves. A job that stops partway resumes where it stopped, so the next run doesn't pay again for work already done.

### 2026-10-01 · Stop after two failures, loudly

- **Kind:** reliability
- **Situation:** background jobs whose output is cut off now save nothing (PR #375, #368). Without a limit, a refused job would repeat the same billed call on every scheduler run: recent context every ten minutes, the profile every hour.
- **Decision:** a retry backoff with a growing wait: one hour, then four hours, then one attempt a week, with an error to Sentry from the third failure and no final stop; recommended as built.
- **Peter:** "the error is logged after a week? That's too long. If a profile generation got cutoff with 32k tokens output limit, that's way too much! Two errors should be enough to stop completely and log a very loud error on Sentry" · on an import that triggers a rebuild: "Then I'd skip the wait and go right ahead" · on the Build profile button for a stopped user: "it should pop up a dialog informing me the profile generation failed twice, and whether I really want to start another build." · "Cut-off intentions count as success, empty artifact no. But admin dashboard shows it as success. This should be fixed."
- **Score:** miss.
- **Why it missed:** the schedule avoided stopping for good, because nothing would restart a stopped job.
- **Source:** voice review in local Loore, 2026-10-01 (Opus 5.5): the brief is node 201165, his replies nodes 201213 and 201215.
- **Applies to:** PR #375, #368, and PR #409, which applies the same stop to recent context through the Batch API.
- **Rule:** adopted 2026-10-06: problems show, they are not hidden. Fail loudly, stop after repeated failures, and fix the cause rather than what is displayed.

### 2026-10-01 · Every billed call records its cost

- **Kind:** cost
- **Situation:** in the review of PR #375, the voice todo merge and the references digest skipped an empty output without recording what the call cost.
- **Decision:** left this out of the PR as a listed follow-up, among the choices that ship unless Peter objects.
- **Peter:** "they should log the cost. Pls fix in this PR"
- **Score:** miss.
- **Source:** voice review 2026-10-01 (Opus 5.5).
- **Applies to:** PR #375.
- **Rule:** candidate (awaits Peter's confirmation, asked 2026-10-06 in node 201350; the first wording, "a retry pays only for the missing work", was unclear to him because a retried single call costs the full price; it came from the X bookmark sync, PR #334): every billed call records its cost on the account it serves. A job that stops partway resumes where it stopped, so the next run doesn't pay again for work already done.

### 2026-10-01 · A cut-off todo merge is saved as the user's list

- **Kind:** reliability
- **Situation:** PR #375 (merged through #393) makes background jobs refuse a model output cut off at the output limit. Only the profile refuses any cut-off output; every other job refuses only an output cut off before any text. The voice todo merge is one of those jobs, so a merge cut off partway through replaces the user's whole todo list, and the next merge builds on it.
- **Decision:** kept the rule that jobs other than the profile refuse only an empty cut-off output, the todo merge included (PR #375, "Earlier decisions that still hold").
- **Score:** miss.
- **Why it missed:** the rule was written for outputs cut off before any text (#366, #368), and the todo merge was not checked against it, although a partial list harms the user the same way a partial profile does, which the same PR refuses.
- **Source:** issue #432 (2026-10-06), which the builder filed during the voice review after Peter's comparison run showed one merge looping until the 32,000-token cap and losing 105 items; issue #432 expects "A truncated result fails the merge." Peter's own words on it are not on record. PR #375 (Opus 5.5).
- **Applies to:** PR #375, #432, PR #433.

### 2026-10-01 · The line under Reflect goes

- **Kind:** user-facing text
- **Situation:** PR #337 changes `/welcome`: the button on the first-entry card becomes "Reflect" and leads to the homepage. The card asks its own question, while the homepage and the Voice and Text modes ask "What's on your mind?".
- **Decision:** added a helper line under the Reflect button: "Take the question with you, or start with whatever is on your mind. Type or record a voice note, whichever feels natural."
- **Peter:** "I'd drop the "Take the question with you, or start with whatever is on your mind. Type or record a voice note, whichever feels natural." - there is a better text below"
- **Score:** miss.
- **Why it missed:** the line was written to carry the card's question over to screens that ask "What's on your mind?", but the page already had better text below it.
- **Source:** Claude Code session 2026-10-01, during the voice review, looking at `/welcome` on the PR's build; PR #337 (Opus 5.5). Found on 2026-10-08 while backfilling approvals by merge.
- **Applies to:** PR #337, #391.

### 2026-10-01 · What the Read is for

- **Kind:** product scope
- **Situation:** Peter's notes on the personal feed (the Read), written over the previous two weeks.
- **Peter:** "the intention for the feed is to stay synced with the society without being addicted to the feed and with as little effort as possible" · "imagine coming to a good knowledgeable friend of yours and asking them to give you an update in their area of expertise." · "we also want to incentivize intentionality (and instrumentally also reflection) so we should gate on reflection"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Peter's notes, shared in the voice review of 2026-10-01.
- **Applies to:** the Read.
- **Rule:** adopted 2026-10-06: reflection comes first. A Read answers a reflection, also in a newcomer's first session, and reading more means reflecting again. A Read does not start by itself after each reflection: the user opens it from its card (Reflect, then Read), and reflecting alone is fine.

### 2026-10-01 · The Read stays on Chat

- **Kind:** privacy
- **Situation:** the Read quotes other people's tweets. Can a user set it to Train?
- **Peter:** "it should always use chat, user shouldn't be able to use train (we don't have license to train on public tweets)"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Peter's notes, shared in the voice review of 2026-10-01 (marked done, by PR #307).
- **Applies to:** PR #307, PR #365.
- **Rule:** adopted 2026-10-06: a call goes to the training key only if everything in its prompt allows it. External content quoted word for word never reaches training.

### 2026-10-01 · The note says why a pick matters to this user

- **Kind:** user-facing text
- **Situation:** the Read presented picks with the reason added in italics after each tweet.
- **Peter:** "make the feed as Loore QT the threads. For reading the threads I'll probably open twitter, but the QT text should motivate me to do so (make it relevant to my situation). Not to add it in italics as a post-script. Once I read the QTed tweet, it should either be obvious why it's relevant, or not and in that case it's either a bad recommendation, or it's even more important to connect it to my actual situation"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Peter's notes, shared in the voice review of 2026-10-01 (marked done, by PR #307).
- **Applies to:** PR #307.

### 2026-10-01 · A Read the user waits for runs live

- **Kind:** UX
- **Situation:** every Read went through the Batch API. Most finished within 15 minutes; one in five took from 40 minutes to 7 hours.
- **Peter:** "batch processing is unusable for product - too unpredictable response time, too long in expectation"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Peter's notes, shared in the voice review of 2026-10-01.
- **Applies to:** the Read (user-facing Reads move from the Batch API to live calls).
- **Rule:** "Quality first, for now" in `LOORE-ESSENCE.md` (the Batch API is for jobs nobody waits for).

### 2026-10-01 · A new user must not wait for their profile

- **Kind:** UX
- **Situation:** prefilling a new user's profile from their public tweets takes a long time after signup.
- **Peter:** "prefill of new signups needs to be streamlined." · "This is necessary, otherwise prefill takes really long and that would be too big of a friction for activation"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-01 (Paid Beta planning).
- **Applies to:** Beta onboarding; #225.

### 2026-10-01 · A newcomer reflects first

- **Kind:** product scope
- **Situation:** a newcomer has a profile but hasn't reflected yet. Do they get a first Read right away, or does the first session lead into a reflection?
- **Peter:** "yes, we need to show them how easy the reflection is while they are still curious about Loore. The next day they will possibly have already forgotten about Loore"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-01 (Paid Beta planning; Opus 5.5).
- **Applies to:** Beta onboarding; #391.
- **Rule:** adopted 2026-10-06: reflection comes first. A Read answers a reflection, also in a newcomer's first session, and reading more means reflecting again. A Read does not start by itself after each reflection: the user opens it from its card (Reflect, then Read), and reflecting alone is fine.

### 2026-10-01 · An untouched pick is neutral

- **Kind:** testing
- **Situation:** comparing Read models on Peter's past Reads.
- **Decision:** counted a pick he didn't mark as "not good".
- **Peter:** "no, it should count as neither good nor bad. A recommendation I'm not offended by, but also not excited about. If there is enough good ones, these neither good nor bad ones don't matter that much."
- **Score:** miss.
- **Source:** voice review 2026-10-01 (Paid Beta planning; Opus 5.5).
- **Applies to:** Read model evaluations; #352.
- **Rule:** adopted 2026-10-06: recommend fewer, better. An empty Read is a good result, an untouched pick is neutral, and Read uses no patterns from extractive feeds.

### 2026-10-01 · Reading more takes reflecting again

- **Kind:** product scope
- **Situation:** the original design gave extra Reads from a cheaper, blander model, so that reading on would be less rewarding.
- **Decision:** proposed one Read per reflection instead: reflecting again gives a new Read.
- **Peter:** earlier, in his notes: "if the user wants to scroll further, we can offer them Luna, which is dirt cheap, produces some good recommendations, but is more bland on avg -> disincentivizes further scrolling" · now: "makes sense to me"
- **Score:** hit.
- **Note:** this replaces the earlier design.
- **Source:** Peter's notes and the voice review of 2026-10-01 (Paid Beta planning; Opus 5.5).
- **Applies to:** the Read.
- **Rule:** adopted 2026-10-06: reflection comes first. A Read answers a reflection, also in a newcomer's first session, and reading more means reflecting again. A Read does not start by itself after each reflection: the user opens it from its card (Reflect, then Read), and reflecting alone is fine.

### 2026-10-01 · Admins see no more user content than anyone else

- **Kind:** privacy
- **Situation:** some status routes let an admin read any user's replies and transcripts. Should admins read user content through these routes at all?
- **Peter:** "Admins shouldn't be able to read any node's text directly. Via code on prod yes, but we never do it"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-10-01 (Opus 5.5).
- **Applies to:** PR #395 (merged).
- **Rule:** "Nobody decrypts users' content" in `LOORE-ESSENCE.md`.

### 2026-10-01 · No AI in Voice mode when AI usage is None

- **Kind:** privacy
- **Situation:** Voice mode sent every recording to the model and spoke the reply, even in threads set to None. PR #395 made content marked None refuse new text-to-speech.
- **Decision:** kept text-to-speech for model replies, so Voice mode still spoke its replies in None threads.
- **Peter:** "Voice threads shouldn't produce a textual llm response when ai_usage is none, so why do we allow tts?"
- **Score:** miss.
- **Source:** Claude Code session 2026-10-01 (Opus 5.5).
- **Applies to:** PR #396 (merged): no reply anywhere under content marked None, and Voice mode explains instead of recording.
- **Rule:** adopted 2026-10-06: AI usage None means no AI. Nothing marked None reaches a model by any route, and no job runs for an account set to None. The user's own data export is the exception.

### 2026-10-01 · Agents open pull requests; Peter merges

- **Kind:** process
- **Situation:** which agents may open pull requests, and who merges? Merging to main deploys to production.
- **Peter:** "Every agent should be able to open PRs" · "Yeah, merges should be done by me"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** Claude Code session 2026-10-01.
- **Applies to:** all pull requests.
- **Rule:** adopted 2026-10-06: reversible work goes ahead without asking and is flagged afterwards; every added heuristic is named; merging to main stays Peter's.

### 2026-10-02 · The Read doesn't look like an extractive feed

- **Kind:** UX
- **Situation:** planning the Paid Beta: the Read's name, and the tweet card under each pick, which showed no avatar or display name.
- **Decision:** recommended a display name, handle and avatar on each card, because "on Twitter that's half of how people judge a tweet".
- **Peter:** "My default is Feed. Or Personal Feed. But ofc this associates with the doomscrolling, or at least the mainstream extractive addictive feeds. Twitter has For You. That's a good direction, but ofc twitter is exactly the doomscrolling and extraction, so they already spoiled the name." · "I'm against avatar. What you name is a true pattern for people scrolling twitter. But it's a pattern optimized for extractive feeds. We wanna break it, we don't want Loore's users to just scroll and skim the recommendations. We want them to be intentional and read through them. Slow. It's usually 1 - 6 of tweets. Not the dozens one needs to scroll through on twitter"
- **Score:** partial. The display name stayed; the avatar did not.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** the Read's name and tweet card.
- **Rule:** adopted 2026-10-06: recommend fewer, better. An empty Read is a good result, an untouched pick is neutral, and Read uses no patterns from extractive feeds.

### 2026-10-02 · The Beta cohort comes with profiles

- **Kind:** product scope
- **Situation:** planning the Paid Beta: when to show the Read to the first testers from outside.
- **Decision:** made it a condition that the Read works for someone with no profile and no intentions.
- **Peter:** "no, this is an assumption you're repeatedly making that I disagree with" · "for Beta we'll be targeting people already aligned with Loore's vision and those already present in the CA" · "for this first public cohort we'll be targeting those that will have a profile and intentions ready from their public tweets" · "later on we can extend this to users with no public data or with just tweets and no CA. But not for Beta"
- **Score:** miss.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** Beta features and evaluations (first Read, onboarding).

### 2026-10-02 · An empty Read is a good result

- **Kind:** testing
- **Situation:** Reads that found nothing worth reading were not counted anywhere.
- **Peter:** "we should at least count them separately. No recommendation is a good recommendation (at least for me, who already has trust built that if there are good tweets, Loore finds them. So if Loore finds nothing, I'm glad I saved my time.)"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-02 (Paid Beta planning).
- **Applies to:** Read tracking.
- **Rule:** adopted 2026-10-06: recommend fewer, better. An empty Read is a good result, an untouched pick is neutral, and Read uses no patterns from extractive feeds.

### 2026-10-02 · The iPhone app goes to alpha testers first

- **Kind:** release/ops
- **Situation:** planning the Paid Beta. The native iPhone app worked on Peter's phone. The App Store needs Apple billing, Sign in with Apple and a review.
- **Decision:** proposed that the Paid Beta open on the web, with the iPhone app in TestFlight for free testers (Peter, the alpha users, the first testers) and the App Store later.
- **Peter:** "I would like to do this ASAP because we are currently in alpha, everyone is free. So that's consistent with the test flight conditions." · "before finalizing the beta, we would already know whether the iPhone app is really such a big improvement that it's worth it to go through the additional steps to put it into App Store" · "Maybe the feedback will show that the app needs much more work and we will postpone it."
- **Score:** hit.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** PR #384.

### 2026-10-02 · Prod gets its own API key

- **Kind:** provider
- **Situation:** Loore's spend monitor counts only prod's costs, but the provider's spend limit counts everything on the account, local and lab experiments included. So the warning could come after the cut-off. Separate keys for prod, or a monitor set below the limit?
- **Peter:** "however, on top of this, yes we should be detecting the specific errors" · on a separate key and workspace for prod: "yes, we need this. Pls walk me through it when it makes sense"
- **Score:** not scored: no prediction or decision by the builder.
- **Source:** voice review 2026-10-02 (Paid Beta planning; Opus 5.5).
- **Applies to:** #360, #369.
- **Rule:** "A user's model is theirs" in `LOORE-ESSENCE.md` (account failures are prevented).

## Accepted by merge

Builder decisions listed in PRs that merged without Peter correcting them, backfilled on 2026-10-08. Each row is a decision scored as a hit. Sources: the sections of the PR body that list the builder's own choices ("Decisions to review", "Decided under Peter's rules", "Heuristics introduced", "Choices to check", "Things I decided that you may want to change", introduced constants). A decision counts as corrected if this log, the PR's comments, its later commits or a later issue show Peter changing it; the corrections found that way are entries above ("The deploy drain: 90 s, not 240 s", "The line under Reflect goes", "A bookmark isn't seen until it's marked read", "Recording keeps the headset's mic", "A cut-off todo merge is saved as the user's list"). Left out: decisions already in this log as entries, Peter's own decisions written into a PR body, implementation details he couldn't have decided differently, known limitations, reviewer findings, and decisions he turned into a follow-up issue. The cutoff, PRs merged since 2026-09-01, is a heuristic: older PRs are not backfilled. Date is the merge date; Model is the PR's Co-Authored-By line. Choices explicitly accepted in a voice review before the merge are counted here too. Rows dated 2026-10-08 and later are added when their PR merges, not backfilled; a PR shipped in a merge train names the train in Result.

| Date | PR | Kind | Decision | Model | Result |
|---|---|---|---|---|---|
| 2026-09-02 | #279 | release/ops | The thread walk queries at most 900 ids per statement (`_WALK_CHUNK`) | Fable 5.1 | accepted by merge |
| 2026-09-02 | #281 | release/ops | Encryption keys are prefetched in windows of about 1,000 nodes (`DEK_PREFETCH_WINDOW`) | Fable 5.1 | accepted by merge |
| 2026-09-04 | #285 | reliability | Profile chunks keep 5 % of the input cap in reserve (`CAP_MARGIN`) | Fable 5.1 | accepted by merge |
| 2026-09-04 | #285 | reliability | The final profile chunk asks for 10,000 units more than remain (`FINAL_CHUNK_OVERASK_UNITS`) | Fable 5.1 | accepted by merge |
| 2026-09-04 | #285 | reliability | Tokens-per-unit priors at the top of the measured ranges, with sanity bounds of 0.25 and 8.0 | Fable 5.1 | accepted by merge |
| 2026-09-04 | #285 | reliability | The profile repair script branches only where chunks plan within 25 % of the target (`CHUNK_BAND`) | Fable 5.1 | accepted by merge |
| 2026-09-12 | #288 | privacy | At most 10 active clipper tokens per user | Fable 5.1 | accepted by merge |
| 2026-09-12 | #288 | release/ops | A clipper token's last use is written at most every 5 min | Fable 5.1 | accepted by merge |
| 2026-09-12 | #288 | UX | The clipper's badge clears after 1.8 s | Fable 5.1 | accepted by merge |
| 2026-09-12 | #291 | data safety | A re-clip replaces a reference's text only when the new capture is longer | Fable 5.1 | accepted by merge |
| 2026-09-16 | #309 | cost | Nightly bookmark pages start at 10 posts and double to 100 while every post is new | Fable 5.1 | accepted by merge |
| 2026-09-16 | #309 | provider | The references digest and poll drafts keep following the chosen model, priced for either provider, instead of being pinned to Anthropic | Fable 5.1 | accepted by merge |
| 2026-09-18 | #305 | privacy | A waitlisted signup's email is bound only after a confirmation click | Fable 5.1 | accepted by merge |
| 2026-09-18 | #305 | privacy | The email confirmation link works only where the account is signed in | Fable 5.1 | accepted by merge |
| 2026-09-18 | #305 | privacy | Email-change links last 24 h (sign-in links stay at 15 min) | Fable 5.1 | accepted by merge |
| 2026-09-18 | #305 | reliability | Every mail the app sends times out after 10 s | Fable 5.1 | accepted by merge |
| 2026-09-18 | #305 | privacy | The audit trail of an email change is a log line without the addresses, not a table | Fable 5.1 | accepted by merge |
| 2026-09-18 | #307 | UX | A pick's relevance % and recommend flag are no longer shown | Fable 5.1 | accepted by merge |
| 2026-09-18 | #307 | cost | A live rerun of a full day costs full price, on the admin's click only | Fable 5.1 | accepted by merge |
| 2026-09-18 | #307 | UX | Old Read replies keep the old list rendering; no backfill | Fable 5.1 | accepted by merge |
| 2026-09-18 | #307 | reliability | Errors while a batch is submitted are retried up to the 800-poll cap (about 27 h) | Fable 5.1 | accepted by merge |
| 2026-09-18 | #318 | user-facing text | The import summary shows a "No text" count with a sentence saying why those posts were skipped | Opus 5 | accepted by merge |
| 2026-09-21 | #324 | release/ops | The public-source check makes at most 300 lookups a night, 0.5 s apart | Fable 5.1 | accepted by merge |
| 2026-09-21 | #324 | release/ops | The public-source check runs at 05:00 UTC, at least 20 h apart | Fable 5.1 | accepted by merge |
| 2026-09-21 | #324 | privacy | A 403 or 404 answer marks a tweet as not public for good (kept after review, per Peter) | Fable 5.1 | accepted by merge |
| 2026-09-23 | #335 | privacy | The Connect X intent has no time limit; it lasts while the account that started it stays signed in | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | privacy | An X callback from a browser session that didn't start the sign-in is refused, at the cost of some legitimate sign-ins | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | privacy | Public pages link the X account only for X sign-ups; no setting | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | user-facing text | Messages for an X account that is already taken, pointing to the support address | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | user-facing text | The login-page line on Sign in with X and Connect X | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | product scope | Disconnect X built in the same PR | Opus 5.5 | accepted by merge |
| 2026-09-23 | #335 | product scope | Releasing an X id from an empty duplicate account left out of the PR | Opus 5.5 | accepted by merge |
| 2026-09-24 | #336 | reliability | The fix changes the shared markdown component (18 call sites), not only the checkbox | Opus 5.5 | accepted by merge |
| 2026-09-24 | #345 | data safety | A capped chunked upload is refused at its start, so no empty entry is left | Opus 5.5 | accepted by merge |
| 2026-09-24 | #345 | UX | A capped Voice recording is saved as an entry with no reply and a toast | Opus 5.5 | accepted by merge |
| 2026-09-24 | #345 | user-facing text | The spend-cap toast's wording, with the reset date taken in UTC | Opus 5.5 | accepted by merge |
| 2026-09-24 | #345 | UX | The spend-cap toast stacks above the limit banner | Opus 5.5 | accepted by merge |
| 2026-09-24 | #345 | cost | No prompt-cache prewarm for a capped user | Opus 5.5 | accepted by merge |
| 2026-09-24 | #353 | UX | The ⊕/⊖ tap targets are 34 px wide, not 40 | Opus 5.5 | accepted by merge |
| 2026-09-24 | #353 | UX | Footer rows grow to 40 px rather than overlap on phones | Opus 5.5 | accepted by merge |
| 2026-09-24 | #354 | cost | The system-prompt hash is recorded on every conversation call, Anthropic included | Opus 5.5 | accepted by merge |
| 2026-09-24 | #354 | cost | A cache baseline from a different model is still sent; the miss reason is only recorded | Opus 5.5 | accepted by merge |
| 2026-09-24 | #358 | data safety | Migration: an archive row counts as made by a pick when fetched within 60 s of its first pick | Opus 5.5 | accepted by merge |
| 2026-09-24 | #358 | testing | A quote's decision time is its placeholder's creation time | Opus 5.5 | accepted by merge |
| 2026-09-24 | #358 | testing | Verdicts given before the change are recorded as given outside any reply | Opus 5.5 | accepted by merge |
| 2026-09-24 | #358 | data safety | Deleting a saved reference also deletes its quote records | Opus 5.5 | accepted by merge |
| 2026-09-24 | #358 | testing | Every open of a pick is logged, reopenings included | Opus 5.5 | accepted by merge |
| 2026-09-25 | #344 | privacy | A profile row marked None keeps its heading with a placeholder, instead of being dropped | Opus 5.5 | accepted by merge |
| 2026-09-25 | #344 | privacy | The unbudgeted full export fixed too, beyond what the issue named | Opus 5.5 | accepted by merge |
| 2026-09-25 | #344 | privacy | The prompt render cache is not cleared at deploy; a cached row marked None can stay up to 24 h | Opus 5.5 | accepted by merge |
| 2026-09-25 | #361 | privacy | An account set to None keeps its existing embeddings; only new embedding stops | Opus 5.5 | accepted by merge |
| 2026-09-25 | #361 | privacy | The Read is checked only when the user asks for one, not gated as a background job | Opus 5.5 | accepted by merge |
| 2026-09-28 | #370 | UX | Share blocks are never spoken, in batch speech too | Opus 5.5 | accepted by merge |
| 2026-09-28 | #370 | UX | Proposal blocks are left out of streamed speech per heading; batch speech keeps its rule | Opus 5.5 | accepted by merge |
| 2026-09-28 | #370 | UX | Blank lines are not extra cut points for speech | Opus 5.5 | accepted by merge |
| 2026-09-28 | #370 | release/ops | Streamed speech runs in a thread inside the reply task, not as a separate task | Opus 5.5 | accepted by merge |
| 2026-09-29 | #365 | privacy | A "Read further" reply and an LLM reply asked for under a Read count as recommendation replies and stay Chat | Opus 5.5 | accepted by merge |
| 2026-09-29 | #365 | privacy | The nearest node that isn't the Read's decides a reply's default AI usage, whoever wrote it | Opus 5.5 | accepted by merge |
| 2026-09-29 | #365 | privacy | The completion task's Chat backstop stays, narrowed to read turns | Opus 5.5 | accepted by merge |
| 2026-09-29 | #365 | privacy | A read reply with no picks can still be raised to Train | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | testing | Voice latency measured on local Docker, not on staging | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | release/ops | Timing data kept in Redis behind an endpoint, not only in logs | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | UX | The early first chunk applies whenever the speech queue runs empty | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | UX | The first speech chunk keeps its 80-character minimum | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | UX | A finishing recording is polled every 0.25 s (was 2 s) | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | UX | Speech is refilled 2.5 s ahead of the playing chunk | Opus 5.5 | accepted by merge |
| 2026-09-29 | #372 | reliability | Shorter first chunks: a provider failure after the first cut ends as a cut-off reply | Opus 5.5 | accepted by merge |
| 2026-09-29 | #376 | reliability | A reply's audio stream gets 3 s of catch-up before it counts as stalled (`TTS_SSE_CATCH_UP_MS`) | Opus 5.5 | accepted by merge |
| 2026-09-29 | #378 | data safety | A new Completed section goes above New Tasks, the order the prompts ask for | Opus 5.5 | accepted by merge |
| 2026-09-29 | #378 | data safety | A todo section emptied of items keeps its heading | Opus 5.5 | accepted by merge |
| 2026-09-30 | #383 | reliability | Text-to-speech audio from a call that ran 290 s or more is treated as cut and not stored | Opus 5.5 | accepted by merge |
| 2026-09-30 | #383 | reliability | A text-to-speech call slower than realtime after 30 s is cancelled | Opus 5.5 | accepted by merge |
| 2026-09-30 | #383 | reliability | A cancelled text-to-speech call is resent up to twice | Opus 5.5 | accepted by merge |
| 2026-09-30 | #383 | reliability | The last attempt keeps the speed check, so it fails sooner instead of waiting up to about 5 min | Opus 5.5 | accepted by merge |
| 2026-10-01 | #337 (via #393) | UX | Reflect stays the main card, with import as a smaller line above it | Opus 5.5 | accepted by merge |
| 2026-10-01 | #337 (via #393) | user-facing text | The import line: "Already have journals, notes, AI chats or tweets?" / "Import them →" | Opus 5.5 | accepted by merge |
| 2026-10-01 | #338 (via #393) | reliability | A recording counts as live for 45 s after its last stamp | Opus 5.5 | accepted by merge |
| 2026-10-01 | #338 (via #393) | data safety | A laptop asleep mid-recording keeps its session for up to about 15 min before another device may recover it | Opus 5.5 | accepted by merge |
| 2026-10-01 | #338 (via #393) | data safety | The smaller defaults: a server-side liveness stamp, an "ended elsewhere" message that keeps the audio, a second tab's typing saved as its own draft | Opus 5.5 | accepted by merge |
| 2026-10-01 | #347 (via #393) | UX | An agentic audio upload gets no file-name title | Opus 5.5 | accepted by merge |
| 2026-10-01 | #347 (via #393) | reliability | The ~3 s deploy window in which an upload's reply can fail is accepted | Opus 5.5 | accepted by merge |
| 2026-10-01 | #347 (via #393) | product scope | Uploads in a Read thread's reply box still get no reply in this PR | Opus 5.5 | accepted by merge |
| 2026-10-01 | #347 (via #393) | UX | A spend cap reached during transcription shows a toast, not the banner | Opus 5.5 | accepted by merge |
| 2026-10-01 | #364 (via #393) | UX | The ⊕/⊖ verdict is off unless a surface turns it on | Opus 5.5 | accepted by merge |
| 2026-10-01 | #364 (via #393) | UX | The "You rated this" line is hidden with the verdict on the user's own nodes | Opus 5.5 | accepted by merge |
| 2026-10-01 | #364 (via #393) | data safety | No server-side check on which node a verdict is given in | Opus 5.5 | accepted by merge |
| 2026-10-01 | #375 (via #393) | reliability | Jobs other than the profile refuse only an empty cut-off output, the todo merge included | Opus 5.5 | corrected → entry A cut-off todo merge is saved as the user's list |
| 2026-10-01 | #375 (via #393) | reliability | A new profile version restarts a stopped recent-context summary | Opus 5.5 | accepted by merge |
| 2026-10-01 | #395 | privacy | Profile versions marked None get no new speech; their speaker icon isn't greyed out yet | Opus 5.5 | accepted by merge |
| 2026-10-02 | #396 | privacy | Link nodes keep the column default None, since no client creates them | Opus 5.5 | accepted by merge |
| 2026-10-02 | #396 | UX | Voice users set to None see the explanation instead of a reply, with no migration of old threads | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | product scope | The iPhone app: SwiftUI, iOS 17 and later, iPhone only | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | UX | The web navigation as a bottom tab bar, with a More tab | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | product scope | Admin pages, public pages, Connect X and bookmarks as web views in the app | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | privacy | Sign-in by pasting the emailed link; the app keeps the cookie's 30-day expiry | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | UX | An audible thinking cue between Stop and the reply, with a setting | Opus 5.5 | accepted by merge |
| 2026-10-05 | #384 | privacy | Memory-only HTTP cache; no analytics, no third-party SDKs, no content in logs | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | privacy | Only Loore's own media loads by itself; every other image waits for a tap | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | UX | An outside image shows a quiet placeholder; a tap loads that one image | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | product scope | No global "always load images" setting | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | privacy | A web content-security policy that allows only Loore's own images | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | privacy | Image markdown in model output is not stripped on the server; the fix is in rendering | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | UX | On the web, a tap opens the image in a new tab rather than in place | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | privacy | Only `/media/...` paths count as Loore's own, with no percent-escapes | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | UX | An outside image inside a link shows as plain text in that link | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | UX | iPhone links outside the allowlist show as plain text | Opus 5.5 | accepted by merge |
| 2026-10-06 | #444 | user-facing text | The placeholder reads "Image from <host>: <alt>" | Opus 5.5 | accepted by merge |
| 2026-10-06 | #446 | privacy | Search snippets are escaped HTML whose only tag is `<mark>`; titles stay plain text | Opus 5.5 | accepted by merge |
| 2026-10-07 | #447 | UX | Moving to another node waits at most 2 s for it | Opus 5.5 | accepted by merge |
| 2026-10-07 | #447 | UX | Prefetched node data is used for at most 10 s | Opus 5.5 | accepted by merge |
| 2026-10-08 | #408 | product scope | LLM Response on an upload in a Read thread still runs without the Text-mode prompt; left to the upload work (#342, PR #347) | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #401 | product scope | An import is recognised by `origin` or by `source_key`, so imports from before the `origin` column don't count as the user's own entries | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #401 | UX | A continued Voice thread keeps "What's on your mind?"; only a fresh Voice session asks the welcome question | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #401 | UX | The client marks the first entry itself after a save, without refetching; an entry written elsewhere changes the question at the next page load | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #401 | product scope | Only polls wait for the first entry; changelog and notifications don't | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #401 | UX | Only an explicit `has_own_entries: false` marks a newcomer; a user object without the flag gets "What's on your mind?" | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #405 | testing | A Read counts as opened from a page load or from a poll sent by a visible tab, so the web page sends a visibility flag, a client change beyond the server-only plan | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #405 | testing | A finished Read that reached a hidden tab gets one more poll when the tab is shown, so it counts as opened | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #409 | reliability | A stop made only of failures Loore wasn't billed for lifts after 24 h (`UNBILLED_STOP_EXPIRY`); two billed failures stop recent context until a new summary or profile version | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #409 | provider | OpenAI recent-context batches go through chat/completions like the other batch jobs, on the same model | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #409 | reliability | A failed batch submit is not a strike; the next check, 10 minutes later, tries again | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #409 | reliability | The recent-context batch lock expires after 30 min if its holder dies (`RC_BATCH_LOCK_TTL`) | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #406 | user-facing text | The account-failure message, without the provider's name: "AI replies are temporarily unavailable. This is a problem on Loore's side, not yours, and it has been reported." | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #406 | user-facing text | An unknown model gets "This model isn't available any more. Choose another model." | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #406 | cost | With the OpenAI batch key revoked, profile users wait for the fix instead of moving to the full-price path on the chat key | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #404 | product scope | GPT-6.1 Sol and Sonnet 5.5 are not featured, and the Read default stays GPT-6 Luna | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #404 | provider | Admin polls refuse read-only and deprecated models | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #404 | product scope | A Read makes no todo proposal, even under an agentic read prompt | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #404 | user-facing text | A chat reply on a read-only model is refused with a message naming the model, e.g. "GPT-6.1 Sol is only for Read. Choose another model for replies." | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #403 | privacy | The iPhone app's privacy manifest leaves out the collected-data list until the App Store release, because an empty list would say the app collects nothing | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #417 | data safety | A blank list counts as empty, and a list item with text counts as a task with or without a checkbox, so the merge ticks an existing plain item instead of adding a duplicate | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #417 | product scope | No model-free path for an empty list: the model still writes it, since parsing proposals by hand would be brittle | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #431 | privacy | A past merge made with a custom prompt is run on the file prompt in `--current-prompt` mode; the custom prompt is not read or decrypted | Sonnet 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #431 | testing | `--current-prompt` selects the same merges as a normal run, so the results stay comparable | Sonnet 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #433 | reliability | A cut-off todo merge gets no fallback model and no automatic retry; the user asks again | Sonnet 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #433 | cost | Every cut-off merge result marks its cost row as refused, not only an empty one | Sonnet 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #452 | product scope | Haiku 5.5 is read-only, not featured and not the Read default | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #452 | provider | No fallbacks and no move to another model when Haiku 5.5 refuses a Read | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #452 | cost | A Haiku 5.5 Read runs through the Batch API like other Reads | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #452 | cost | A Haiku 5.5 Read sends no effort or thinking setting, so it runs at Haiku's default | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #452 | cost | Sonnet 5.5's recorded cache-hit price corrected to 0.05× in the same PR | Opus 5.5 | accepted by merge (PR #451, 2026-10-08) |
| 2026-10-08 | #424 | reliability | iPhone recording: when AVFAudio refuses a tap or a start mid-recording, the exception is caught, the restart counts as failed and is retried, then the turn holds with the "microphone stopped" alert and waits for Resume; the log keeps the exception's reason | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #424 | UX | After a crash or kill mid-recording, the relaunch releases the dead session, so Voice offers Continue or Discard at once instead of after the server's 45 s window | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #424 | UX | Resume while the headphones are still off continues on the phone's mic; no automatic resume when the headphones come back | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #424 | product scope | Voice processing (echo cancellation) is left out until the recording log shows that the call mode alone is not enough, since it changes the recorded sound | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #424 | product scope | Text mode still puts an abandoned recording's transcript into the box without asking; asking first stays a follow-up | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-08 | #424 | reliability | Introduced values: restarts retried after 0.5, 1 and 2 s; a 2 s stall timeout and 2 stall restarts before reporting; 20 recording logs kept; a release request waits at most 5 s; a relaunch releases a session only within 40 s of its last upload (the server's 45 s window less those 5 s) and only when nothing is left to upload | Opus 5.5 | accepted by merge (PR #460, 2026-10-08) |
| 2026-10-12 | #503 | UX | iPhone proposal card: a tap on a row selects it and shows its "+", the web's hover mapped to a tap; a second tap on the row, a tap on another row, its circle or the "+", or a change of the content clears it | Opus 5.5 | accepted by merge (PR #503, 2026-10-12) |
| 2026-10-12 | #503 | UX | The "+" shows only on rows the owner can edit and never after an apply has started, as on the web | Opus 5.5 | accepted by merge (PR #503, 2026-10-12) |
| 2026-10-12 | #503 | UX | VoiceOver: the hidden "+" is not exposed; each editable row's text has an "Add an item below" action instead, so the feature stays reachable | Opus 5.5 | accepted by merge (PR #503, 2026-10-12) |
| 2026-10-12 | #503 | UX | Introduced values: the roomy sizes taken from the web's CSS (rem × 16) and a 620 pt Voice slot; where the web has no counterpart, the builder's own, flagged in the PR (line spacing from a simulator measurement, a 28 pt slot for the "+", the spacing above Apply and the sections, the 28 × 24 hit area kept) | Opus 5.5 | accepted by merge (PR #503, 2026-10-12) |
| 2026-10-13 | #504 | reliability | iPhone: after any voice error sound, the existing upload and transcription sounds included, the audio session stays active for 0.7 s, the sound's length, before it is deactivated | Opus 5.5 | accepted by merge (PR #504, 2026-10-13) |
| 2026-10-13 | #504 | UX | iPhone: a reply that fails while part of its audio is playing lets that audio play to the end, then plays the error sound, instead of returning to the record screen at once | Opus 5.5 | accepted by merge (PR #504, 2026-10-13) |
| 2026-10-13 | #504 | product scope | Web: the TTS stream's `error` event stays unhandled, so the sound for a failed TTS comes with the next status check, up to 7 s later; handling it is a follow-up | Opus 5.5 | accepted by merge (PR #504, 2026-10-13) |
| 2026-10-15 | #474 | product scope | The welcome page's "Reflect" button (#306) is unchanged: it leads to the home page, where the Reflect card is | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | privacy | Failure details of a reply, a recording or a task started by a user reach their owner only; an admin who is not the owner gets what anyone else gets | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | UX | Why a Read was cancelled: a key only the owner gets on the node (`llm_task_error`), shown as a small muted line under the cancelled Read whenever it is present, on the web and the iPhone | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | reliability | Non-owners keep the `error` and `warnings` keys, as null and an empty list, so that no client breaks on a missing key | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | privacy | A recording's transcription status takes the recording's author as its owner, as its warnings and stream already did | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | privacy | A task's owner is kept in the broker's Redis from the task's start; when Redis can't be read, a task id without a record reads as unknown, so the route fails closed | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | user-facing text | A failed task's text is returned only for errors written for the user; every other failure gets a fixed line ("Import failed", "The profile update failed.") | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #501 | reliability | Introduced value: the task-owner record expires after 24 h, as Celery's results do | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #510 | UX | Home cards for keyboards and screen readers: each card is one button named for what it starts ("Reflect by voice", "Glean in text"), with its line as the description; the switch is a radio group of two with one tab stop and arrow keys; focus goes to the card, then its switch, with visible focus rings | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #510 | UX | Share for a user who gleans: main's card unchanged, one card wide and centred, its content left-aligned while Reflect and Glean are centred | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #510 | UX | The Reflect and Glean cards glow and lift with main's exact values, in light mode too, shared with main's cards | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #510 | UX | Introduced values: cards 280 px wide with a 20 px gap and 28 px above the Share row; card padding 2.2, 1.6 and 1.9 rem; one column at 620 px and narrower; switch halves 34 px tall (42 px with the track) | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #512 | UX | iPhone home cards: a finger on the unchosen half of the switch turns its text primary, as the web's hover; the card has the press effect and no glow | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-15 | #512 | UX | Introduced values: switch segments 36 pt, so the switch is 44 pt tall (Apple's minimum tap target; the web's is 42 px); 4 pt from the switch's edge to the chosen half; a 0.2 s slide and 0.15 s for the halves' text colour; card padding 35.2, 25.6 and 30.4 pt from the mockup; the icons stay 13 pt | Opus 5.5 | accepted by merge (PR #502, 2026-10-15) |
| 2026-10-16 | #517 | privacy | The profile chapter route uses exactly the profile audio route's check: the owner only, 403 for everyone else, admins included, since chapter titles are profile content | Sonnet 5.5 | accepted by merge (PR #517, 2026-10-16) |
| 2026-10-16 | #521 | privacy | Word imports take the Markdown import's path to storage, so private imports are encrypted at rest; the conversion runs in the request and logs nothing | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | data safety | Re-importing a deleted Word document with "restore" imports it again in full (the deleted chain gives up its duplicate key); Markdown keeps restoring in place | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | data safety | A Word document's duplicate key is Markdown's hash of file name and converted text, kept on the chain's last node, so importing it again skips the whole document | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | Chapter nodes are dated the document's date plus 1 s per chapter, so the thread keeps the chapter order | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | The file name becomes a top heading on the first node unless the document starts with one, as in Markdown import | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | Word "Title" paragraphs don't become headings, so a title doesn't count as a chapter; only Word's heading styles do | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | A Word table without a header row gets its first row as the Markdown header row | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | Links inside the document (bookmarks, footnote back-references) are dropped; the footnote number stays as text | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | UX | Word's `~$` lock files in a zip are ignored; a macro-enabled `.docm` is named in the dialog instead of being skipped silently | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | product scope | Left out of the first version and told to Peter before the build: images (an "[image: alt text]" note, image bytes never read), comments, old .doc, .odt and .pdf; tracked changes come in as accepted | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | product scope | The iPhone app's file picker doesn't take .docx yet (offered as about 10 more lines) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | At most 5 MB of the XML the converter parses, counted together over every .docx in one upload, roughly a 300-page document (`MAX_PARSED_XML_BYTES`) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | At most 200 MB for all parts of a document once unpacked, images included, the same as the upload cap (`MAX_TOTAL_UNCOMPRESSED_BYTES`) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | A document whose unpacked size is more than 200 times its packed size is rejected, checked only above 5 MB so small files are never rejected for it (`MAX_COMPRESSION_RATIO`, `MIN_BYTES_FOR_RATIO_CHECK`) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | At most 5,000 entries in a .docx (`MAX_ENTRIES`) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | A .docx taken from a zip stays in memory up to 8 MB, then moves to a temporary file (`SPOOL_MAX_MEMORY_BYTES`) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #521 | release/ops | A DOCTYPE in any part the converter reads rejects the document (Word never writes one) | Sonnet 5.5 | accepted by merge (PR #521, 2026-10-16) |
| 2026-10-16 | #522 | UX | A heading level counts as chapters only if it appears at least twice, so a lone title or a single `###` doesn't split the text (`MIN_CHAPTER_HEADINGS` = 2) | Sonnet 5.5 | accepted by merge (PR #522, 2026-10-16) |
| 2026-10-16 | #522 | UX | Voice replies spoken while they are written keep their chapters at `#`/`##` only, because the reply is cut into chunks before its later headings exist; only a failed stream whose audio is made again could differ | Sonnet 5.5 | accepted by merge (PR #522, 2026-10-16) |
| 2026-10-16 | #522 | UX | Headings inside fenced code are not treated apart: a `###` line in code counts, as `#` lines already did | Sonnet 5.5 | accepted by merge (PR #522, 2026-10-16) |
| 2026-10-16 | #523 | product scope | The raw window holds about 10k tokens of entries; earlier sessions' prompts and profiles appear as short reference lines and no longer count against the budget | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #523 | reliability | The one-pass placeholder fill covers every placeholder the reply's generation fills (`{user_export}`, `{ca_tweets}`, the personal and the guidance placeholders), not only the system prompt's | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #523 | cost | The cache pre-warm and the reply share the fill and the guidance values, so both send the same bytes | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #523 | data safety | Values are inserted literally, as `str.replace` did, so a backslash sequence in the user's text means nothing | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #523 | reliability | Recent context's rebuilds with a budget also stop counting prompt texts they never show, so they fit more entries | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #523 | product scope | Exports that show the prompt in full keep it, with their budget unchanged: `{user_export}`, profile generation, intentions detection, poll drafts and the data download | Opus 5.5 | accepted by merge (PR #523, 2026-10-16) |
| 2026-10-16 | #528 | reliability | A single Word document is rebuilt in the browser without its pictures before upload, since the server never reads image bytes; if the browser can't read it, the original is uploaded and the server's specific error shows | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | reliability | A document date that can't be read falls back to the upload date, and named zip errors become "the file is damaged or uses an unsupported format" instead of a 500 | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | privacy | An unexpected failure answers with a readable JSON error and logs the exception type only, with no file name or text, so it still reaches Sentry | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | UX | In a zip, a document that fails is named in the errors and the others import | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | UX | The Word upload gets its own 5-minute timeout and an "Uploading… 42 %" line (`ANALYZE_UPLOAD_TIMEOUT_MS`); the shared 60 s default is unchanged | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | user-facing text | Each kind of failure (timeout, no response, too large, server errors) gets its own message, and the server's own error text wins when there is one | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #528 | UX | The file input is reset, so the same file can be picked again after an error | Sonnet 5.5 | accepted by merge (PR #528, 2026-10-16) |
| 2026-10-16 | #529 | UX | "Whose writing is this?" has no default answer; Confirm stays disabled until the user picks one | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | privacy | A PDF of someone else's writing becomes a Reference, never entries, so it never feeds the profile and stays under the Reference licence rules | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | privacy | An uploaded document's Reference is stored as not a public source, and its title and author are kept inside the encrypted text, not in plain columns | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | privacy | An uploaded PDF's duplicate key is a hash keyed with the app's secret and the user, not a plain hash of the text | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | data safety | Saving the same PDF again changes nothing, so a Reference the user edited is never replaced; a copy hidden by a waiting "Delete all my writing" becomes the user's again | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | product scope | Saving a document as a Reference doesn't depend on the Account's "External references" switch, which only decides whether the AI searches References | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | A document's author is shown without "@"; as a side effect, the model's search previews also drop the "@" before web-clip bylines | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | privacy | PDF text is extracted in a child process with no app environment and with resource limits; only exception types and exit codes are logged, and the temporary file is deleted, also after a timeout | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | data safety | Re-importing a deleted PDF with "restore" imports it again in full, as for Word | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | PDF chapters get `##` headings, so the file name stays the thread's top heading | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | user-facing text | No changelog entry for PDF import, as for #521 and #528 | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | product scope | The iPhone app is left for a small follow-up: it shows the new source by its raw name and may put "@" before its byline | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | release/ops | Extraction limits: 20 s CPU, 30 s wall clock, 512 MB, 1,000 pages, 2,000,000 characters, 10 MB read from the child (`PDF_*`) | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | A running header or footer is a line among a page's first or last 2 that repeats on at least half the pages and at least 3; a lone number at a page edge goes only when it follows the page sequence | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | Chapters come from the PDF's outline when it has at least 2 entries on 2 pages (at most 5,000 entries and 200 chapters); a chapter starts at the line that spells its title, also after a section number, else at the top of its page; a chapter with no text shares the next one's heading | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | A line at least 75 % of the median line length and 40 characters long continues its paragraph; a hyphen at a line end is dropped before a lower-case letter | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | A PDF with fewer than 25 non-space characters per page on average counts as scanned and gets the "scanned" message | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | UX | Editor placeholder titles ("Microsoft Word - …", "untitled", a title ending in a file extension) give way to the file name; dates before 1900 or in the future are ignored | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-16 | #529 | process | A last small commit (files skipped for the same reason listed once) was pushed to #529 by the coordinator without a separate review | Opus 5.5 | accepted by merge (PR #529, 2026-10-16) |
| 2026-10-17 | #530 | product scope | The Twitter, Claude and ChatGPT importers keep their uploads: their archives can be hundreds of MB, and the chat ones already send a copy built in memory | Opus 5.5 | accepted by merge (PR #530, 2026-10-17) |
| 2026-10-17 | #530 | user-facing text | A file the browser can't read gets "Loore couldn't read this file from your phone. If it's in Google Drive or another cloud app, open it there, download it, and pick it from Downloads." and no request is sent | Opus 5.5 | accepted by merge (PR #530, 2026-10-17) |
| 2026-10-17 | #530 | reliability | A file above 50 MB is uploaded as picked, not copied, since a copy needs about twice its size in memory (`IN_MEMORY_COPY_MAX_BYTES`) | Sonnet 5.5 | accepted by merge (PR #530, 2026-10-17) |
| 2026-10-20 | #531 | privacy | Import logs carry the exception type only, and the zip entry's name is dropped from the "not valid UTF-8" warning | Sonnet 5.5 | accepted by merge (PR #531, 2026-10-20) |
| 2026-10-20 | #531 | privacy | Sentry as in #528: the type-only error line is the event, with no stack trace | Sonnet 5.5 | accepted by merge (PR #531, 2026-10-20) |
| 2026-10-20 | #531 | user-facing text | A file that isn't valid UTF-8 or JSON gets a message saying so instead of the exception's text; messages written for the user (Word and Twitter archive errors) still pass through | Sonnet 5.5 | accepted by merge (PR #531, 2026-10-20) |
| 2026-10-20 | #532 | reliability | The export's files are sent as separate parts and joined on the server, so the client never rewrites the JSON and older app builds that send one file still work | Opus 5.5 | accepted by merge (PR #532, 2026-10-20) |
| 2026-10-20 | #532 | product scope | ChatGPT voice-mode turns are imported, where the importer used to drop them | Opus 5.5 | accepted by merge (PR #532, 2026-10-20) |
| 2026-10-20 | #532 | privacy | The Sentry warning for unreadable items holds counts, a fixed label for the file, the top-level type and key names from an allowlist, never values; group chats are not sent | Sonnet 5.5 | accepted by merge (PR #532, 2026-10-20) |
| 2026-10-20 | #532 | reliability | A malformed conversation counts as unreadable and the rest still import, instead of a 500 | Sonnet 5.5 | accepted by merge (PR #532, 2026-10-20) |
| 2026-10-20 | #532 | user-facing text | The notices "{n} item(s) in your export are in a format Loore can't read yet, so they won't be imported." and "Group chats aren't imported yet ({n} in your export)." (offered with two alternatives each, merged as drafted) | Sonnet 5.5 | accepted by merge (PR #532, 2026-10-20) |
| 2026-10-20 | #542 | release/ops | The background import's lock and state are files beside its stash, not a new table, so no migration | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | privacy | The stash between analyze and confirm holds the conversations encrypted, with only counts in its header | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | privacy | One encryption data key per committed chunk of 500 messages, not one per job, which bounds how many entries share a key | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | data safety | Commits fall on conversation boundaries, so a resumed job restarts at a whole conversation | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | UX | One running chat import per user: confirming the same import again follows the running job; a different export is refused with "Another import is still running. Wait until it finishes, then try again." | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | product scope | No path for old clients: a confirm without a token gets "This import needs the latest version of Loore…" | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | data safety | A failed job keeps its stash for 24 h, so pressing Confirm again continues where it stopped | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | UX | Errors show inside the confirm dialog for all four importers, and a second press of Confirm is ignored | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | release/ops | An hourly job removes expired chat and Twitter stashes | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | user-facing text | No changelog entry: a fix, not an announcement | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | release/ops | 500 messages per commit; a stash expires after 24 h; a lock untouched for 30 min no longer counts; at most 5 resumes after the 55-minute time limit (`CONVERSATION_BATCH_SIZE`, `STASH_TTL_SECONDS`, `LOCK_STALE_SECONDS`, `MAX_TIME_LIMIT_RESUMES`) | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-20 | #542 | UX | The export's upload gets a 10-minute timeout with progress; the dialog polls every 1.5 s and gives up after 5 failed polls in a row; the iPhone's 10-minute stall limit covers chat imports too | Opus 5.5 | accepted by merge (PR #542, 2026-10-20) |
| 2026-10-21 | #551 | product scope | Profile builds, intentions and poll drafts also lose the reference lines to prompts, profile versions and todo lists, through a new flag (`omit_artifacts`) that only these jobs use; `collapse_artifacts` keeps its meaning for recent context and the raw window | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-10-21 | #551 | product scope | A system prompt the user edited for one thread is left out too: it is still a system prompt, not writing about themselves | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-10-21 | #551 | product scope | A thread that is only a system prompt is left out, and a window of nothing but system prompts returns no data, so the build stops there as it does for an empty window | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-10-21 | #551 | data safety | In these exports the budget resolver charges each node its stored units, as the selection does, so a window's newest entries are no longer dropped from the text while its cursor moves past them | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-10-21 | #551 | product scope | The intentions backfill script gets the same input; poll drafts that read the profile, recent summary and intentions (`derived`) are unchanged | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-10-21 | #551 | data safety | A `{quote:N}` the user wrote that points at a system node is kept as it renders today, so the user's writing stays whole | Opus 5.5 | accepted by merge (PR #551, 2026-10-21) |
| 2026-11-04 | #597 | reliability | A content-policy block stops the job for that user, and nothing automatic lifts it: no expiry, no saved version or profile edit, no later call of the job that goes through | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | reliability | An import does not lift a profile block, unlike the refusal stop (#368), because the blocked writing would go out again with the new | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | UX | The admin's confirmed Build profile is the one action that resends a blocked profile request; its dialog says that the same writing is likely to be blocked again | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | reliability | Recent context and the digest get no such button: their stop lifts only from a flask shell, and the user keeps the previous summary and digest meanwhile | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | reliability | A blocked profile step is not a batch attempt, so the user is never handed to the synchronous path, which would send it again | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | provider | No other provider is tried after a block | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | privacy | The safety identifier is a keyed hash of the Loore user id with a purpose tag, never a username, an email or the raw id; rotating the secret gives everyone a new id | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | privacy | A call with no user sends `loore-system`; a batch request without a user is logged as a warning | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | privacy | Logs and Sentry carry a failed item's code, type and status only, never the provider's message or the request | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | provider | Anthropic requests are unchanged: Anthropic's own per-user field was not asked for | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-04 | #597 | reliability | Introduced values: 32 hex characters of the hash (38 characters with the `loore-` prefix, under OpenAI's 64); three error codes count as a policy block (`bio_policy`, `invalid_prompt`, `image_content_policy_violation`) | Opus 5.5 | accepted by merge (PR #597, 2026-11-04) |
| 2026-11-06 | #589 | product scope | The independent-version path applies where today's plan on the preferred model has two or more chunks; one-chunk builds and one-chunk chained updates run as before | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | The events paragraph is inserted in code in the window prompts only; removing it gives the generation prompt back byte for byte | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | provider | Version and merge models are chosen per pass; a provider-pair setting of another provider refuses to boot, and every request is checked before it is queued | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | Windows and groups are hidden from every reader of the profile, the history and the version numbers; the current profile stays until the final is saved | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | Every window output must carry the three map headings and exactly one events section; a refusal written as text counts as refused | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | Window failures have their own bound: a refused, cut-off or invalid output is retried once, then the window is skipped and Sentry alerted; a provider failure is retried up to three submissions, then the window waits 24 h | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | Window-set users are pinned to Batch and never take the full-price synchronous fallback | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | All windows of a user go out in one submission, split only above 100 MB | Opus 5.5 | corrected → entry 2026-11-09 · Profile batches of up to 100 MB and 40 minutes of rendering in one task |
| 2026-11-06 | #589 | reliability | A window is rendered again smaller while it is over the version model's cap; it is never cut and never sent over it; one entry larger than the cap is skipped with a Sentry alert | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | A last group of one window is not merged; the window enters the final as it is | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | data safety | The user's version is merged inside the final at its date; a version saved while the final is in the batch discards that final (cost row kept) and the next run merges again | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | An import older than a set's tip rebuilds the set from scratch; a newer one is read as new windows | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | The 80k gate counts creation time for every user, because an import's nodes carry the import time as their update time | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | The hourly seeder clears a pending flag that no pending job and no live task carries | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | Expired or cancelled OpenAI batches have their finished items collected; a profile job is stale after 25 h | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | The per-user spend cap is checked before every submission; a user over the limit is held and the hourly seeder resumes the set when the month turns or the limit is raised | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | The tokens-per-unit ratio is read once per advance task, so one build's windows share one ratio | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | OpenAI merges are Batch requests on the Responses endpoint with a reasoning effort (default high); windows stay on chat completions | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | release/ops | The kill switch `PROFILE_INDEPENDENT_VERSIONS` defaults on; off, a user whose profile is a set gets chained updates on its final | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | user-facing text | Progress text for the new steps: "Generating profile: reading all N chunks" and "Integrating profile versions" | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | Version numbers in an export's reference lines and a reply's artifact panel leave set rows out | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | A range whose units are counted but which renders nothing counts as covered, with a log line and no alert, so the set can finish | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | A chained version is saved as a hidden row of the set; each regular update keeps its own place in later merges | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | user-facing text | In a merge a chained version is labelled as covering all the writing from its start to its end, so the merge reads it as a profile of everything | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | reliability | A chained version must carry the three maps; a failed one follows the window rules, not the chained path's user-level refusal backoff | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | Merges after a regular update run on the preferred model without a reasoning-effort parameter, as live replies do | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | One chained window per pass; a remainder is chained on the new version in the next pass | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | Introduced constants for batch size and rendering: 100 MB per batch, 2,400 s of rendering time, 8 fit rounds at a safety factor of 0.97, 1.5 as the over-cap estimate factor | Opus 5.5 | corrected → entry 2026-11-09 · Profile batches of up to 100 MB and 40 minutes of rendering in one task |
| 2026-11-06 | #589 | reliability | Introduced constants for failures: 2 content attempts, 3 provider attempts, an attempt history of 7 days | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | cost | Introduced estimate constants: expected output Haiku 11k, Luna 2.5k, Opus 5.5 7k (a chained update), else 6k tokens; 4.7k merge tokens per version for Haiku and others, 2.0k for Luna; prompts 3k, 8k and 4k; 4k merge output | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | product scope | Introduced merge settings: a merge group size of 30 and the flat structure by default | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | data safety | Set ids are 12 hex characters, unique per user and short enough for the batch custom id | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | UX | #599 asks once per visit after a close without an answer (a new tab asks again), counts "at least one entry" as a non-deleted user node that is not a session's prompt node, and treats a recorder in the recording or paused state as a recording in progress | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | UX | #599's close of the dialog by the mark, Escape, the backdrop or leaving the page records nothing; the Account trigger fires only on the user's own pick | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | privacy | #599's consent is read from the database at each check and before anything of a pass goes to the other provider; changing it is a strict true or false (anything else is a 400), and no admin route sets it | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #589 | UX | #599 reuses 30 days for "at least a month old" (`REASK_AFTER_NO`); existing users are asked by the same rules at their next visit, with no email and no backfill | Opus 5.5 | accepted by merge (PR #589, 2026-11-06) |
| 2026-11-06 | #596 | provider | #596 names no model pair of its own: `pass_models` chooses per pass from #589's rules; the per-provider switches only decide whether the window path is taken | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | product scope | A from-scratch build that fits one window on the preferred model, over private writing, is read and integrated by the preferred model; public-only writing and consent take Luna and Opus at any size | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | privacy | The models are chosen again when the final goes out, so a pre-fill whose owner signed in after Luna read the window is integrated by the preferred model, never by the other provider | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | product scope | Windows are sized on the preferred model first (the 90k-unit planner target); two or more chunks use the provider's pair | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | product scope | A one-chunk build's final has its own prompt, and a final carrying an events section is refused like any non-profile output; the many-version prompt stays byte-identical | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | data safety | A build whose only window was given up sends no final; the previous profile stays and the admin column says why | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | product scope | A small profile built this way is rebuilt on the early schedule; updates past the ladder are #589's regular updates | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | reliability | Profile batches are polled by listing (page sizes 1000 and 100, at most 50 pages, stop one hour before the oldest pending job); a job the listing misses is polled on its own | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | reliability | A full provider queue waits and is never a failed attempt, only while another profile batch of ours is pending in the same queue; otherwise it counts as a failed attempt | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | reliability | Waiting batch work is resent by the hourly seeder also for accounts not yet activated, through `User.profile_work_held`; deactivated accounts stay paused | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | product scope | A first profile takes two Batch turnarounds, and the previous profile stays in use meanwhile | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | provider | Policy blocks: a blocked window is skipped and its range remembered in its own table for good; a blocked group or final stops the account until the admin's confirmed Build profile; nothing is resent | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | privacy | Policy blocks: a range runs from just before the blocked window's earliest entry; an account whose AI usage does not allow AI gets no skip path, but its range is recorded with dates only; one $0 record and one Sentry event with tags only per blocked item | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | release/ops | Where #596 and #589 conflict, #589's model rules and provider checks win; elsewhere each PR's decided behaviour stays (the blocked-window skip over #589's account stop) | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #596 | reliability | Introduced numbers: list page sizes 1000 and 100, 50 pages, a one-hour listing slack; the 14-day backfill window of the policy-block script | Opus 5.5 | accepted by merge (PR #596, 2026-11-06) |
| 2026-11-06 | #605 | data safety | Deleting an artifact is a soft delete of every version at once, removed for good by the daily cleanup after the 30-day grace period, with no restore UI and no new task or schedule | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | product scope | Only custom artifacts can be deleted: the built-in kinds and the saved-references digest are refused with a 403, and only the owner can delete; there is no admin path | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | UX | After a delete the same name starts at v1, and a link to a deleted artifact says it was deleted (`deleted_kinds`, a 404 with `deleted: true`) | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | data safety | The permanent delete removes the sessions' pins on the purged versions first, then the rows with their content | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | privacy | The delete, the cache stamp and the purge read only ids and timestamps; a deleted version is never decrypted again, and a read the AI made before the delete is not delivered after it | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | user-facing text | The delete dialog does not mention the 30 days, as for nodes | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | reliability | The purge deletes in chunks of 500 ids (`PURGE_CHUNK`, introduced) | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | reliability | The render-cache key carries the user's last delete, only once the user has deleted an artifact, so the deploy invalidates nothing for others | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | UX | The ⋮ is hidden while the edit form is open, so a delete never drops a draft; after a delete the URL is replaced, not pushed | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | privacy | No name is kept after the purge, so a link to it opens an empty artifact like any unused name; the purge also deletes the kind's view pings when no live version is left | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #605 | reliability | A repeated DELETE answers 404 with `deleted: true`, so a second device can treat it as done; the page's view ping is not sent for a deleted kind | Opus 5.5 | accepted by merge (PR #605, 2026-11-06) |
| 2026-11-06 | #586 | product scope | The profile update and integration prompts share one cut: an exact match on the first `## OUTPUT` or `## INPUT` heading line | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | product scope | The integration prompt gets its own `## OUTPUT` line, worded like the update template's | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | data safety | A user's own generation prompt without those headings is embedded whole; a user's own integration prompt without a `## OUTPUT` line gets the default output line appended, with their text unchanged | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | privacy | The first window's start is a query of timestamps (the user's earliest AI-readable, not deleted writing up to the first version's cutoff), not a new column: nothing is decrypted, and writing set to None does not move it | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | data safety | The merge step's label says that it merges a version the user wrote, and names the day they wrote it | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | product scope | The `cumulative=True` path stays: in the merge call the two versions get the coverage line only, and its month count runs from the first writing to the newer cutoff | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | data safety | "Newest" means the most recent writing that states a fact: a version the user wrote states the facts as of the day they wrote it, and a generated profile overrides it only where later writing shows that the fact changed | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | data safety | The edit date is the version's `created_at`, with no new column; a version re-edited in place before #414 shows the day it was first written | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-06 | #586 | product scope | Introduced definition: the first window starts at the user's earliest AI-readable writing; when none is found, the labels say "the start" and the month count falls back to the oldest cutoff, as before | Opus 5.5 | accepted by merge (PR #586, 2026-11-06) |
| 2026-11-11 | #622 | UX | Guards on Try again: Same as craft mode's LLM Response: hidden while an upload's transcription is unfinished or failed, while a reply is pending or done, on AI usage None, and before the first picks of a Glean thread; disabled while a request is in flight | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #622 | UX | Craft mode's LLM Response on an upload whose transcription failed: No longer offered (review fix), so neither button sends a failed upload's placeholder to the model | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #569 | data safety | Saves with no model step between them: One round: the later save is the user's own revision of the earlier text; editing the version a merge saved replaces that merge's round, whose changes still count as newer changes for older rounds | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #569 | data safety | A revert past the newest correction: Keeps the earlier correction: a rebuild still merges the one the reverted-to version was built on | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #569 | privacy | A version that is missing, another user's or not AI-readable, when comparing rounds: Counts as empty text; only the older round's own lines are ever sent | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #569 | data safety | Rebuilds made before this change: If the user edited after one, a later rebuild merges that merged version and the new edit; if not, it walks the merged version's lineage and merges the older corrections one by one | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #623 | privacy | An import page that does not know the account's AI usage setting: The dialog starts at None | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #623 | privacy | The background import job's own fallback when it gets no AI usage: Stays None: the confirm step always passes the resolved value, and a job has no signed-in user to read a setting from | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #626 | UX | Separators under deleted and inaccessible placeholders: Also written, so the format is the same everywhere (the old code left them out only because of its recursive helpers) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #626 | reliability | Siblings that share a timestamp: Ordered by id, so two renders of the same thread give the same labels and a byte-identical prompt prefix | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #627 | product scope | Where the carry is stored: In its own field; `current_month_spending_usd` stays the real spend, and the admin's sort and zero filters on This Month are unchanged | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #629 | privacy | Cache control on the export download: `no-store`, since it is private writing | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #629 | privacy | Data keys of replies the user cannot see during the export: No longer unwrapped (their text was never read, but their keys were unwrapped with the rest) | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #629 | reliability | The legacy export builder's deleted-thread check: Batched too: same output, faster for the unbudgeted AI exports | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #630 | privacy | When each background job's read time is taken: Before the read (batch items carry a read time, a Glean uses the time it was asked for); a job with no read time counts as read before the request, and the request time is taken again after the hide commits | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #630 | privacy | A restore and builds in flight: A restore is a second cut-off: profile steps, recent context, intentions and the digest that read during a deletion since restored are not saved, so a fresh-start build cannot replace the restored profile | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #630 | privacy | Holds during an account deletion: The account-wide hold stays for an account deletion and a purge of everything; it replaces the content hold in job gates, profile eligibility, the embedding sweep and Glean | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-11 | #630 | data safety | What the day-30 purge of a content deletion does to new work: Leaves it alone: no reset of the profile pipeline flags, no revoking of the profile task, and it strips from the batch tables only items that read before the request; an account deletion still does all of it | Opus 5.5 | accepted by merge (PR #635, 2026-11-11) |
| 2026-11-12 | #650 | cost | Near the limit, an uncertain estimate is counted exactly with the provider's free token count before a reply is refused or the archive is cut (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | product scope | Tool rounds inside one reply are not measured against the limit: a reply that starts under it finishes (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | user-facing text | The "one entry is too large" wording is used when one entry, or text no entry holds, is more than half of the estimate (`SIZE_SHARE` = 0.5, introduced) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #650 | UX | On the web the spoken refusal starts 0.7 s after the error sound (`SENTENCE_AFTER_SOUND_MS`, introduced) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | UX | Two cached announcement clips, one for a single change and one for several, the plural without a number | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | UX | Whether the clip is due is asked when the reply plays, from that reply's own waiting calls, not the whole thread's | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | UX | The approval dialog on the Voice screen opens after the queue has played to its end, after the clip; a reply paused partway does not open it | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | UX | "Open the thread" replaces "Later" as the only way out of the dialog on the Voice screen; it decides nothing | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | product scope | Glean stays available while a change waits, since a glean is not a Voice turn (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | data safety | A recording that ends while a change waits is kept as an entry without a reply (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | UX | A refused lock-screen Record press posts a notification; a 409 opens the dialog, not an error | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | product scope | Only Voice replies get the announcement clip; a Text-mode reply read aloud does not | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | cost | The clip is made once per voice and model, and the account whose request first needs it pays for that one speech call (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #657 | reliability | The end of a reply's audio waits at most 5 s for the answer on the clip, then the queue ends without it (`ANNOUNCEMENT_WAIT_MS`, introduced) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | UX | A thread with a waiting change that is also over the length limit: the waiting change answers first, and the length refusal comes after it is decided (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | UX | A Voice reply that takes the thread to the limit plays to its end before the limit shows; the web keeps the session mounted, as the iPhone already did (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | UX | Voice opened on a thread already over the limit shows only the limit screen; a waiting change there is decided on the thread page (ticked on node 201899) | Opus 5.5 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | UX | The combination review's note left as it is: that limit screen does not say that a change also waits (ticked on node 201899) | Fable 5.2 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | testing | The combined Voice behaviour was not checked in a running app, only by tests (ticked on node 201899) | Fable 5.2 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | testing | The lock screen and the spoken sentences were not checked on a real iPhone (ticked on node 201899) | Fable 5.2 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-12 | #658 | testing | No real speech call was made for the announcement clip before the merge (ticked on node 201899) | Fable 5.2 | accepted by merge (PR #658, 2026-11-12) |
| 2026-11-13 | #675 | UX | "Loore didn't hear any words" stays a written notice, not a spoken sentence (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #671 | privacy | A recording saved as Public also makes its audio public, including words later cut from the transcript, also when Public is chosen after recording (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #671 | privacy | A batch cancelled for a purge can still leave one file at OpenAI until a manual clean-up; no daily sweep (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #671 | privacy | Usernames and X handles still appear in a few log lines (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #679 | UX | A Voice turn in a thread switched to no AI before anything was transcribed gives the "nothing could be transcribed" notice, without the spoken sentence about AI usage (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #679 | testing | Not checked on a real iPhone: the spoken refusals on the lock screen, on Bluetooth and CarPlay, and the dictation save (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #679 | testing | No real speech or provider call before the merge (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #679 | testing | The deploy script was run only against stand-in commands, not on a server (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-13 | #679 | testing | Mobile Safari, where the device's own voice usually says the refusal, was not checked (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #679, 2026-11-13) |
| 2026-11-20 | #661 | product scope | Every approved account on the alpha plan on the day the command runs counts as a tester, pre-filled accounts included (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #661 | product scope | A tester needs no card until they subscribe; after the month they can read and export but get no new AI replies (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #661 | product scope | A tester who first signs in after the month ended gets no free month (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #664 | cost | An inviter who does not pay keeps the earned credit until their first payment (ticked on node 201912) | Opus 5.5 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #680 | UX | The "no subscription" refusal at the start of a Voice turn is not spoken (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #680 | testing | No real Stripe payment outside the sandbox before the merge (ticked on node 201912) | Fable 5.2 | accepted by merge (PR #680, 2026-11-20) |
| 2026-11-20 | #681 | release/ops | CI jobs get time limits (backend 30 min, changes 5, frontend 20, security check 15) and the apt step 5 min with 3 retries and 20 s timeouts; the apt commands themselves are unchanged, since a flaky step is re-run, never weakened | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #681 | testing | Parallel backend tests left out: they are not reliably green, because test files replace modules at import time | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #683 | privacy | Glean's text font (Newsreader) is served from Loore too, since it came in the same request to Google | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #683 | release/ops | Font files committed to the repository from the official packages, not added as npm dependencies; weights, styles and subsets as Google served them; the two most used weights preloaded | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #683 | UX | Glean's text font ships as the regular cut, not the variant that adjusts to text size (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #686 | privacy | The account's Default AI usage turns search off, not an entry's own setting; an entry set to None on an account that allows AI is never embedded, so it never comes back as a result | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #686 | privacy | For such an account the AI's search tool answers that search is off, with no embedding call; the tool stays in the list so that the prompt's cached prefix does not change | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #686 | product scope | Keyword search is refused on the server for everyone but admins, not only hidden in the apps; admins set to None keep it | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #686 | user-facing text | "Search needs AI to find things by meaning. Your Default AI usage is set to None, so Loore keeps your entries away from AI. You can change it in Account settings.", with a link to the setting, as Voice mode words it | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | UX | "Start from your tweets" sits on the Account page below Default AI usage, shows "Not answered yet" until answered, and appears for X sign-ins, pre-filled accounts and anyone who answered | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | privacy | A No stops every pre-fill, also one under way, and the load script refuses an account that said No | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | privacy | After a No, the tweets already brought in are left out of every AI read of the writing as a whole (profile, intentions, recent context, a reply's background, archive search); a thread the person opens still reads its own entries | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | privacy | A first build under way when the No comes: windows read from the tweets are kept but not AI-readable, and no final merge goes out over them; merges already at the provider are collected | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | data safety | The person's own archive upload wins over the pre-fill's copy of a tweet | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | user-facing text | The card's No line on an account already pre-filled says the profile and intentions stay in use until edited, instead of "You'll start from a blank page" | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #687 | product scope | A Yes after a No starts nothing by itself; starting the pre-fill stays with Peter (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #691 | privacy | One mechanism, #326's per-call licence: posts fetched through X's API, and AI replies, artifact versions and todo versions written from them, read as Chat in the licence and on screen | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #691 | privacy | An account that ever had a pre-fill through X's API keeps its profile, intentions, memory and other documents written from its writing at Chat for good, pages typed by hand included; only deleting all its writing lifts it (ticked on node 201963) | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #691 | privacy | An AI reply written from such posts is stored at Chat and never offered Train; a reply under it starts at the thread's setting | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #691 | data safety | A pre-filled post that the person's own upload also holds takes the upload's text, since a post's id proves nothing; a post the person edited in Loore keeps the edit | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #691 | privacy | Older posts with no record of their source are labelled where the pre-fill's own file exists; on accounts someone signed in to and without such a file they are only listed (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | reliability | A failed refresh and an export that stays old both log at ERROR, at most once a day per problem | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | UX | Glean's sentence about old posts is computed from each read (newest post more than 36 h older than the read), not stored, so reads of 4 to 13 November show it too | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | reliability | A Glean never waits for the archive: the new interface is read in the background and only for one-day reads; longer windows stay on the export | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | reliability | Long reads resume from their cursor after a failure; a pre-fill pages at most 30 minutes a run and continues in later runs | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | cost | Glean's background reading is capped at 1,000 requests a day, so pre-fills keep at least 19,000 of the key's 20,000 | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | reliability | Without a key, the old interface until 19 November, then a plain error naming the setting; an empty answer from the retired interface is never read as "not in the archive" | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #690 | reliability | Introduced values: an export older than 36 h counts as stale; a day ends at 07:00 UTC; 3 days kept; the admin check scans 2,000 posts; 5 tries, Retry-After capped at 60 s, 30 s timeouts; a failed day waits 1 h; 8 continuations per pre-fill; unfinished pre-fill files kept 7 days | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | privacy | An unclaimed prepared account is deleted through #269's account deletion and its purge; cost records are kept, detached from the person; nothing is decrypted | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | data safety | The purge checks again just before deleting: a sign-in or a Keep that arrives after the account was hidden wins | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | privacy | No email to the person before or after, and the handle is not held back for 365 days | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | product scope | Activate & Welcome keeps the account for the link's 30 days | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | UX | Keep in bulk in the admin box and on the command line; the dry-run list says why each account is due and where its 90 days count from | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | product scope | Deleted on day 90 directly, without the 30-day restore window of a normal account deletion (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | product scope | Preparing an account again restarts its 90 days (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #701 | reliability | Introduced values: at most 10 deletions a night, at 02:41 UTC; accounts prepared before the new date column count from their first pre-filled entry; a Keep date given as a day lasts to its end, UTC (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #703 | reliability | At most 60 sign-in requests per 15 minutes and 200 a day from one network, sized for a workshop; both are settings (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #703 | UX | A sign-in link works until it expires, however often it is opened; a page with a Continue button, which would allow true single-use links, is not built (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #703 | reliability | Without Redis the limits count per process, so sign-in never stops because Redis is down | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | data safety | A batch is deleted only after the caller's commit, so a crash leads to a later delete, never to a lost result | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | reliability | "No longer needed" is read from the job's committed state, not from a hook at each place a job ends; failed, expired and cancelled batches are deleted too, a running one cancelled first | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | reliability | A failed delete never fails the job and is retried hourly; after 5 failures in a row, one ERROR and then one try a day | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | privacy | The record of each batch (ids and times) is kept after the batch is deleted | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | data safety | A paid result that came back but was not saved keeps its batch for 29 days, Anthropic's documented availability | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | release/ops | The clean-up script for old batches reads only batch ids recorded in Loore's database, prints counts only and is a dry run by default | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #695 | reliability | Introduced values: an hourly sweep at :43 looks at 100 rows; the script pauses 0.3 s per batch | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #699 | data safety | An import queued before the deploy with Public or Circles runs as private, so nothing is lost | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #699 | privacy | A re-import changes only the AI usage and never privacy, so it can no longer lower an entry the person made public | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #699 | privacy | Imported entries already public or shared are left as they are | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #699 | privacy | When a conversation published by hand is imported again, its new messages arrive private under the public copy (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #682 | data safety | A recording under way when the account stops being let in is finished and transcribed; no new recording, upload or reply starts | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #682 | UX | The apps stay on the recording's screen until it is done, then show the subscribe page or the not-let-in screen | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #682 | user-facing text | The spoken sentence is the entry's own text, one per reason, naming the state and never where or how to pay | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #682 | privacy | The data download includes unsaved drafts that hold text, for every account (ticked on node 201963) | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #682 | reliability | Introduced values: a shut-out account can finish a recording for up to 3 hours after it started (ticked on node 201963); the web waits at most 15 s for a refusal sentence | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | product scope | The invite's month is the month it was made in: withdrawn or expired frees it, used ends it, one open at a time | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | product scope | Accounts whose subscription ended may invite; accounts never let in may not | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | privacy | An invite to an address that already has an account is accepted without a word, so no answer tells whether an address has an account | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | privacy | The invited handle or address is kept only while the invite is open, and is deleted in the purge | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | cost | The inviter's credit stays capped at what the friend paid; the friend's credit is not capped | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | user-facing text | The trial's and the free month's limit texts say the limit lifts at the first payment; the spoken sentence is unchanged | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | cost | An X invite looks up the handle's account, the archive first and then one X read of about one cent, counted against the inviter's usage (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | product scope | An unused invite expires after 30 days (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #696 | cost | A tester who used the whole usage ceiling in the calendar month of the first payment stays capped until the next month | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | product scope | An account is let in on its first request and marked approved; accounts Peter deactivated during the alpha count as blocked | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | product scope | An alpha plan becomes free when an account is let in automatically or by a whitelist or pre-fill; Activate by hand keeps its effect (the testers' free month) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | UX | No welcome email from a whitelist or pre-fill, since the outreach is Peter's own | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | privacy | A blocked account can download its data and, on the web, cancel its subscription | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | cost | Blocking a subscriber cancels and refunds nothing (ticked on node 201963) | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | UX | Block works on any account, and Unblock restores the account exactly as it was | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | product scope | If payments are switched off again, accounts let in automatically that never paid go back to waiting (ticked on node 201963) | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | UX | "Start from your tweets?" also on the subscribe page, the first screen a new account now sees | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | cost | One free trial per card as well as per account; the testers' free month is exempt (ticked on node 201963) | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | reliability | No background job runs for a blocked account | Fable 5.2 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-20 | #700 | reliability | Introduced value: new accounts are marked "new" in the Users tab for 7 days | Opus 5.5 | accepted by merge (PR #708, 2026-11-20) |
| 2026-11-21 | #694 | data safety | A recording that holds audio is turned into text to its end, within the length bound, whatever its pauses, calls or time offline; the usage limit is asked only when it starts (#341) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | reliability | A recording untouched for more than a day counts as a new start when it takes audio again, so at the usage limit continuing it is refused; its stored audio is kept (ticked on node 201992) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | cost | Lengths and the transcription cost come from the audio as decoded, not from the length a file's container states | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | data safety | Audio that cannot be measured is re-encoded on the server and only the measured audio is sent; audio that cannot be read at all is kept with the recording, its part is marked as not turned into text, and the entry says so | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | reliability | At most six unfinished recordings with audio, thirty starts without audio in fifteen minutes, and five uploads waiting at once; an interrupted upload can continue for 24 hours (ticked on node 201992) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | user-facing text | The refusal for too many unfinished recordings says what the person can do: "Save, finish or discard one of them, then start a new one." when recovery offers one, and to wait for one to finish when it offers none | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | data safety | A daily task removes recordings that never received audio once they are a week old, never one with a chunk, a file or draft text; a phone that could not send its first piece for that long keeps the audio (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | cost | An upload accepted at its start is turned into text without asking the usage limit again at its end, as a recording is (#341) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | data safety | Past a size or count bound, further audio is refused and nothing of it stored, and what came before is kept; the web stops the recorder and keeps the audio for "Save audio" | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | UX | Offline from the start for more than 15 minutes with the limit reached meanwhile: the iPhone keeps the audio on the phone, the web keeps it in the page for "Save audio"; no storage that outlives the page is added for this case | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | reliability | A data download runs one at a time per account and at most 10 times within an hour | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | product scope | The limits sit in the routes and tasks, not in the access gate, so they hold for every account, also for a recording an account may finish after its access ends | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #694 | reliability | Introduced values, besides the lengths Peter set: 8 MB a chunk; 2 minutes of audio a chunk on average; 15 minutes before a recording without audio counts as a new start; the clean-up after 7 days, 500 a run; 8 MB pieces and at most 200 for a file upload; 20 minutes of local audio work per task run and 3 follow-up runs; a start waits at most 10 s for another start of the same account | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | cost | Every start counts the account's audio stored or queued but not yet recorded as cost, at the transcription price | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | cost | A chunk counts 15 s until its part is measured merged; an upload counts nothing until its finalize, then its measured length, or the largest of three estimates when it cannot be measured within 15 s | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | UX | A refusal that comes only from waiting audio is not the monthly limit: "Loore is still working through your earlier recordings. Try again in a minute.", and the apps don't mark the account as capped | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | UX | At the limit, only the recording being spoken into (the newest started, within 15 minutes) takes its first audio without the limit being asked | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | UX | If the limit is reached between a start on the phone and a later start on the laptop, the phone's first audio is refused and the phone keeps it (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | UX | On the web, a recording that is not the newest stops when the server answers "try again in a minute"; the iPhone sends it again (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | cost | An upload whose transcription was interrupted counts as waiting audio for up to a day, so a person close to the limit is asked to try again until then (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #709 | reliability | Introduced values: 15 s for a chunk not yet measured; 15 s to measure an upload at its finalize; 32 kbps for a file counted by its size; waiting audio counts for 24 hours; Retry-After 60 s | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | A bundle loads only into the account whose X id an X sign-in or Connect X proved; a handle or an email never finds an account | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | A No or no answer starts nothing; a No to the tweets and AI usage None are refused on every path | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | data safety | A No during a load keeps what was loaded, and a later Yes continues with the rest | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | UX | The Yes does no storage work; the card shows "Preparing your starting point…" only once material is found | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | data safety | The admin's load refuses an account someone signed in to or one with writing of its own, unless "Load anyway" is ticked; the person's own Yes refuses only an account with writing of its own | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | Old pre-fills without a record of their source are refused with their own reason, not guessed | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | Nothing in a bundle is taken beyond what a pre-fill makes: every row passes an allow-list, everything is stored private with AI usage at most Chat, and encrypted on write | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | product scope | The person is let in when the load is done, through #700's rules, never an account blocked or marked as spam; the admin's load lets nobody in | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | cost | One final merge costs about 10 cents, up to about 2 dollars in the worst case over three attempts; it is the one call exempt from the subscription gate, so Loore pays it before the person has a trial (ticked on node 201992) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | reliability | Exactly one merge call per account: never for AI usage None or after a No, never for a deactivated or deleted account, never over a profile version the person wrote | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | UX | "Preparing your starting point…" waits at most 3 minutes for the merge, then the person is let in with the loaded profile and the merged one replaces it later (ticked on node 201992; the missing notice is the entry "#702: a late merge replaces the profile without a notice") | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | data safety | A merge that lands after the person edited their profile is not saved: the user's edit wins | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | reliability | A failed merge is not saved and has its own cost type, so it never delays the account's ordinary profile updates | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | release/ops | A load reads the bundle part by part, checks every part before writing anything, keeps one part in memory and nothing on the worker's disk | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | The lab export refuses to run where content is encrypted, and a deletion requested during an export holds | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | A lab account counts as used by a person only from real signs of a person, never from an address on the account | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | An account made ready that nobody signs in to stays recognisably unclaimed for #701's 90 days, and loading it again restarts them | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | provider | The load does not take the lab's model choice; an account keeps its own model | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | data safety | A load is safe to repeat: a second one answers "already loaded" and nothing is added twice | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | reliability | A failed load says why in the admin panel and is logged as an error; a storage failure becomes a short error within seconds; three runs in a row without progress stop the load | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | Deleting an account on production does not delete its bundle; one command on the lab removes it and excludes the X id | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | privacy | A person's No on production does not remove their bundle from storage; removal is one command on the lab (ticked on node 201992) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | product scope | "Make ready" in the admin approves nobody, so the account shows as unapproved until its first sign-in (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | UX | With payments off, if "Make ready" runs first and the person says Yes while it loads, the person stays on the waitlist and the card says the starting point is ready (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #702 | reliability | Introduced values: parts of 500 entries; runs of 120 s; a load without a sign of life for 5 minutes is sent again; 60 s after an error; 10 s per storage call; the apps poll every 3 s; the merge is polled every 10 s and tried 3 times, after 60 and 300 s; a running merge counts as under way for 65 minutes | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | reliability | One signup email per account, claimed in the database before it is sent; only a first acceptance of the terms counts, and with payments off the approval email is now sent once per account too | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | UX | The email goes once to the existing admin mailbox if at least one admin has the setting on | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | privacy | The information email holds only the username, how the person signed in, whether the account was prepared, and the time; log lines name the user id | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | product scope | An account already marked as spam when it accepts the terms sends no email | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | UX | A plain checkbox in the Users tab that saves on change, on for existing admin accounts | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | reliability | A signup email that fails to send is not sent again; the account still shows at the top of the Users list as new (ticked on node 201993) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #722 | product scope | An admin account in its deletion grace period still counts as wanting the signup email (ticked on node 201993) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | user-facing text | A customer deleted in Stripe gets the issue's own sentence, "Something is wrong with your billing record", with Loore's contact address, answered as 409 since a retry does not help | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | UX | For a referral's free week the plain message comes as a notification; the side is recorded as failed and the admin gives the week by hand later | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | cost | Nothing is created in place of the deleted customer, on any path | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | data safety | The clearing command reads a subscription the account still records from Stripe, records it as ended if Stripe says so, and refuses while it is still running | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | data safety | The command also checks the customer at Stripe and refuses while Stripe still has it or cannot be reached | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | data safety | A late or resent Stripe event no longer writes a cleared customer back onto the account | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #723 | reliability | The next checkout gets a new customer also within Stripe's 24-hour window for repeated requests: a counter on the account changes the request's key | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #725 | UX | An account the gate let in and later marked as spam reads as not approved: both apps show their existing not-active screen, and its API tokens are refused | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #725 | product scope | The spam mark stays after Activate, and Unblock never approves an account marked as spam | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #725 | UX | The Users tab shows such an account as "Held (spam)"; the Subscriptions tab does not show it (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #725 | user-facing text | The Spam button's tooltip says what the mark does while payments are on | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #725 | cost | A paying subscriber marked as spam loses access while Stripe keeps charging, as for a blocked account; the person can still cancel (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | product scope | The place in the day lives nowhere new: a Glean leaves out the tweets the thread's earlier Gleans of the same day read; two threads page on their own, and a deleted or failed Glean's tweets come back | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | UX | When a thread has gleaned all of the day's tweets, Glean says so as a refusal: no model call, nothing billed, said aloud in Voice mode | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | product scope | A day that fits one Glean is read as before; a second Glean on it says the day is done | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | cost | The earlier Glean list is no longer sent again for the prompt cache; what comes before the list is the cached part of a later Glean | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | cost | Counting the list adds no billed call: a local count on OpenAI models, an estimate on the others | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | product scope | A Glean on a model without a local count reads about a third as many tweets; calibrating Anthropic Gleans is left for later (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | provider | The Glean model choice is untouched | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | reliability | A refused Glean no longer counts towards the thread's length, and the length check before a Glean leaves the fitting to the Glean itself | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | UX | In two rare cases the thread page shows no limit although the next reply is still refused; nothing over the limit is sent (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | UX | The line above a gleaning shows when its own tweets were posted | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #726 | user-facing text | No changelog section while Glean is behind its rollout gate | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #727 | release/ops | Three libraries and the test runner are held below their newest versions, which break Loore on the newer Python; upgrading them is separate work (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #727 | user-facing text | A PDF too large for the import's memory limit is reported as too large, not as damaged, also where loading a module fails first; the log line names only the error type | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #728 | UX | On the iPhone, Connect X that finds a prepared account sends the person to the website instead of asking there (ticked on node 201993) | Opus 5.5 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | reliability | The audio bound for one recording in bytes, about 346 MB: four hours at the highest audio rate allowed for (Peter left the size to the builder; ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | UX | At the four-hour bound the web and the iPhone stop the recording, say so, and make the entry and the Voice reply from the audio taken (ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | user-facing text | "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved." (ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | user-facing text | The 59-minute warning keeps its time and reads "You've been recording for 59 minutes. One recording is turned into text up to two hours; for longer, continue in a new recording." (ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | release/ops | The four-hour bound ships before the iPhone build that handles it; until then an older app's recording past four hours ends with "Part of your recording hasn't reached Loore yet (no connection?)", and the recovery banner offers the first four hours (ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-21 | #730 | testing | Not measured: a four-hour recording keeps about 230 MB in the web page and about 115 MB in iPhone dictation for "Save audio" (ticked on node 201992) | Fable 5.2 | accepted by merge (PR #730, 2026-11-21) |
| 2026-11-23 | #735 | privacy | The artifact-name clean-up prints counts only and reports a database error by its type alone, so no name a user gave reaches its output | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | data safety | The clean-up is a dry run by default; only `--apply` changes records | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | data safety | A deleted artifact that the daily clean-up has not removed yet gives its old view records an id of its versions, so they are deleted with it; one also viewed since #729 then counts as one artifact instead of two | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | privacy | Old view records of a name with no version left get a negative number per user and name, which keeps the count and drops the name | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | data safety | Accounts whose content or account deletion is waiting are skipped and counted, and a later run cleans them, so a restore finds its records matched to its artifacts | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | release/ops | The clean-up works in small batches: one statement per user and name, so a stop never splits a name between two ids, and a commit every 500 rows (introduced value) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | data safety | An artifact deleted, made again under the same name and deleted again before the clean-up keeps its oldest view records one daily clean-up longer (ticked on node 201999) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #735 | data safety | A deletion request that starts in the same milliseconds as the clean-up's step for that account is not seen by that run (ticked on node 201999) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | The four-hour stop message in iPhone Voice is the app's toast without its time limit, with a × to dismiss it; nothing in the turn waits for it | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | The two-hour and the four-hour messages stack, oldest on top; the same message is not shown twice, and sign-out clears them | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | At the four-hour stop iPhone Voice also posts a notification with the same words, as at 59 minutes, because Voice is used with the screen off | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | A four-hour stop found only at Stop gets the same message, sound and notification, and the turn is not stopped a second time | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | iPhone Voice says "longer than two hours" from the recorder's own audio length, so the text can stop up to about five minutes before the message appears | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | The two-hour message in Voice has no sound and no notification, as on the web, and shows once per recording | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #738 | UX | A lasting message is kept in memory only: if iOS ends the app in the background it goes, and the notification stays | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #739 | release/ops | Without the Community Archive key, every archive lookup gives the existing "key is missing" message before any request, also for handles that are not valid | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #739 | release/ops | The setting that chose between the retired interface and the export by an account's tweet count is removed | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #739 | UX | The pre-fill's progress estimate is the account's tweet count on X, and the admin panel's archived count goes, since the new interface gives no count | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #739 | release/ops | The settings for the archive's nightly export stay, since the export is not the retired interface and Glean still reads it | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | cost | After the spam hold ends, a kept Yes or a stopped load continues at the person's next visit, not when the mark is removed, so Loore pays only as people arrive | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | data safety | A Yes given while held is kept as one row in state held, which is never sent and reads nothing, so later visits do not read storage again | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | data safety | A load the hold stopped continues in the same row from where it stopped; what was loaded stays and earlier parts are not read again | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | data safety | A load that the person's No already cut short ends as stopped, not held; a later Yes loads the rest in a new load | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | product scope | A load started by "Make ready" that the hold stopped is not continued by itself; the admin runs "Make ready" again, and the admin panel says which case applies | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | reliability | Every stop of an account (deactivated, deleted, held as spam) is checked before each part of a load, not only at the start of each run | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | product scope | What "held as spam" means is unchanged: with payments off nobody is held, and a load the hold stopped continues at the person's next visit | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | reliability | The hold is logged as information, not as an error, like Deactivate and the person's No | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #740 | data safety | If the person's No and the spam mark land within the same minute of one running load, the load ends as held instead of stopped, and the entries loaded so far stay without their reply links until a later Yes (ticked on node 201999) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | A late final merge of a starting point is followed by the existing profile watcher, progress answer and user data, as a third source after the two profile builds | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | Only a merge that ends after the person was let in gives the notice; one that ends within the wait gives none | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | No notice for an app opened only after the late merge finished, as for a usual build | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | A late merge that ends without a version says nothing: no failure or retry message | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | The server decides whether the late merge saved its version, so a version the person saved meanwhile does not read as the merge's | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | product scope | The notice comes whoever started the load, the person's Yes or the admin's "Make ready" | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | UX | On the iPhone the late merge gets the same "Your profile has been updated ✓" toast as a usual build | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #741 | reliability | The late merge is polled every 5 s, the sync build's existing interval | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | cost | Tweets count as known when the export holds them, retweets and empty tweets included, so an account already in the export stops after one request | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | data safety | Only entries from a read that covered everything older stop the read (a Community Archive pre-fill or the person's own archive upload); entries from the X API pull or with no record of their source do not, at the cost of a few extra requests | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | privacy | A tweet the account holds from the X API pull that the archive also returns stays one entry with its marks, so it stays out of training | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | reliability | An empty page never stops the read; a stop rests on tweets actually seen | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | UX | The admin's "force the export" is kept as "export only"; an account the export does not hold fails with a message saying so | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | release/ops | A pre-fill downloads the archive's newest export when the cached copy is older; with no export it reads the account through the interface, and an export that cannot be read counts as none | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | cost | Timeline requests are made only for the account being filled and stop at the first page of known tweets; the export is a public file, not a paid call | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | privacy | A No to the tweet seed is checked before the first request and after every page, and the tweets staged for that pre-fill are deleted at once | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | privacy | Every tweet, from the export or the interface, is stored as Community Archive content: private, AI usage Chat, no X API mark; no X API call is made | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | release/ops | The export is scanned for the one account with a memory cap, one thread and 1,000 rows at a time, under the export's readers' lock | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | data safety | A half-finished read in #690's oldest-first order is started over, not resumed | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | testing | The pre-fill's request count covers every timeline request, retries included, summed over the runs of one pre-fill | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #742 | reliability | The pre-fill's 30-minute run bound now counts from the start of the run, the export step included, so the time left for the import stays as sized | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #750 | UX | Write New Entry's typed path shows a refused automatic reply the way the thread page does, from one shared handling per app | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #750 | UX | Write New Entry's recorded path shows the server's refusal for 10 s, as the form's other branches do | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #750 | UX | A thread-length refusal on a new entry gives no toast; the entry's page shows the limit | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #750 | UX | On the iPhone, an edit that makes the thread too long switches the reply form to the limit at once; an inline reply that reaches the limit leaves the page it was written on as it was | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #750 | UX | On Write New Entry the usage limit and the subscription refusal keep their banner alone, with no toast | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | UX | A Glean refused because the thread is too long shows the 8-second toast and the page goes back to the entry, as for other failed Gleans | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | user-facing text | The toast uses the server's thread-length sentence, with the app's copy of it as the fallback | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | UX | A chat reply refused for the thread's length still shows the limit in the reply form, with no toast | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | product scope | A Glean's refusal still does not count toward the thread's length (#717); the message is the fix, not a new state | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | UX | The toast shows only on the page that watches the Glean itself | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #751 | UX | The entry still offers Glean after this refusal; each press is refused again with the reason shown and nothing billed (ticked on node 201999) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #764 | UX | A writing form counts as closed when the app releases its state, not when it leaves the screen, so a tab switch, a screen over it or scrolling does not stop its dictation | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #764 | data safety | A left recording is released only when the server has every piece; with pieces still on the phone it is offered after the usual 45 s | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #764 | data safety | The release of a left recording carries the device key, as on the web, so a recording another device continued is not released | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #764 | data safety | A continued recording still waiting for its claim sends nothing when left, as before | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #764 | UX | The Voice screen does not wait for a left recording's release before it asks for unfinished recordings; coming back within a second or so, the recording is offered on the next visit | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | Unsent audio kept on the phone has no age limit, matching the existing "kept on this phone" promise (ticked on node 201999) | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | A sign-out the server caused (a refused sign-in on any request, at launch, or leaving the restore question) keeps unsent audio; the person's own Logout deletes it after a question | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | Logout deletes only the unsent audio of the account that logs out; on the "can't reach Loore" screen, where the account is unknown, it asks about and deletes all of it, and says so | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | privacy | Upload queues left by earlier builds go to the first account that signs in; the server takes a recording's pieces only from its own account | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | When the server refuses the sign-in, every upload stops at once and is held; when the same account signs in again, its recordings are read again and given-up pieces get another chance | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | Continue recording numbers new pieces after every piece the phone holds and the server's; the waiting pieces go first, and uploading them before the claim was left out | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #765 | data safety | A recording the server no longer has is removed from the phone when the server says so for the signed-in account, so Logout no longer promises an upload that cannot happen | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | On the iPhone, an unsaved edit older than the entry's last change is offered below the entry's current text instead of loaded | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | UX | The older edit is shown in the todo editor's "Your text, not saved" box, with Use my edit, Copy and Discard | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | Use my edit is offered only while the form's text is the entry's, so it never replaces new typing | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | Typing next to an older edit keeps both texts on the server, and the box comes back on every open until the person uses or discards it | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | At most one older edit is kept per entry, the most recent; one with the same text as the newest draft is not offered | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | Discard deletes only the older edit and the trash button only the typing; Use my edit saves the older text before it deletes the older row | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | A save made elsewhere (a tick on the thread page, an edit on the web) does not delete the iPhone's edit draft | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | The server decides which draft is older from its own times; a change that is not to the text, such as privacy, also makes a draft count as older, so it is offered instead of loaded | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | data safety | A draft marked older whose text is the entry's own is neither loaded nor offered | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-23 | #766 | product scope | The web edit form is not changed here; the same case on the web is filed as #767 | Opus 5.5 | accepted by merge (PR #745, 2026-11-23) |
| 2026-11-24 | #794 | cost | Trials of accounts not prepared in advance: the number that starts the waiting list counts accounts let in, not trials started, so that it bounds cost (ticked on node 202020) | Fable 5.2 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | product scope | A Community Archive person whose data is loaded only on arrival counts as from outside and can reach the waiting page until the load has finished (ticked on node 202020) | Fable 5.2 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | product scope | When payments go on, people from the Alpha's waiting list who come back are let in up to the day's number and the rest keep waiting; Peter can raise the number on the day he invites them (ticked on node 202020) | Fable 5.2 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | privacy | iPhone: outside Loore the entry's heading shows only after the phone has reported an unlock; after a mere switch of apps, Control Center and the Dynamic Island show "Listening" (ticked on node 202020) | Fable 5.2 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | privacy | Under one's own Private Glean, a Public reply from an account whose default is Public keeps the prompt entry between them Private, typed or recorded; the two branches had differed here (ticked on node 202050) | Opus 5.5 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | product scope | The public lists recognise prompt entries made before 3 September by their link to a prompt, later ones by a mark that every path sets since 2 September (ticked on node 202050) | Opus 5.5 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | reliability | Introduced values: the hourly Stripe read waits 10 minutes after a paid period ends and asks about at most 200 accounts an hour (ticked on node 202050) | Fable 5.2 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | data safety | A backup restored onto another iPhone brings the unsent recordings but not the sign-in, as on production; once the person signs in, the recordings are sent (ticked on node 202050) | Opus 5.5 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #794 | reliability | Introduced values, the limits for the Beta: 20 AI replies in progress per account, 200 public entries a day in other people's threads, 500 new clips a day, 20 Community Archive fetches a day, 24 manual X bookmark syncs and 10 X invite lookups a day, 40 open live connections, 20 billing-portal openings an hour, 5 AI drafts per poll answer; Sign in with X, deletion emails and request sizes have limits too (ticked on node 202050) | Opus 5.5 | accepted by merge (PR #794, 2026-11-24) |
| 2026-11-24 | #779 | UX | The iPhone drops the toast where the thread page and Write New Entry take it from, as it already did for the usage limit; paths with no banner on screen (Voice, recording, dictation, Glean) keep their message | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #780 | user-facing text | The waiting page's address /alpha-thank-you, its component and file names and all identifiers stay as they are | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | privacy | When a refused sign-in belongs to a deleted account, the server's 401 adds the account id, the deletion date and whether it can still be restored; only a holder of a sign-in cookie the server signed gets them, and every other 401 is unchanged | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | data safety | Unsent audio of an account that can no longer come back (its deletion has started, or the account is gone) is removed from the phone at once | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | data safety | The phone removes the audio at the server's deletion date itself, with no margin; after a deletion made on the phone whose answer had no date, 30 days from then | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | data safety | When the phone cannot tell, the audio stays: a 401 that names a deleted account without a date, or a 401 without the new fields, keeps it as after any sign-out | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | data safety | A sign-in of the deleted account on the phone counts as its restore: the date is cleared and the audio uploads | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #781 | data safety | Recordings adopted from an earlier build follow the account that took them and are removed with its audio; queues that no account has taken are left alone | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #743 | cost | A Haiku Glean's budget is Haiku's price step less the thread limit's 2 % margin, 98,000 tokens, taken from the price table rather than a second copy of the number | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #743 | UX | A thread with no room for a Haiku Glean refuses it before any call, nothing billed, with a sentence that names the model and says to pick another model or start a new thread; the thread-length sentences stay where the thread itself is too long | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #743 | provider | A Glean refused on Haiku is not moved to another model; it still runs on the model the person picked | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #743 | cost | With the thread limit turned off, a model's price step sets a Glean's size | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #743 | reliability | Counting a long thread's rest with Anthropic's free count endpoint before a Haiku Glean is left for later; until then only the 2 % margin keeps such a Glean under the step | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #775 | provider | Only the OpenAI chat default moves to GPT-6.2 Astra; the server's default model, the Anthropic chat default, the OpenAI profile models and the Read and Glean defaults stay | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #775 | cost | The price table's version goes from 9 to 10, since a new model's prices count as a change | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #775 | user-facing text | The What's new entry says the default reaches people whose picked OpenAI model is no longer offered, not people who picked none, and gives the two price differences (20 % and 60 %) rather than one figure; the model keeps OpenAI's name, GPT-6.2 Astra | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #775 | reliability | GPT-6.2 Astra's tokenizer is assumed to be o200k, as for the other GPT-6 models; it only chooses the estimate used before a person's first profile chunk is measured | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #788 | data safety | Fixed at the cause: the cascade now runs from an entry to its pins, so deleting a pin no longer deletes its entry, rather than a change in the edit route | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #788 | data safety | An edit removes only the pins of the placeholders it removed; a pin that no placeholder in the old text accounts for (a document a reply's turn read) stays | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #789 | provider | The fix is web only. On the iPhone, an account whose saved model is no longer offered still gets the picker's replacement saved when Account opens; it stays, since that is the model that runs anyway, and no issue is filed | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | provider | The server decides a continued Voice turn's model and ignores the model the app sends, so iPhone builds already installed get the fix without a TestFlight build | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | UX | Voice Mode on the thread page uses the thread's model also when the LLM Response picker shows another one; that picker's choice stays with LLM Response | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | provider | A Voice turn in a thread whose model is no longer offered stays with that provider: on the account's model if it is of that provider, else on the provider's default | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | provider | Only replies Loore made for this user in Loore set the thread's model; another member's replies and imported replies never do, and a thread on a provider the account has since left continues there | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | provider | A read-only model sent with a continued Voice turn is neither refused nor used; the turn runs on the thread's model | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #790 | provider | The Glean default still takes its provider from the person's earlier replies, imported ones included; today this changes nothing, since both providers' Glean default is GPT-5.6 Luna | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #792 | UX | What the picker shows is what runs: with nothing picked, the server answers on the model the picker suggests, and a pick counts only while the picker still shows it | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #792 | provider | A model picked in the LLM Response picker also answers the next typed message on that page, as before | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #792 | release/ops | No server-side guard for iPhone builds already installed, which keep moving threads with typed replies until the next TestFlight build; the server cannot tell an unpicked account model from the same model picked | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #792 | UX | When the request for the picker's suggestion fails, the picker shows the account's model while LLM Response answers on the thread's model; it stays, since it needs that request to fail and moves nobody to another provider | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | cost | No server default named GPT-6 Astra or GPT-6 Sol, so none moved; jobs that rerun a stored model (an older todo proposal, a frozen admin poll) still call the retired model, which OpenAI still serves, at its own price | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | user-facing text | One What's new entry announces both retirements and GPT-6.2 Sol, under OpenAI's name for it | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | cost | The price table's version goes from 10 to 11 | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | data safety | A saved retired model is resolved to its replacement, never rewritten; an Account page loaded before the deploy that saves the replacement is left, since it saves the model that runs anyway | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | reliability | A server setting that names a retired model with a fitting replacement starts on the replacement and writes one warning line per process, instead of refusing to start | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | reliability | A server setting with an unknown model, another provider's model or a retired model without a replacement still stops the app from starting, as before; no issue filed | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | UX | An iPhone app started before the deploy offers GPT-6 Astra and GPT-6 Sol until it is relaunched; the server refuses such a pick and the app shows no error, as with earlier retirements | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #793 | reliability | GPT-6.2 Sol's tokenizer is assumed to be o200k, as for the other GPT-6 models; it only affects size estimates made before a call | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | release/ops | Old clients keep today's behaviour: a tick sent without the text it was made on is saved as before, on installed iPhone builds until the next TestFlight build and in web tabs until they are reloaded | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #798 | UX | Quick-add on the todo page still goes onto the newest list, since it only adds one line to Today; only ticks and the row "+" are refused on an older list | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #796 | reliability | The hourly job records a late first payment only from Stripe's own record of a paid invoice above zero, the test the payment event uses; nothing is inferred from the subscription being active | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #797 | privacy | A node counts as one's own when one wrote it or it is an AI reply one asked for, a Glean included; only the node directly above the reply counts, whoever's thread it is | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #797 | privacy | Under one's own public entry a reply set to Circles is saved as Circles too | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #797 | privacy | Craft mode's audio upload as a reply follows the same rule, so no way of replying refuses what another accepts | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-24 | #797 | UX | The reply form learns that the entry is one's own from the thread page, then from its own request; with neither, it stays locked to Public | Opus 5.5 | accepted by merge (PR #787, 2026-11-24) |
| 2026-11-25 | #801 | data safety | An edit's Save is checked against the text the form was opened on, not the entry's update time, which also changes with speech and privacy changes | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | data safety | Every device's unsaved edit of an entry is kept until the person saves, discards or uses it; an autosave never deletes another draft, and the form shows the one on the current text with the newest older one below | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | data safety | An AI artifact write based on a version ticked since is refused, and the AI redoes its change on the current text in the same turn; nothing is merged with the ticks mechanically | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | privacy | A settings-only Save from a form opened on older text may make the entry more private but not more widely readable or more used by AI; a widening is refused like a text conflict | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | UX | On the web an older unsaved edit offers Copy and Discard only, without the iPhone's "Use my edit", which would put older text over newer in one tap | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | privacy | The text a draft's form was opened on is stored encrypted in a new column, cleared with the entry, and left out of the data download, which has no earlier versions of entries | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | release/ops | Old clients keep today's behaviour: a Save without the text the form was opened on is stored as before, until the next TestFlight build or a reload | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #801 | reliability | Introduced values: 2 tries to lock the latest artifact version while checking an AI write; 8 s for the todo page's message | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #804 | cost | The models that get the no-cache option are those already flagged for cache diagnostics (GPT-5.6 and later), not a second flag | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #804 | reliability | A live one-shot call whose option OpenAI rejects is sent again without it and logged as an error; a Batch item rejected for it fails like any other 400 | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #804 | cost | Retries of one-shot jobs (the pre-fill merge's, a failed batch item's) pay full input, since they no longer read a first attempt's cache | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #804 | cost | The admin's batch reads keep writing the cache, like Glean | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | provider | No fallback: when the account's digest model cannot be used, its digest is not built that night and it stays due | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | cost | The digest's cap counts the whole request in OpenAI tokens with Loore's own counter, so a list in a denser language is cut sooner; the same list goes to Sonnet 5.5 | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | product scope | The digest's item cap of 1,500 is dropped; the token cap alone bounds the request | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | privacy | A digest rebuild at the cap decrypts only the lines it lists plus one | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | product scope | A reference's save time is when it was saved, else when it was fetched, for rows from before save times were recorded | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | product scope | References saved on the same day, as by an import, count as saved together and are ordered by their publishing date | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | product scope | An undated reference keeps "?" as its date in the digest's prompt, and the prompt's header says how many earlier-saved references are left out | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | cost | A change of digest model, prompt or cap rebuilds no digest; a digest is still made when a newer reference is saved | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #802 | cost | Introduced values: the digest's cap is Sol's 272,000-token price step less a 5 % margin (258,400 tokens); one token per line break, 4 tokens of message framing, 1.2 tokens a character when the counter cannot load, 500 rows per database fetch | Fable 5.2 | accepted by merge (PR #805, 2026-11-25) |
| 2026-11-25 | #807 | privacy | Pressing Save to shares is the consent for a share block one wrote oneself; no pending proposal is needed, and the save makes a private draft | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | privacy | Only a node's owner saves its share blocks: the entry's author, or the person an AI reply was written for; anyone else gets "Node not found" | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | UX | The blocks saved are always the pressed node's own, from its current text; the save no longer walks up the thread to an AI proposal | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | privacy | Writing, recording or importing a share block creates no share and no pending proposal; only the press saves it | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | product scope | A spoken or typed confirmation still saves only the AI's pending proposal; a block one wrote is saved with the button | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | data safety | After an edit, saved blocks are recognised by their text and type word, a changed type word counts as a new block, and an AI proposal's pending mark goes when no unsaved block remains | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | privacy | An edit never changes a share already saved or published | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #807 | privacy | Which share blocks of a node were saved is returned to the node's owner only | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | privacy | The digest still decrypts texts only up to the line that does not fit; keys are unwrapped in groups, so at most 63 keys past the cap are unwrapped while their texts stay unread | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | provider | A digest submission the provider refuses or fails leaves the account due; it is never retried on another provider | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | A digest run stopped by the time limit, a key-service outage or another error logs how far it got and raises, so it shows in Sentry; one account whose references do not decrypt is skipped | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | The collector reads all pending batches' statuses from the providers' list endpoints, many per call, so one batch per account does not mean one status call per account | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | Each account's digest is sent once a night; the 5 and 6 o'clock runs take only accounts due at 4:00 that no run reached, so a refusal's backoff and a failed batch still wait for the next night | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | Only one digest sweep runs at a time, the builder's addition beyond the brief, so overlapping runs cannot send an account twice | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | cost | A row is saved before each digest batch is created; on OpenAI a create whose answer was lost is found by a random token in its tag and collected, and an upload that no batch followed is deleted | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | After a provider refuses for an account reason or a full queue, the run reads no further lists for that provider; those accounts wait for the next hour | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | Introduced values: late runs until 6 o'clock local time; key groups of 8 to 64 rows; a one-hour sweep lock; a row left mid-create settled after one hour; 8 hex characters of token in each request id | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | reliability | No change for OpenAI's limit of 2,000 batch creates an hour; when an hour's OpenAI digest accounts come near it, accounts would be sent in small groups | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-11-25 | #806 | privacy | A digest batch created at Anthropic whose answer was lost is given up without reading the results of batches Loore has not registered; the account gets its digest the next night, and the lost batch is billed once | Fable 5.2 | accepted by merge (PR #809, 2026-11-25) |
| 2026-12-02 | #812 | release/ops | The Python locks are resolved with uv, once for every platform and only when they are refreshed; the server and the images install them with plain pip, and uv itself sits in the dev lock and is updated with the same wait | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | Two locks: the server's, and a dev lock that adds the test tools at the same versions; the server installs only its own, so no test tool reaches it | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | The wait before a release is taken is counted from 00:00 UTC of the day seven days back, so two refreshes on the same day write the same locks | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | reliability | A security update taken without the wait is recorded in an exceptions file, so the next monthly refresh does not move the package back to its older release | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | A deploy installs exactly the lock and uninstalls nothing; it prints how many installed packages are not in the lock, kept as a warning, since uninstalling during a deploy could remove something installed by hand | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | The names of installed packages that are not in the lock go only to the deploy log on the server, since the GitHub Actions log is public | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | testing | The monthly refresh installs the new locks on Linux x86_64 and arm64 and runs the lint gate and the backend tests itself before anything is pushed, so what is proposed is exactly what was tested | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | No `--only-binary` flag: every locked package has a wheel for both platforms (checked for each), so pip builds nothing | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | testing | pytest moves to the 9.1 line to clear the first audit's finding; the cap stays below 9.2, the release that breaks the suite, and no test changes | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-02 | #812 | release/ops | The monthly lock refresh runs on the 1st of the month, a few minutes off the full hour, when scheduled runs queue less | Fable 5.2 | accepted by merge (PR #812, 2026-12-02) |
| 2026-12-03 | #814 | release/ops | The daily advisory check runs only on production with the admin alert address set, so local development, the tests and staging send no request, and nothing new has to be set on the server | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | release/ops | `flask dependency-check` runs the lookup whatever the switches say, since a person ran it on purpose; it sends nothing, changes no state, and can also check the dev lock | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | release/ops | pip-audit is removed from the dev lock rather than kept, since the server's check covers the dev lock by hand with the same code; CI and the dev image install 21 fewer packages | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | reliability | A finding is a package, a version and an advisory; a move to another version that the same advisory still affects counts as a change and sends an email | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | reliability | Advisory details are read only for an email that is about to go out, so a day with no change makes one request | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | release/ops | Package names stay out of logs and task results; they appear only in the admin's email and in the terminal | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | reliability | An unexpected error in the check still raises, at most one Sentry event a day; lookup, network and lock failures are logged as warnings, and a failed email as an error | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | release/ops | The refresh's run summary keeps the table of version changes for the person to paste into the pull request; it lists no advisory findings | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | reliability | Introduced values: the check runs once a day at a time no other fixed-time job uses, reminds once a week while findings remain, and emails the admin when it has not succeeded for more than 3 days, again weekly while that lasts | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #814 | reliability | Introduced values: 10 s to connect and 30 s per read, at most 10 more pages of advisories per package version, no more record requests after the first unreadable one, and advisory summaries cut at 200 characters | Opus 5.5 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #816 | UX | The iPhone checks for an X bookmarks connection when Disconnect X is tapped, not when the Account page opens, since the page can stay open for days; the cost is one small request before the dialog | Fable 5.2 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #816 | UX | After Disconnect X the iPhone sets the fields the server's answer determines instead of reading the whole user again | Fable 5.2 | accepted by merge (PR #819, 2026-12-03) |
| 2026-12-03 | #817 | provider | News and World risks gleans add no model rule: every call runs on the model a Glean in the same place would use, so Glean's model exception covers them (ticked on node 202192) | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | The state-run outlets in Sentinel's feed list (RT, RT Russia, ECNS) are left out of the news sources, since a glean recommends reading (ticked on node 202192) | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | cost | Every call of a news or World risks glean writes its own cost row as its answer arrives; the most the whole glean can cost is checked against the user's limit before scoring starts, and a first step that keeps nothing makes no second call | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | privacy | The scoring step's short reasons, which paraphrase the reader's profile and intentions, are stored encrypted, as is what Loore read of a picked article on the user's own row; the pick's metadata holds no content | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | privacy | The Sentinel sign-in token is stored encrypted, sent only to the configured site over https, and never printed, logged or returned by a route; a redirect is refused rather than followed with it | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | privacy | Every entry of a news or World risks glean counts as chat for the training licence, so external content never reaches training | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | At most 20 picks per news or World risks glean, one per story or development, with old news left out | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | reliability | An expired Sentinel sign-in is said in the Glean menu and on the Account page, and a glean with nothing to read is refused before any model call with a plain sentence | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | privacy | Both new gleans are attached under the user's own entry and refused in a thread that keeps AI out; their routes check Glean's own switch and the source's tick, and Glean on with no source ticked is not offered | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | Glean picks are not references until the user saves one, and removing a saved pick makes it a pick again | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | release/ops | Everything new is behind a switch that is off by default, except the bookmark on pick cards, which is its own commit | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | provider | News and World risks replies count as Glean replies when the next reply's model is looked up, so they never switch a thread's provider by inheritance | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | A saved tweet pick becomes the source the clipper saves a tweet as, not a new source, so the references page shows it as a Tweet | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | reliability | Introduced values for the news collector: a run every 30 minutes, one at a time, 15 s and 2 MB per source, and at most 100 articles per source per run (Hacker News 300, arXiv 200) | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | Introduced values for stored articles: descriptions cut to 600 characters and titles to 300, a description under 3 words treated as a link label, the same story within 48 hours stored once, articles kept 14 days, and a date more than an hour ahead replaced by the fetch time | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | Introduced thresholds for the added sources: Hacker News stories with at least 10 points, LessWrong and EA Forum frontpage posts with at least 30 karma; arXiv is off | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | The scoring step gives each article a score from 1 to 10 with anchors at 1, 3, 5, 8 and 10, after a reason of at most 12 words (stored cut at 120 characters); a score of 5 or more goes to the second step | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | cost | Each scoring call's output is capped at 80 tokens an article plus 200, and the calls run at the model's lowest effort, with 4,000 more tokens for models that think | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | reliability | Scoring calls run 8 at a time after the first, which runs alone; the step waits at most 120 s, and a read at most 30 s | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | The second step reads up to 6,000 characters of each article and cuts every text evenly down to 1,500 before it leaves an article out; extracted text under 400 characters counts as no article | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | reliability | Introduced limits for reading article pages: 10 s per request, every fetch of a glean ended by 75 s, 2 MB a page and 512 KB a robots.txt, 3 redirects, 8 workers with 2 per site, one attempt per article a day, and bounded extraction | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | product scope | A page dated 1 to 7 days before its feed date keeps the page's date; one dated more than 7 days earlier marks old news, which is never listed | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | cost | The news list gets the same room as a tweet Glean and is cut by 5 % of its articles per try when it does not fit; the scoring calls' shared prefix ends in an explicit cache breakpoint | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-03 | #817 | reliability | Introduced values for Sentinel: two fetches a day; 30 s a read, 60 s a request, 180 s a fetch, 5 MB and one retry; a sign-in waits at most 15 minutes and polls at most every 30 s; long summaries, links and scope lists are cut, and malformed items are not stored | Opus 5.5 | accepted by merge (PR #817, 2026-12-03) |
| 2026-12-04 | #822 | UX | Glean's source switches on the Account page are buttons with the switch role rather than styled tick boxes, reached with Tab and toggled with Space or Enter | Sonnet 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #822 | product scope | The nav bar's Craft mode switch and the thread's Auto-generate switch stay as they are written, since swapping them for the new shared switch is not a mechanical change | Sonnet 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #822 | user-facing text | The locked last source's tooltip says "on" instead of "ticked" | Sonnet 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #822 | UX | The switch's keyboard focus ring: a 2 px accent outline, 3 px from the switch | Sonnet 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #821 | reliability | A hung ffmpeg install on CI gets three minutes per attempt and three attempts in all; a normal install takes well under one | Fable 5.2 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #824 | provider | Sending the hourly profile seeder's requests in slices changes nothing a provider receives: the same requests and text, the same provider and model for each user, no decryption added | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | release/ops | Outside the Glean sources experiment the iPhone app is unchanged: every new control depends on a field the server sends only inside it | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | product scope | On the iPhone, the bookmark that saves a pick to the references shows on every pick card for every Glean user, tweet picks included, as on the web | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | With one Glean source the iPhone keeps the old Glean button, aimed at that source; the source row on Home and the list beside Glean appear only with two or more | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | In a Reflect thread on the iPhone, which has no Glean group at its top, the entry's ⋯ menu lists the sources; choosing one gleans it and remembers it | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | Every choice of source on the iPhone is remembered for the user and shown at once on every screen; an answer that arrives after a later choice is dropped, so the last tap wins | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | user-facing text | On the iPhone, the cards of a news or World risks glean's prompt are tagged "Glean: News" and "Glean: World risks", not "Read news" | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | The iPhone's Account page uses the app's pill switch for each source, with the source's one-line description under it, and a refused save shows the server's words | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | product scope | A Glean source the iPhone app does not know is left out of its menus, since the app has no route for it | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | In Voice on the iPhone, a News or World risks glean with nothing new is shown, not said, as on the web; from the lock screen it also comes as a notification, "Nothing new to glean" | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | Saving or removing a pick with the bookmark makes the iPhone's References list reload | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | UX | Introduced sizes: the Home card's source row takes most of the card's bottom padding, so the card is 13 pt taller (a rendering test allows 16), and the list of sources is at least 220 pt wide | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #823 | reliability | The counts of what is waiting in each source are asked one request at a time, a failed answer keeps the last one, and no timer runs | Opus 5.5 | accepted by merge (PR #825, 2026-12-04) |
| 2026-12-04 | #827 | user-facing text | The noun in a gleaning's heading on the web follows the reply's Glean source, as on the iPhone ("articles" for News, "items" for World risks); a reply without a source counts as People ("tweets") | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #827 | user-facing text | The web's tags "Glean: News" and "Glean: World risks" name the source even when only one source is switched on, as on the iPhone | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | product scope | The iPhone's Glean switch on the Account screen is shown to the accounts inside Glean's rollout, the web's condition | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | The iPhone's Glean switch is the pill switch of the source switches, with "Glean" beside it, not an Off/On select as on the web | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | A refused save of the iPhone's Glean switch shows a line under it, and the switch keeps the saved value; the web's save of this field says nothing | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | data safety | While the Glean switch or a source switch is saving, the other waits, so that a late answer cannot undo a later change | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | user-facing text | The helper text under the iPhone's Glean switch is the web's, unchanged | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | A Voice conversation started from the Glean card follows the Glean switch while it runs, in both directions, and the lock screen is refreshed with it | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | A glean already running when Glean is turned off finishes, and the Voice screen shows "Gleaning" until it is in | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | With Glean off, a first recording does not mark its new thread as a Glean thread, and Text mode checks Glean when the entry is sent, not when the screen opened | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #828 | UX | The review's two notes left as they are: a Voice screen opened while Glean was off gets its Glean button only when Voice is opened again, and a save whose answer is lost shows as failed until the app loads the account again, as on the web | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #829 | reliability | LessWrong, whose feed is about 2.9 MB, gets a size limit of its own of 8 MB, about three times today's size; every other feed keeps the 2 MB limit | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #829 | reliability | NPR and Indian Express, which answer the deployed server with 403 but work from other addresses, stay in the feed list and keep failing visibly in the feed report instead of being removed on a guess | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #829 | reliability | After the review: a feed item's description is cut to 200,000 characters of markup before the markup is stripped, about 30 times the 6,000 characters of text kept, so that memory stays flat whatever a feed's size limit | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #831 | cost | A billed People glean whose picks cannot be saved writes its cost row at the first failed save, not at a later collect, so that a poll cap or a rerun cannot lose it; a batch result gets exactly one row | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #831 | cost | Any error after the billed call writes the cost row, not only a database error, as in the News glean | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #831 | reliability | When the cost row's own commit fails, the original error goes on, and the log names only the error's type | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #832 | release/ops | The profile poller slices its submissions with the seeder's 15 MB limit and size measure, through one shared helper, so that one setting changes all three | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #832 | reliability | The poller's slices go out between jobs, not in the middle of one; a slice refused for a full queue now holds its users for the hourly seeder with no attempt counted, and the error shows one pass later if the condition lasts | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #832 | reliability | After the soft time limit stops a slice, the rest of the pass is held for the hourly seeder, not sent | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #832 | reliability | The seeder's slices close before the request that would pass 15 MB, so every submission stays within the limit unless one request is larger by itself | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #832 | reliability | The review's notes left as they are: a seeder pass stopped by the soft time limit can leave one built request neither sent nor held until the next hourly pass rebuilds it, and a job collected after a full-queue failure is held with no attempt counted, as a refused slice is | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #833 | UX | Introduced values: on the iPhone, 10 pt between a pick's two verdict pairs (was 18) and verdict buttons 36 pt wide (was 40), so that "The article" fits one row on a 414 pt wide phone; narrower phones may still wrap | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #836 | user-facing text | The People glean's tag reads "Glean: People", like "Glean: News" and "Glean: World risks", on the web and the iPhone (Peter had asked for "People") | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #836 | product scope | A viewer with one Glean source, everyone outside the sources experiment, still sees the plain tag "Glean" | Fable 5.2 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #838 | reliability | Built without asking, after Peter asked whether a failing news source reaches Sentry: a source that keeps failing is reported to Sentry instead of only to the logs | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #838 | reliability | A failing news source is reported as a warning, not as an error: one source down does not break Loore | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #838 | release/ops | Only the scheduled news job sends these reports; a news fetch run by hand never does | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #838 | reliability | Introduced value: a news source is reported after 24 hours without a successful fetch; one that never worked counts from its first failure | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #838 | reliability | Introduced value: at most one report a day for each failing news source | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #840 | UX | On the web Account page, "Start from your tweets" keeps its dropdown: it has a "Not answered yet" state, and no answer is not a no | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #840 | UX | Introduced values: every on/off row and Glean source on the web Account page is 12 rem wide (18 rem first, narrowed after the review so that a 320 px phone does not scroll sideways), sources not indented, so that all switches stand in one column | Sonnet 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #842 | UX | On the iPhone, a refused save of External references, Public sharing or Craft mode shows a line under its switch, as the Glean switch does; the old selects failed without a word | Opus 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #842 | UX | On the iPhone, "Start from your tweets" keeps its Yes / No select, since no answer is not a no | Opus 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #842 | UX | Craft mode turned on from the iPhone's Account screen still asks nothing, as the select did; the More menu keeps its "Turn on craft mode?" dialog | Opus 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #842 | UX | Introduced value: a 14 pt inset to the right of every switch outside the Glean panel, the panel's and the selects' inner padding, so that the panel's border lines up with the other input boxes and all switches stand in one column | Opus 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-04 | #842 | data safety | The review's note left as it is: the three new switches do not wait for each other, so an answer arriving out of order can show one setting as undone while the server has it, as with the old selects | Opus 5.5 | accepted by merge (PR #835, 2026-12-04) |
| 2026-12-08 | #847 | privacy | "Draft it" for an invited person's first message runs only for an account nobody has used, and without the profile's shadow map, because the founder reads its result | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | privacy | A question the founder types goes into the reflection's prompt with its braces made plain, so that no founder text acts as a placeholder in a person's prompt | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | UX | Introduced value: an invited person's first message is at most 4,000 characters | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | reliability | Introduced value: a first message's audio with no change for 15 minutes counts as stalled and is asked for again | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | reliability | Introduced value: the letter screen's intentions run waits at most 48 hours for its batches | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | reliability | Introduced value: the founder's page waits at most 30 minutes for "Draft it" | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | reliability | Introduced value: one invitation's reading record keeps at most 2,000 events | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | UX | Speech says "Lore" for "Loore" in every speech request, live for everyone at the deploy, not behind the letters' flag; stored text and audio made earlier are unchanged | Fable 5.2 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | UX | Admin's "Email me about new signups" is Loore's switch, live at the deploy, still on by default | Fable 5.2 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | product scope | The whole letter is stored on each invitation, its opening included, and the founder can edit every part until the invitation is accepted | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | privacy | The letter screen drafts a letter only from public material, the profile prepared from public tweets and the tweets themselves, never from an account's own writing | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | cost | The letter screen drafts the letter through the Batch API | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | process | The letter pipeline was started at once, by a builder agent and a research agent, without asking first; the defaults were stated to Peter | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #847 | user-facing text | The letter prompt ends with the founder's two closing sentences in an order the builder chose, signs the letter with the name he uses on X, and starts the personal part by addressing the person by their X handle | Opus 5.5 | accepted by merge (PR #847, 2026-12-08) |
| 2026-12-08 | #853 | UX | A sign-in link asks before switching accounts only when another account is signed in; a signed-out browser, or the same account, signs in at once as before | Fable 5.2 | accepted by merge (PR #853, 2026-12-08) |
| 2026-12-08 | #853 | reliability | Introduced values: request limits per address for public pages, the sign-in routes and the rest of the site, chosen so that a normal person is not blocked; a group opening the app at the same moment on one network could meet one, and a reload works | Fable 5.2 | accepted by merge (PR #853, 2026-12-08) |
| 2026-12-08 | #853 | release/ops | Browsers keep the link-preview pictures of public pages for 5 minutes instead of an hour, and the server drops a picture with its page, so that a picture never outlasts a change to its page | Fable 5.2 | accepted by merge (PR #853, 2026-12-08) |
