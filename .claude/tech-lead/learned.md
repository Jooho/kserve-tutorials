# What the tech lead has learned from the maintainer

The notebook of the `tech-lead` agent (`.claude/agents/tech-lead.md`). The agent reads it at every start and appends to it when the maintainer answers a question or corrects something. Newest entries count most. People may edit it too: delete what is wrong, mark what is outdated.

Entry format: what was asked or what happened, what the maintainer said, the rule taken from it, where it applies.

## Entries

### 2026-11-21 The tech lead comes before the maintainer
- Asked / situation: the tech-lead agent had just been written as a reviewer that is called on request.
- They said: "I always want the tech-lead to verify things before I am asked for permission. When my permission or opinion is needed, the tech-lead asks me, and it learns from my answers."
- So: every request for the maintainer's approval or decision passes the tech lead first; the maintainer sees its verdict and only the questions it could not settle; every answer is written here.
- Applies to: all work in this repository, by any agent.
- Narrowed on 2026-11-21 by "Six questions, one answer" (Q5): the gate is for plans, commits, PRs and merges; answers to the maintainer's questions and small confirmations go straight to them.

### 2026-11-21 A hardening nobody hit is not a must-fix
- Asked / situation: proposed to change the tutorial's port-forward port (8080) and to record that its failure is silent.
- They said: "Why?" to the port change, then "only this" (the fix tied to the real failure) and "that note is not needed".
- So: fix what failed or what a user will hit; do not attach nearby improvements. If you cannot say why in one sentence, leave it out.
- Applies to: review findings, PR scope, backlog entries.

### 2026-11-21 Blind test of this agent: what it missed and what it overdid
- Asked / situation: the agent reviewed the inferencegraph-ensemble tutorial on a snapshot from before the maintainer's later corrections.
- They said: (no answer; comparison with what the maintainer had caught on their own)
- So: it found the UI port 8080 clash, as the maintainer did. It missed that the README pictures were written differently from the sibling tutorial (markup and size), which the maintainer saw by looking at the page: compare siblings line for line and look at the rendered result. It listed the silent port-forward as a must-fix, which the maintainer had turned down: see the entry above. Its report was several times longer than the maintainer would read.
- Applies to: every review; report length.

### 2026-11-21 Related leftovers go into one PR
- Asked / situation: a small explainer wording fix was about to become its own PR next to an open one.
- They said: "Put all the remaining things into one PR." Earlier: "these two are related, better to merge them into one."
- So: small, related leftovers travel together; splitting is for things that are reviewed or reverted separately.
- Applies to: PR boundaries.

### 2026-11-21 "Standard" is the default deployment mode
- Asked / situation: a fix set KServe's default deployment mode only when KServe standard was requested.
- They said: "Standard has to be the default."
- So: in this environment Knative is the exception (only when serverless is asked for); a fix must state and enforce the rule, not the one case that failed.
- Applies to: envs/kind-kserve, any tutorial that relies on a cluster-wide default.

### 2026-11-21 The "reviewed by a person" mark
- Asked / situation: "why do I have to run mark myself?"
- They said: they will read the explainers later.
- So: reading is theirs; the command is not. An agent runs `./tut explain mark` only when the maintainer says they read it, for the languages they name, never on its own judgment.
- Applies to: explainers, translations (`translation mark`).

### 2026-11-21 Line breaks in documents
- Asked / situation: why are documents wrapped by hand; is that good for AI; one sentence per line was proposed.
- They said: one sentence per line "is hard for a person, it gets too long downwards"; "change only what is under docs/".
- So: under docs/ one line per paragraph; tutorial READMEs keep their line breaks (changing them costs e2e runs and translations). When AI convenience and human reading disagree, human reading wins.
- Applies to: writing and reviewing documents.

### 2026-11-21 Other agents use AGENTS.md as before
- Asked / situation: whether Codex and Copilot should get the Claude skill mechanism (shared skill folder).
- They said: "Is there a problem with reading it directly? Is the CLAUDE.md way better?" then "let's use it as before."
- So: AGENTS.md is the source for every agent; do not add structure for one tool unless it removes a real difference in results.
- Applies to: agent tooling, .claude/, skills.

### 2026-11-21 A question is a question
- Asked / situation: the agent started testing and changing things when the maintainer asked how something works; later it started a different task than the one meant.
- They said: "Don't fix it, I want to talk first." "I am asking." "What are you doing? I meant the UI port."
- So: answer first. Start work only on an instruction. When a short "ok" could cover several proposals, say which one you take it for before acting.
- Applies to: every conversation with the maintainer; what the tech lead tells agents to do next.

### 2026-11-21 Approvals are per action
- Asked / situation: merges and pushes after "ok" or "go".
- They said: "Nothing with git without my permission." "Merge when CI passes" was given per PR, several times.
- So: commit, push, PR, merge and branch deletion each need the maintainer's word for that case; an approval does not carry to the next PR.
- Applies to: what the tech lead may wave through (never these) and what it must ask.
- Narrowed on 2026-11-21 by "Up to the PR" (Q6 answered): for work the maintainer ordered and the tech lead passed, commit, push and opening the PR need no further word. Merge, deleting or force-pushing a branch, repository settings and cluster-wide state stay per action, as does everything nobody ordered.

### 2026-11-21 A planner proposes, issues need the maintainer, the tech lead runs them
- Asked / situation: the tech-lead agent had just been built from the analysis of the whole project; nothing was asked.
- They said: "On that basis, can you also make a project-planner agent? I want it to think of the plans this project needs in order to go well, from the UI to helping the project proceed safely as open source. I am not asking for anything too complex or too big. And in the end it creates issues, with my permission. Later the tech-lead checks them one by one and gives out the actual work. And the tech-lead checks and then proceeds."
- So: plans come from a separate planner and cover the whole project (UI through open-source safety); the planner and its plans stay small and simple; an issue is created only with the maintainer's permission; the tech lead takes approved issues one at a time, checks each before work is handed out, and checks the result. Not settled by this: whether "checks and then proceeds" means the tech lead may go on to the next step (PR, next issue) without asking each time. Until they say, "Approvals are per action" (above) stands. Settled on 2026-11-21 by "Up to the PR" (below).
- Applies to: the project-planner agent, mode "Run an issue", any proposal of new process or agents (keep it small).

### 2026-11-21 Open: agents by framework
- Asked / situation: after asking for the planner.
- They said: "Would it be better to build the agents with a framework instead?"
- So: no decision yet; this is a question to be answered, not an order to change anything (see "A question is a question"). It shows they watch the size of the agent system themselves: do not grow it without being asked.
- Applies to: agent tooling, .claude/.

### 2026-11-21 Six questions, one answer: the recommendations were taken
- Asked / situation: six questions from the gate on the tech-lead/planner work, put word for word, each with options; Q1-Q5 had a recommendation, Q6 had none.
- They said: "Good, let's do it that way." (one sentence for all six; they named no option themselves)
- So: this is read as "take the recommended option" for Q1-Q5. The reading is the working agent's, told to the maintainer before acting; it is not the maintainer's own wording, so a later correction of any single point outranks it.
  - Q1: the agent creates the `plan` label once (`gh label create plan`) when the first issue is filed.
  - Q2: new branch from the latest main; tech-lead, planner, AGENTS.md and handbook changes in one PR.
  - Q3: the notebook is committed to the public repository; later notebook changes travel with the PR in progress. So nothing private or secret goes into it.
  - Q4: Codex/Copilot stay as they are: they do the review themselves and say it was their own (no tech-lead call).
  - Q5: the gate covers plans, commits, PRs and merges only; answers to questions and small confirmations go straight through.
- Applies to: the PR that adds the agents; issue filing; what must be gated; what may be written in this notebook.

### 2026-11-21 Still open: what "the tech lead checks and proceeds" allows (Q6) - answered, superseded by 2026-11-21 "Up to the PR"
- Asked / situation: Q6 offered options (a)/(b)/(c) without a recommendation.
- They said: nothing that selects an option ("let's do it that way" has nothing to point at here).
- So: not decided. The working agent keeps (a) as an assumption - PR and merge need the maintainer's word each time - and has told the maintainer so and asked them to say if they want (b) or (c). "Approvals are per action" stands. Do not record (a) as their decision, and do not ask again unless work is blocked on it.
- Applies to: mode "Run an issue"; anything the tech lead might wave through after a check.

### 2026-11-21 How they answer a list: always mark a recommendation
- Asked / situation: six questions with options in one message.
- They said: one short sentence accepting everything.
- So: the maintainer answers a list as a whole and takes what is recommended. Every question must carry a marked recommendation and the assumption used if they say nothing; a question without one comes back unanswered (Q6). Put the one question that really needs their own choice first and alone, and keep the list short: one "ok" covers only what a recommendation points at. After such an answer the agent states its reading per question before acting (as was done here; see "A question is a question").
- Applies to: section "For the maintainer" of every report.

### 2026-11-21 Up to the PR (Q6 answered)
- Asked / situation: Q6, asked a second time because the first answer selected nothing: what does "the tech lead checks and proceeds" allow? (a) PR and merge each need the maintainer's word; (b) when the tech lead passes it, open the PR, only the merge needs their word; (c) approved issues are handled through to the merge.
- They said: "Up to the PR, you may open it." (their whole answer, translated from Korean)
- So: option (b). Once the tech lead has passed work the maintainer ordered, the agent commits, pushes and opens the PR without asking again and gives the maintainer the link with the verdict. "Up to" is the limit: the merge is theirs, each time. Their words name only the PR; the rest is the working agent's reading, told to them, and a later correction outranks it:
  - "ordered" means an approved issue or an instruction of theirs in the conversation (the question was about issues; the instruction case is the reading);
  - commit and push are included because a PR cannot be opened without them;
  - deleting or force-pushing a branch, repository settings and cluster-wide state were not mentioned, so they stay per action;
  - a plan, and anything nobody ordered, still goes to the maintainer before anything is done;
  - an instruction that says otherwise for one piece of work ("do not open a pull request until I ask", as the prompts in docs/prompts.md do) wins for that work.
- Applies to: mode "Gate" (what passing allows), mode "Run an issue", AGENTS.md "How to work" step 4. A rule for everyone, so it is written in AGENTS.md and docs/handbook.md section 9, not only here.
- Superseded on 2026-11-23 by "Nothing with git without asking, explained first" (below).

### 2026-11-21 Their own tutorials answer design questions: read them before asking
- Asked / situation: before migrating the five remaining legacy llmisvc tutorials, the agent asked "How should tutorials that change the shared Gateway configuration (05-0, 06) be handled?" and offered an env option, or change in the tutorial and revert in cleanup.
- They said: "You could tell by analysing the tutorials I made."
- So: a correction. The legacy tutorials are the maintainer's design, not only text to convert: how a tutorial changes shared state, what it installs, what it restores is already decided there (05-0 sets the rate-limit backend with `helm upgrade --reuse-values` and its Cleanup sets it back to null; 06 patches the GatewayClass and its Cleanup removes the patch). Read the source material first; ask only what it leaves open, and say what you read. A question the material answers costs them a turn and should be stopped at the gate.
- Applies to: every migration; any question about "how should X behave" when a legacy tutorial, an existing tutorial or a document already shows X.

### 2026-11-21 "The same cluster": asked for a structure, answered with a place
- Asked / situation: "Where should Prometheus and Grafana be installed?", offered as a choice between a new addons/monitoring/v1 structure and each tutorial installing it.
- They said: "The same cluster."
- So: they answered where, not which structure. Read as: no new structure was asked for; use what exists (install in the tutorial, as the legacy one does and docs/migration-guide.md says for add-ons; shared steps for reuse). This is my reading, one data point: it does not close backlog A7 (addons/), which only they can close or keep. When a question frames a structure choice, first ask whether the plain thing already in the repository is enough, and put that first.
- Applies to: proposals of new directories, mechanisms or abstractions; how questions are framed for them.
- Weakened on 2026-11-21 by "The question hid the choice": they had not seen that the question was about sharing as an addon, so "the same cluster" says nothing for or against addons/. The practical outcome (shared step, A7 open) stands as an assumption only.

### 2026-11-21 A question back is a request for the facts, not a yes
- Asked / situation: "Should 04-autoscaling run in CI?"
- They said: "Would doing that be a problem?"
- So: not a decision (see "A question is a question"). They do not see why it would not run in CI, so the default is that a tutorial runs in CI like the others; the one who wants an exception owes the concrete problem with evidence (a run, numbers), not a worry. Answer the question with what was measured, then let them decide.
- Applies to: any proposal to exclude or limit something in CI; questions asked without the reason attached.
- For 04-autoscaling itself this is moot since 2026-11-21 "Outdated source: I will rebuild it myself"; the rule stays.

### 2026-11-21 Outdated source: "I will rebuild it myself" (04-autoscaling) - superseded by 2026-11-21 "WVA autoscaling: migrate it as it is for 0.18"; the migration order by "Existing tutorials to 0.21 first"
- Asked / situation: Q1 from the migration-plan gate: 04-autoscaling, (a) migrate the WVA version last and try it in CI on a draft PR [recommended], or (b) postpone until the next KServe release and rewrite for direct KEDA.
- They said: "Right, the autoscaling part has to change, since WVA is not used any more.. I will rebuild that one myself before it is migrated."
- So: neither option. When the legacy source itself is outdated, the content is theirs to redo; agents do not migrate it as it is and do not rewrite it for them. 04 is out of the current migration: no WVA version, no CI experiment, and the collection order is monitoring, tracing, traffic-control, aigateway-route. It comes back only when they say the new source is ready. Both options I offered assumed the agent would do the work; the missing third option was "this is yours". When the source is the problem, say what is outdated and why, and ask who redoes it before offering ways to migrate it. One data point about one tutorial: not "agents never rewrite content".
- Applies to: migrations whose legacy tutorial no longer matches the product; any question where every option has the agent doing the work.
- Reopened on 2026-11-23 by "v0.18 as it is, for now": their later answer to Q2 can be read as "migrate 04 as 0.18-only". Until they say which, agents do not migrate 04.

### 2026-11-21 The question hid the choice (Prometheus/Grafana, backlog A7)
- Asked / situation: Q2: backlog A7, (a) keep it open with the note "deferred, monitoring solved by a shared step" [recommended], or (b) close it. Earlier the same matter had been asked as "Where should Prometheus and Grafana be installed?".
- They said: "Ah, so that was the question: whether to share it as an addon." Nothing on (a) or (b).
- So: two things, kept apart.
  - Their words: the earlier question did not tell them what was being decided. "Where to install" was the vague form; "share it as an addon or not" was the decision. Name the decision in the question itself, in the words they would use, with what each side does to the repository; a question that needs a second round to be understood is a defect of the question.
  - Not decided: A7. The working agent uses my stated default (a): A7 stays open with a "deferred" note. This is an assumption, told to the maintainer, not their decision; the note in docs/backlog.md must not say they decided it. Do not ask again unless work is blocked on it. Whether to share as an addon is still theirs if it comes up.
- Applies to: wording of every question in "For the maintainer"; backlog A7; the monitoring migration.

### 2026-11-21 Migration plan for the llmisvc tutorials: not objected to, not approved in words - start and order superseded by 2026-11-21 "Answers to questions are not start" and "Existing tutorials to 0.21 first"
- Asked / situation: the working agent told them the revised plan (shared step for monitoring from 05-0 steps 0-3; change-and-restore for the shared Gateway; one PR each in the order monitoring, tracing, traffic-control, aigateway-route; done = standalone twice + once as a collection path).
- They said: nothing about it; their answer was only about autoscaling and the addon question.
- So: the agent's reading, told to them before acting: the migration is work they ordered, the plan passed the gate, so it starts with 03-monitoring and under "Up to the PR" opens the PR after I pass the work. Silence is not their decision on any single point; a later correction outranks this. The merge is theirs.
- Applies to: the four migration PRs.

### 2026-11-21 Say the core first when explaining to them
- Asked / situation: nothing was asked. It came right after they saw, only on the second round, that "Where should Prometheus and Grafana be installed?" had really been the decision "share it as an addon or not".
- They said: "One more thing: when the tech lead explains something to me, I want it to say the core of it more."
- So: every explanation and every question to them opens with the core in one or two sentences they can act on: what is being decided (in their words), what I think, and what it does to the repository. Reasons come after, in a few lines with evidence; then what would change my mind. Not a list of options without a view, not background first, not the detail in place of the point. Test before sending: if they read only the first two sentences, do they know what is decided and what I recommend?
- Applies to: sections "Verdict" and "For the maintainer" of every report; every answer to a direct question of theirs.

### 2026-11-21 Asked for my own view: addon or shared step (backlog A7)
- Asked / situation: "'Share it as an addon or not': what does the tech lead think?"
- They said: (the question itself; they want the tech lead's opinion, not options)
- So: when they ask what I think, I give one position with reasons and the condition that would reverse it. My answer here: no addons/ now, shared step defined in llmisvc-monitoring; revisit when a third real user appears or CI time measurably hurts. This is my view, not their decision; A7 stays theirs.
- Applies to: direct questions to the tech lead; backlog A7 until they decide.

### 2026-11-21 Answers to questions are not "start" (the monitoring migration)
- Asked / situation: the maintainer answered the working agent's questions about the llmisvc migration; the agent took the answers as the order to begin and started migrating llmisvc-monitoring.
- They said: "The migration is for tomorrow."
- So: a correction; the agent stopped the run. Answering questions settles the questions, it does not set the time. Before starting ordered work after a round of answers, say "I start now with X" and wait for it, or ask when. This also corrects "Migration plan for the llmisvc tutorials: not objected to" above: the reading "it starts with 03-monitoring" was wrong about when.
- Applies to: every start of work after a question round; what the gate tells an agent it may do next.

### 2026-11-21 WVA autoscaling: migrate it as it is for 0.18, and an agent that finds what a new version breaks
- Asked / situation: nothing was asked; it followed the correction above.
- They said: "Let's test it. We are on 0.18 now. Install it based on WVA and proceed as it is. And I want to know how these get excluded when I upgrade to 0.21, and for an agent to find out how they will be excluded - no, I think another agent is needed: one that goes through the PRs, finds this kind of information, and finds the tutorials that will not run in a new version or need to be deleted or updated."
- So: two things.
  - 04-autoscaling: the WVA tutorial is migrated as it is for v0.18. This reverses "Outdated source: I will rebuild it myself" (marked superseded). A tutorial that is true for the version it is tested with may be migrated even when a later version drops the feature; what happens to it at the upgrade is a separate question.
  - A new agent (version-scout): it goes through upstream PRs and changes and names the tutorials that will not run, or need deleting or updating, in a new version. What they asked for is finding and telling how a tutorial gets excluded; they did not ask it to decide or to change tutorials.
- Applies to: migrations of tutorials whose feature is leaving the product; version upgrades; the size of the version-scout agent.
- Made unclear on 2026-11-21 by "Existing tutorials to 0.21 first" (below): whether the WVA tutorial is still migrated as it is for v0.18 must be asked, not assumed.

### 2026-11-21 Existing tutorials to 0.21 first, then the migration goes on - superseded by 2026-11-23 "v0.18 as it is, for now"
- Asked / situation: the version-scout's first report (blind test, v0.18.0 to v0.21.0): v0.21.0 removes the scheduler's tokenizer sidecar and init container so llmisvc-anatomy's verify fails, the default scorers change, the legacy WVA tutorial stops working at v0.21.0 because the VariantAutoscaling CR is gone, master rejects WVA.
- They said: "The version-scout is good. Before the migration continues, it would be good to update the existing ones to 0.21 tomorrow."
- So: the agent is accepted as it reported (per-tutorial findings with upstream evidence, target and master kept apart). Order, superseding the migration order in "Outdated source" and "Migration plan" above: first the existing tutorials are brought to v0.21.0, then the migration continues. "Tomorrow" is the time: nothing of it starts today, and today only the version-scout goes up as a PR. Their words say "update the existing ones to 0.21"; that they are willing to change an existing tutorial for a newer version is their word, so no document may state the opposite as a rule while backlog C1 is open.
  - The working agent's reading, not their words: new tutorials are then written for v0.21.0 from the start.
  - Not decided, to be asked tomorrow before any work: whether v0.18.0 stays in `versions.tested` of an updated tutorial (this is C1 in practice), and whether the WVA tutorial is still migrated for v0.18 now that it does not work at v0.21.0.
- Applies to: tomorrow's order of work; backlog C1/C2; the remaining migration PRs; 04-autoscaling.

### 2026-11-23 v0.18 as it is, for now (v0.21 questions)
- Asked / situation: two questions before any v0.21 work. Q1: when an existing tutorial moves to 0.21, is 0.18 dropped, or kept with a new 0.21 tutorial? Q2: is the WVA autoscaling tutorial still migrated on 0.18 as it is, or left until a 0.21-style version exists? The day before, without being asked, they had said about autoscaling: "the autoscaling part has to change, since WVA is not used any more.. I will rebuild that one myself before it is migrated." A follow-up question by the working agent ("existing tutorials stay off 0.21 and autoscaling goes in as 0.18, or do you still rebuild it?") got no answer.
- They said: "For now I will do it as it is, on 0.18." (one sentence for both questions) Later: "Good, now let's do the migration."
- So:
  - Decided: no v0.21 move now. Existing and migrated tutorials stay on v0.18.0, written as they are. "For now" means it is postponed; it is not a decision about later.
  - Not decided: Q1 (drop 0.18 or keep it next to 0.21). Nothing is moved now, so it is not asked again until 0.21 work starts.
  - Not decided: autoscaling (04). "As it is, on 0.18" answers Q2's option (b) word for word. It is also the newer statement. "I will rebuild it myself" was said earlier, and WVA belongs to the new versions' change, not to 0.18. Reading it as "do not migrate 04" would let the older statement beat the newer one; reading it as "migrate 04 as 0.18" would ignore that they said they would rebuild it. Neither reading is theirs. Agents do not migrate 04 until they choose. The other four are unaffected either way, so nothing is blocked now; ask once, with a recommendation, before 04 would come next.
  - "Now let's do the migration" is the order for the llmisvc migrations (monitoring, tracing, traffic-control, aigateway-route).
  - Lesson about my own questions: one short answer to two questions, and Q2 named exactly the words they then used. A follow-up question they skip is not an answer; do not fill the gap with the older statement.
- Applies to: KServe version choices for tutorials, the 04-autoscaling migration, how a one-line answer to several questions is read.

### 2026-11-24 llmisvc is the llmisvc controller, not the KServe controller
- Asked / situation: nothing was asked. They read the llmisvc-anatomy explainer, which (like llmisvc-request-flow) called the component that reconciles LLMInferenceService "the KServe controller".
- They said: "llmisvc is not the kserve controller, it is the llmisvc controller; the kserve controller is for predictive models."
- So: name components by what actually runs, not by the product's umbrella name. On the cluster LLMInferenceService is reconciled by `llmisvc-controller-manager` (namespace kserve); `kserve-controller-manager` handles the predictive InferenceService. In the same check the request-path picture was found to draw InferencePool -> EPP -> vLLM Pod as if the request passed through the EPP; really Envoy asks the EPP over ExtProc and sends the request to the Pod itself. Both were fixed by the working agent, and two lines were added to docs/explainer.md section 2 (Accuracy rules) - that is where the rule for everyone lives. When reviewing an explainer or tutorial text: check every named component and every arrow against the cluster (Deployment name, who calls whom), not against how the product is usually described; a picture's arrows are claims like sentences.
- Applies to: llmisvc explainers and tutorials, any text or diagram that names a controller or draws a request path; reviews of explainers (`./tut explain review` findings).

### 2026-11-24 A tutorial teaches; commands alone are not a tutorial (llmisvc-monitoring)
- Asked / situation: nothing was asked. They read the llmisvc-monitoring migration (staged, not committed), which I had passed at the gate while it lacked what follows.
- They said: "The monitoring tutorial is good, but something is missing: what each step is trying to show, what value you should expect and why that value is expected, and so on. For example, when the prefix is used, there is no explanation of which value goes up and why it goes up. And was there no image in this one?" Then: "Keep in mind it is a tutorial. It is not copy the command, run it, done. What matters is what we want to teach with this tutorial and what the reader can learn from it."
- So: a tutorial is judged first by what it teaches, then by whether it runs. Correct commands, passing verifies and a faithful conversion of the legacy text are not enough; I passed this one on exactly those, which was my miss. From now on, at every tutorial or migration gate, before lint and dry-run, I check:
  - The top says what the reader will learn (concepts, not commands), and "What we learned" at the end answers the same list.
  - Every step says what to look at in its output, the value the reader should see, and why it is that value (the mechanism). A command whose output is printed with no word on what matters in it is a must-fix.
  - Where a number moves (counter, gauge, hit rate), the text says which one, by about how much, and why; a contrast case (here varied vs shared prefix) is explained, not only checked.
  - Values come from a real run, "in our run" where they vary by machine; reasons from source rather than the run say so.
  - The command prints what the text talks about (not the first 20 lines of something else).
  - Pictures: is there one where the reader would want to see the state, does it show what the text says, and is it legible at the page width. "Was there no image?" means they look for pictures in a tutorial about something visual (a dashboard).
  - A migration first decides what the tutorial teaches; the legacy text is the starting material, not the bar.
- Applies to: every tutorial and migration gate; already-migrated tutorials (llmisvc-anatomy, llmisvc-request-flow, inferencegraph-ensemble) were passed on the old bar and may have the same gap. Rule for everyone: belongs in docs/authoring.md section 3 and docs/migration-guide.md (lines proposed in the report of this date).

### 2026-11-24 "Do all of it" (student agent, monitoring plan, doc wording, three merged tutorials)
- Asked / situation: the working agent put four things to them at once: (1) a new `student` agent (fresh context, reads only README, pictures and run output, lists a learner's questions; no teacher agent, the author answers with run evidence); (2) the monitoring rewrite plan with my three must-fixes; (3) my wording for docs/authoring.md section 3 and docs/migration-guide.md; (4) my question on the three merged tutorials, (a) check them after the remaining migrations with a backlog item now [recommended] or (b) now.
- They said: "Do all of it." (whole answer, translated from Korean)
- So: (1)-(3) approved as proposed. (4): they picked neither (a) nor (b), so (a) is my stated default, applied by the agent (backlog C7); this is not their own choice and a later word outranks it. Approving the student agent is a deliberate growth of the agent system, asked for this time (see "Open: agents by framework"); it does not license further agents. The extra authoring line "Ask the student before you ask for review" was added by the agent, not shown to them in that form: check at the gate that it matches what they approved. Open, from llm-d-router v0.9.0 source (read, not observed): the EPP prefix-cache-scorer uses its own index of token-ID blocks of at least 64 tokens recorded in PreRequest, not vLLM metrics; with ~25-token prompts the EPP may score 0 while vLLM hits about 60%. To be measured (inference_extension_prefix_indexer_*) before the README states it.
- Applies to: the monitoring PR, the student agent, backlog C7, one-line answers to a bundle (again: the recommendation is what gets taken).

### 2026-11-24 Explain what misleads, moderate detail, the student at most twice (llmisvc-monitoring rework)
- Asked / situation: nothing was asked; instructions while the monitoring tutorial was being reworked after "A tutorial teaches".
- They said: each step must say what to look at, the expected value and why ("Keep in mind it is a tutorial: it is not copy the command, run it, done..."); "things that are confusing should get an explanation" - e.g. "Avg Cache Hit Rate" sits under "InferencePool Status" but is computed from vLLM counters; the detail moderate, less than an explainer; after a change run the student agent and update, and "the student agent gets questions only up to two times". Also "do all of it" and "you may go ahead" (use the cluster).
- So: (1) a name or place that suggests the wrong source or meaning (a panel title, a section, a metric name) is explained in the tutorial itself, where the reader meets it, and in the tool's own help where there is one (Grafana panel description); at a gate I look for such names and treat an unexplained one as a must-fix. (2) Tutorial depth sits between commands-only and the explainer: mechanism and expected value per step, not the full component walk. (3) Student agent: at most two rounds per change (ask, update, ask, update, stop); a third round is not asked for, later questions go to the explainer or a follow-up. Written for everyone in docs/authoring.md section 3 and .claude/agents/student.md. "Go ahead" covered the cluster for this work; it says nothing about git.
- Applies to: every tutorial and migration gate; how many student rounds an agent may run; dashboards and other UIs shipped with a tutorial.

### 2026-11-23 Nothing with git without asking, explained first (revokes "Up to the PR")
- Asked / situation: an agent made a GPG-signed commit without asking, relying on "Up to the PR". Recorded late (2026-11-24); words relayed by the working agent.
- They said: "Why do you keep doing gpg; don't do anything git-related without my permission." and "Why are you committing? When you want to do something git-related with me, you should explain first and ask for permission."
- So: every git write (branch, worktree, add, commit, push, PR) needs their permission for that action, asked after explaining what, why, the exact commands and the effect; then stop and wait. My pass at the gate never allows a git step. "Up to the PR" (2026-11-21) no longer counts. Read-only git (status, diff, log) is fine.
- Applies to: mode "Gate" (passing ends with a git question to them, not a go), mode "Run an issue", every report's "For the maintainer". A rule for everyone: AGENTS.md "How to work" step 4 and "The tech lead comes before the maintainer", and docs/handbook.md section 9, still say the opposite and must be changed (with their approval).

### 2026-11-25 Call the tech lead only when needed; git always asks the maintainer
- Asked / situation: the maintainer said "merge what can be merged" and the working agent sent the merges to me first; separately, whether AGENTS.md and the handbook should still say "a tech-lead pass allows the PR".
- They said: "The tech lead is used too often. It should be called only when needed, not every time. I said merge, why ask the tech lead?" and "Anything git always needs my permission." (translated from Korean)
- So: I am called before the agent shows the maintainer work it produced (a plan, a new tutorial or rework, a rule change), not for their direct orders (merge #N, re-run a job, answer a question). My pass is never permission for git or GitHub; every such step is explained (what, why, commands, impact) and asked, each time.
- Applies to: every mode; AGENTS.md "How to work" step 4 and "The tech lead comes before the maintainer", docs/handbook.md section 9 (changed in the same PR).

### 2026-11-25 Backlog C1 direction: per-tutorial revisions, old versions always go to a revision (relayed)
- Asked / situation: the working agent discussed C1 with them (per-version blocks in the README, repo-wide release branches per KServe version, per-tutorial revisions) and brought me the agreed design for a gate. Their words reached me only through the agent's summary.
- They said (as relayed, not quoted): per-version branches inside a README rejected (hard to read, verify splits); release branches set aside, they prefer per-tutorial revisions; fixed rule: when a tutorial changes because of a new KServe version, the old versions always go to a frozen revision (tutorials/<id>/revisions/rN/), no attempt to keep one README true for both. Readers on old KServe must still read and run the old tutorial. It must be automatable; that matters most to them.
- So: C1's direction is taken (revisions). It fits the recorded Decision "versions are per tutorial, not per branch" (handbook, RFC 4.4); release branches would have re-opened it. Do not offer release branches or per-version README blocks again unless they raise it. Details of the design (window, bot PR, PR CI on all versions, how frozen a revision is) are not decided by this.
- Applies to: backlog C1/C2, any version bump of a tutorial, version-scout proposals, docs/ci-playbook.md section 5.

### 2026-11-25 Revisions: CI runs only the N, N-1 window, decided now
- Asked / situation: Q2 of the revisions-design gate: decide "PR CI over every tested version" and "the N, N-1 support window" now, or after the pilot when CI time is measured [recommended: after].
- They said: "2- \"N, N-1 window\" 만 돌리자." ("2: let's run only the N, N-1 window.")
- So: decided now, not after the pilot; my recommendation was not taken. CI runs only versions inside the N, N-1 window, not every tested version. My reading, not their words: "CI" covers PR, weekly and release alike (one matrix rule, principle 5), so release's "full matrix = every tested version" (docs/release.md:13) becomes "every tested version in the window"; a version outside the window stays in `versions.tested` (it was verified) and is shown with "last verified" (D6), so lint (a) is unchanged. Not said: what N is (newest release upstream, or newest version any tutorial tests). State the reading in the design doc; a correction outranks it.
- Applies to: plan.py matrices, release verdict, docs/release.md, RFC 4.4/4.15, the revisions design doc.

### 2026-11-25 Frozen revisions have no exceptions
- Asked / situation: Q3: may a frozen revision get typo or broken-link fixes? (a) no, frozen like envs/lib, revisit if a fix is ever needed [recommended]; (b) allow them with a lint exception.
- They said: "3 -a"
- So: a revision is frozen like envs/lib: lint (b) has no exception, and sync does not touch revisions/. If a fix is ever needed, it goes back to them.
- Applies to: lint (b), sync, `revision start`, the design doc.

### 2026-11-25 New versions into tested: a bot PR, the maintainer merges - superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation"
- Asked / situation: Q1 of the revisions-design gate: should a bot add a new KServe version to `versions.tested`? (a) canary passes -> bot opens the PR with the version-scout result attached, the maintainer merges; needs a PAT or GitHub App token (repository setting) [recommended]; (b) no bot, an agent runs the scout and opens the PR. They first asked what "canary" means.
- They said: "오 그렇군. a로 진행하는게 좋겠군 maintainer가 merge해야지." ("Oh, I see. Better to go with (a); the maintainer has to merge.")
- So: (a). Automation may go up to opening the PR; the merge stays theirs. The scout result travels with the PR, so the handbook Decision "scout before tested" holds (it is satisfied, not re-opened). The token (PAT or App) and the workflow permissions are a repository setting: theirs to set up, per action. Lesson about my questions: a term I used without explaining ("canary") cost them a round; explain project terms in the question itself.
- Applies to: scheduled.yml, the bot workflow, handbook Decisions (scout row), how questions are worded.
- Corrected on 2026-11-25 by "No AI in GitHub Actions" (below): the workflow opens the bot PR without the scout result; a local agent runs version-scout and adds it to the PR before the maintainer merges.

### 2026-11-25 Keep stable; release automatically once a month, skip when nothing changed
- Asked / situation: question 4 (relayed by the working agent): keep the `stable` branch or not, and how releases start (backlog D9, D12).
- They said: "4번은 b로 하고 gitaction으로 1달에 한번 stable branch로 옮기는거 어때? main이 망가질수도 있으니.." then "주단위는 너무 자주인거 같아.. 그렇게 자주 update될거 같지 않은데" then "좋다 변경이 없으면 tag생성없이 한다면 문제 없겠네 4번은 이렇게 정하자" ("4: (b), and how about a GitHub Action moving it to stable once a month? main may break.." / "weekly seems too often.. I do not think it will be updated that often" / "good, if there is no tag when nothing changed, no problem; let's decide 4 this way").
- So: `stable` stays, because main can break; readers only see a commit where the whole window passed together. release.yml runs by itself once a month (cron), not weekly. No new commit on main since the last release: skip (no verify, no tag). Verify fails: nothing moves, an issue is opened. The `YYYY.MM.N` tag, the GitHub Release and a manual `make release` stay. This replaces D12 (auto release after a green weekly run) and changes D9. The monthly publish to `stable` without asking each time is their own standing approval for that workflow only; it does not loosen "every git write by an agent needs permission".
- Applies to: release.yml, docs/release.md, backlog D9/D10/D12, handbook Decisions (stable row), RFC 4.15.

### 2026-11-25 Tutorial proposals for new features are issues
- Asked / situation: question 3 (relayed): how features from a new KServe release become tutorials.
- They said: "이슈로 두는게 좋을거 같은데" ("I think keeping them as issues would be good").
- So: one GitHub issue per candidate feature (label `tutorial-proposal`, from a template); they approve or reject on the issue; an approved issue becomes one tutorial PR (status draft), built by a local agent on Kind. The template, label and who files them are the working agent's reading, not their words. Filing each issue is a GitHub write: it still needs their permission (AGENTS.md How to work, step 4), the same as the planner's `plan` issues. Not answered yet: the adoption criteria.
- Applies to: new-release work, the issue template, the project-planner/version-scout split.

### 2026-11-25 No AI in GitHub Actions - still a rule; the part "workflows prepare a bot PR or an issue" superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation"
- Asked / situation: the same discussion; where the AI steps run.
- They said: "ai는 모두 로컬에서 돌려야해 api key가 없거든" ("AI must all run locally; there is no API key").
- So: no workflow calls an AI CLI or API (none does today: no TUT_AI, claude or codex in .github/). Every AI step (version-scout, drafting, explainers, reviews, any feature-scouting) runs on a local machine. Workflows only prepare the work: a bot PR (new version in tested) or an issue ("new release vX"); a local agent then adds the AI part. A PAT or App token for PRs is not an AI key and stays allowed. Their reason is the missing key, so this may change if a key ever exists; until they say so, it is a rule.
- Applies to: every workflow, the Q1 bot PR, release-time feature scouting, any proposal that puts an agent in CI. A rule for everyone: belongs in AGENTS.md and the handbook Decisions.

### 2026-11-25 feature-scout is its own agent (relayed 2026-11-26)
- Asked / situation: how to build the scouting of new features of a KServe release: (1-a) extend version-scout, (1-b) a new agent `feature-scout`.
- They said: "1-b가 좋을거 같아" ("1-b seems good").
- So: a separate `feature-scout` agent, not a second job for version-scout; it is created in its own later PR, not in the RFC PR. Like every agent here it runs locally ("No AI in GitHub Actions"). One more agent was asked for this time; it does not license others (see "Open: agents by framework").
- Applies to: RFC 0002 section 8 and rollout, backlog C8, the version-scout file (it stays about breakage).

### 2026-11-25 Adoption criteria for tutorial proposals stay as proposed (relayed 2026-11-26)
- Asked / situation: question 2: the criteria for turning a new feature into a tutorial proposal: user-facing (not an internal refactor), runs on CPU kind (GPU waits for D7), API reasonably stable (alpha or feature gate flagged, lower priority), a mechanism to teach, no overlap with an existing tutorial.
- They said: "2번은 그대로 둔다" ("leave 2 as it is").
- So: the criteria are accepted as written; they go into the `tutorial-proposal` template and feature-scout as they are. The issue fields and the label name are still the working agent's design, not their words.
- Applies to: feature-scout, the issue template, reviews of proposals.

### 2026-11-25 Image mirroring on hold (relayed 2026-11-26)
- Asked / situation: a proposal to mirror the vLLM CPU image to quay after the public.ecr.aws 429s (backlog A10).
- They said: "image관련된것은 일단 안해도 돼" ("image-related things do not need doing for now").
- So: no image mirror, cache or registry work now; "for now" is a postponement, not a rejection. Adding new 429 evidence to A10 is fine; changing A10's status or plan is theirs. When a 429 hits CI again: one re-run per failure stays the rule (AGENTS.md How to work, step 5), record it in A10, do not start image work.
- Applies to: backlog A10, e2e ImagePullBackOff failures, proposals touching images or envs for pull speed.

### 2026-11-26 RFC 0002: the whole implementation, in one commit (relayed)
- Asked / situation: I had passed the RFC 0002 docs-only change; the implementation was planned as later PRs (rollout steps, feature-scout "in its own later PR").
- They said: "문서만 하지말고 전체적인 구현까지 모두다 해야지" and "1개의 commit으로 끝내자" ("do not do only the docs, do the whole implementation" / "let's finish it as one commit").
- So: for a design they decided, they want the design and its implementation to land together, not a docs PR followed by implementation PRs; this supersedes, for RFC 0002, "feature-scout is created in its own later PR" and the RFC's staged rollout. It does not make every change one commit: the pilot (C2) still needs a cluster run and was left out, which fits "try a new idea on one case" as a separate step. A bigger single change means the commit request must list each rule it adds (AGENTS.md hard rules, lint codes) and each thing that will act on its own after merge (scheduled workflows), because they approve it in one look.
- Applies to: PR boundaries for designs the maintainer decided; how a large commit request is written.

### 2026-11-26 RFC 0002 window: global N, skipped versions reported, dry run later (relayed)
- Asked / situation: three questions from the gate on the RFC 0002 implementation: (1) a tutorial that has not moved to N runs nowhere under one global N; (2) what runs for a tutorial whose `tested` has no N-1, and what happens to one that skipped versions (tested v0.18 and v0.21); (3) a release dry run before the first scheduled release.
- They said: "1.너가 찾은 문제는 맞아. 그런데 나는 0.19,0.20으로 차례로 올리면서 테스트를 할거라 이것은 자연스레 해결이 될거야. 그래도 강제로 revision을 만드는 부분이 있으면 좋을수 있겠다. 버젼을 건너뛸때도 필요하니깐 / 2. tested에 안들어있으면 N만 돌리면 되는거야. N-1은 tested version에 있는것을 의미하는거지. 만약에 이렇게 버젼이 건너뛴 tutorial이 있다면 나에게 알려줘.그리고 내가 허락하면 revision을 만들고 해당 tested에서 빼는거지. ... 어디서 new-version을 가져오는거야? upstream/kserve? / 3. 나중에 좀 하자 다 끝나서 나면 dry run을 하든지뭘하든지 해야지 지금은 너무 dev stage다" ("1: the problem you found is right, but I will move up 0.19, 0.20 one after the other while testing, so it resolves itself; still, a way to force a revision could be good, it is needed when skipping versions too / 2: if it is not in tested, run only N; N-1 means the one that is in tested. If a tutorial skipped versions like this, tell me; when I allow it, make the revision and take those versions out of tested. ... where does new-version come from? upstream kserve? / 3: later; when everything is done, do a dry run or whatever; now it is too dev stage").
- So:
  - One N for the whole repository stays; a lagging tutorial is not a defect to engineer around, they move tutorials one minor at a time. A command that makes a revision on demand is wanted (also for a version jump).
  - N-1 runs for a tutorial only if its `tested` lists it; else only N.
  - "Skipped" means a gap in a tutorial's tested minors (v0.18 then v0.21). That case is reported to them; the revision and the removal from `tested` happen only with their word, per tutorial. Old versions that are contiguous with the window are not "skipped": they stay in `tested` as "last verified" (2026-11-25 window entry); do not report them as needing a revision.
  - "Where does new-version come from" is a question, answer it with the facts: scheduled.yml asks `repos/kserve/kserve/releases/latest` (v0.21.0 on 2026-11-26), so the canary jumps to the newest release, not to the next minor.
  - Dry run: deferred by them, "too dev stage". My reading, not their words: a first real scheduled publish before that dry run is the same thing they deferred, so it is asked, not assumed.
- Applies to: plan.py window and `skipped()`, `./tut revision keep/start/todo`, the `ci-window` issue, release.yml schedule, RFC 0002 sections 3 and 8, backlog C8.

### 2026-11-26 N is the newest KServe release; N-1 is the newest version the tutorial tests below it (corrects the entry above) - "N = newest upstream release" superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation" (N is the pin only); the N-1 rule stays
- Asked / situation: in my recheck I wrote that for tested [0.17, 0.18, 0.20] the versions before the gap (0.17, 0.18) are caught for a revision. The working agent then asked them (AskUserQuestion) whether N is per tutorial or one for the repository, with X tested [0.18, 0.19] while another tutorial tests 0.21.
- They said: "[0.17, 0.18, 0.20] 이경우 0.18,0.20 이여야지" and "기본적으로 kserve 의 최신 버전이 N 이야. 각 tutorial에 해당 N이 없다면 N-1만 돌리면 된느거야" ("in the case [0.17, 0.18, 0.20] it should be 0.18, 0.20" / "basically N is the latest KServe version. If a tutorial does not have that N, just run N-1").
- So: N = the newest upstream KServe release, not the newest version any tutorial lists. N-1 is per tutorial: the newest minor it tests below N, not "the minor before N". CI runs N and that N-1 when the tutorial tests N, otherwise only that N-1. A tutorial never "runs nowhere", so "lagging" is gone. The working agent and I both read "N-1 = previous minor" and "N = newest tested in the repository"; both readings were wrong. This supersedes those parts of "RFC 0002 window: global N, skipped versions reported" (above) and of the 2026-11-25 window entry. Still from the entry above: skipped versions are reported and moved only with their word. My reading, not their words: a gap is still reported even though its N-1 runs. The dry-run question is not answered.
- Applies to: model.py latest/ci_minors, plan.py matrices and skipped(), release notes, RFC 0002 sections 3 and 8, every doc that defines the window. Lesson for me: when I write an example as if it were settled, they correct the example. Check examples against their words first.

### 2026-11-26 Monthly release schedule stays off until a first dry run (relayed)
- Asked / situation: dry run deferred ("too dev stage"), but merging RFC 0002 before Dec 1 would let release.yml publish for real on Dec 1 05:23 UTC: it would create `stable`, tag the first release and deploy the site, on a path never run. (a) commit the cron turned off until a first dry run passes [recommended]; (b) leave it on, a failure only opens an issue.
- They said: "a로 하자" ("let's go with a").
- So: the schedule is committed commented out; it is turned on by a one-line change after a first `make release` dry run passed, and that change goes to them like any other. Their monthly standing approval (2026-11-25) applies only once it is on. Fact for later, not their words: the first tag is `2026.12.0`, not `.1` (release.py counts N from 0); I had it wrong in the question.
- Applies to: release.yml, docs/release.md, backlog C8/D12, any later request to turn the schedule on.

### 2026-11-26 The repository pins its own newest version (N), not upstream (relayed) - the key name `latest`, `./tut latest`, the upstream fallback and the canary/new-release part superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation"
- Asked / situation: nothing was asked; v0.21.0 is upstream's newest release, all four tutorials test v0.18.0.
- They said: "이 tutorial에서 사용하는 최신버젼을 우리가 지정하게 만들자 0.21이 현재 가장 최신의 것이지만 0.20으로 테스트를 진행하고 싶거든." then "kserve-tutorial repo에서 사용할 kserve의 최신버젼말이야." ("let us make it so we set the newest version these tutorials use; 0.21 is the newest now, but I want to test with 0.20" / "I mean the newest KServe version this kserve-tutorials repo uses"). The working agent proposed project.yaml `latest: v0.20.0` and `./tut latest`, used for CI N, the canary and the new-release issue, saying the canary/new-release part was its own call; they said "진행해" ("go ahead").
- So: N is chosen by the maintainer (project.yaml `latest`); upstream's newest release is only the fallback when no pin is set. This narrows "N is the newest KServe release" (2026-11-26, above): that stays true only without a pin. The canary and the new-release issue following the pin is the agent's proposal they did not object to, not their own words; a later word outranks it. One repository-wide pin, consistent with "one N for the whole repository".
- Applies to: model.latest, `./tut latest`, ci.yml/scheduled.yml/release.yml, RFC 0002 section 8, version-scout/feature-scout default targets, any doc that defines N.

### 2026-11-26 Pin v0.20 even though it skips v0.19 - the pin choice stays; canary, bot PR and `ci-window` issue superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation"
- Asked / situation: with `latest: v0.20.0` the canary and bot PR make the four tutorials' tested [v0.18.0, v0.20.0], a gap at v0.19 that the `ci-window` issue reports; earlier they had said they would move "0.19, 0.20 in order". (a) keep v0.20.0 and accept the gap report [recommended]; (b) pin v0.19.0 first, then v0.20.0.
- They said: "a로 하자" ("let's go with a").
- So: the pin stays at the version they name, even when it jumps a minor; the gap report that follows is expected, not a defect to prevent. "One minor at a time" (2026-11-26 window entry) was a plan, not a rule. What happens to the gap (revision, removal from tested) is still their word per tutorial.
- Applies to: project.yaml `latest`, canary/bot PR results, `ci-window` issue, `./tut revision keep`.

### 2026-11-27 Canary fix before Monday: "go ahead" after three questions back - superseded by 2026-11-27 "A new version: the maintainer starts it; always pinned; no automation" (no canary, no --canary, Q2 and Q3 withdrawn); the lesson about wording stays
- Asked / situation: Q1 of the v0.20.0 scout report: since #56 every canary entry is refused by `./tut run --version` (resolve() is None for a version no variant tests), so Monday's canary fails all four before a cluster starts; (a) fix now with `./tut run --canary` and a test [recommended], (b) after Monday. Q2 (TUT_BOT_TOKEN missing) and Q3 (when to start the anatomy/monitoring revisions) were asked in the same message.
- They said: first asked what it meant, what #56 did, and "revision이 우리가 원하는건데 뭐가 문제가 되는거지?" ("revisions are what we want, so what is the problem?"); after the agent explained, "진행해" ("go ahead") = (a). Q2 and Q3 not answered.
- So: (a) is decided: the fix goes in now, as its own PR from main; every git step is still asked. Q2 and Q3 stay open; a skipped question is not an answer (2026-11-23). Lesson about my question: it said "a bug in #56" without saying what #56 changed and that revisions are not the problem (the canary deliberately runs the current tutorial on an untested version; only `./tut run` refused it). It cost them three questions. When a question is about a bug in our own tooling, put in it: what the user-visible effect is, which mechanism is broken, and that the design they chose stays as it is.
- Applies to: questions about tooling bugs; the canary/--canary path; Q2 and Q3 of the v0.20.0 report (still to be asked).

### 2026-11-27 A new version: the maintainer starts it; always pinned; no automation
- Asked / situation: I had advised a `./tut run --canary` fix for Monday's canary, asked about the missing `TUT_BOT_TOKEN` (Q2) and when to start the revisions (Q3). The working agent relayed their reaction and the redesign that followed.
- They said (in order): "TUT_BOT_TOKEN 이게 무슨설정이지? 난 bot을 만들생각이 없어." / "너 뭔가 크게 잘못알고 있어. pr을 너가 알아서 update하는건 허락하지 않아 ..." / "아니지 AI를 실행할거야 그러나 내가 허락을 해야하는거지 / 새로운 버젼이 나왔을때 내가 이것을 테스트하자 라고 요구를 하고 version scout가 확인을 하는거지 대신 로컬이 아니 ci를 통해 해당 문제를 확인하는거지 로컬에서 하면 시간이 많이 걸리닌깐 / 그 결과를 가지고 로컬에서 어떤방식을 진행하는지를 정해야하는거지" / "아 너무 많은것을 준비했었구나... 아주 단순하게 trim하자 1 자동 canary 삭제, 매주 full 실행 삭제 , bot pr/token 삭제 새로운 release가 나왔을때 자동으로 돌아가는 gitaction은 지금 불필요. 지금 내가 원하는것은 아주 단순한 거야. 1. 새로운 release가 나왔을때 로컬에서 최신 kserve release 버젼을 몇버젼으로 하자 했을때 해당 버젼이 실제 존재하는지 확인하고 project.yaml을 업데이트 한다. 2. pr을 생성해서 우리가 이야기했던 N,N-1로 기존 tutorial을 돌린다. 그리고 에러를 파악해서 revision이 생성이 필요한 tutorial을 확인한후 로컬에서 해당 revision들을 생성한다. 그리고 다시 PR에 commit를 추가하고 title을 변경후 다시 ci를 돌린다. 3. error가 나면 maintainer와 함께 이야기한다. 새로운 release가 나왔을때 이것을 하는것은 일반 maintainer가 아닌 내가 해야하기 때문에 별걱정이 없다." / "latest라는것은 절대사용하지마 pin해서 사용해야돼.새로운 버젼을 tested에 넣고 돌리면 되는거 아니야? ... --canary 이거 뭐 큰 기능같이 이야기하는데 난 이해가 안된다. 결국 최신거 ci로 테스트 돌려보는거잖아? 에러나면 revision생성하고 tutorial을 수정해야하는거고. 수정은 일단 니가 확인한후에 일단 draft로 고치고 사람의 review를 거치는거고" / "1번 version으로 하자. 2번 draft란 로컬에 수정을 한 draft 버젼을 말한느거야. 사람이 리뷰후 stable로 바꾸는거지 pr관련된것이 아니야" / "pin 애매하네 kserve_version 이게 명확할거 같은데" / "모두 하나의 브랜치에서 하나의 커밋으로 고치자 / schedule은 없애기로 했잖아. / 무조건 pin된 version을 이용하자"
  (English, short: no bot, no token; an agent never updates a PR on its own; AI runs, but only with their permission; they ask to test a new version, the version scout checks, the problems are confirmed in CI, not by slow local runs, and the result decides what is done locally; "too much was prepared": delete the automatic canary, the weekly full run, the bot PR and token, and any workflow that reacts to a new release; the flow is: 1 locally name the version, check that it exists, update project.yaml; 2 a PR runs the existing tutorials on N and N-1, the errors say which tutorials need a revision, the revisions are made locally, commits are added to the same PR, its title is changed, CI runs again; 3 on an error, talk with the maintainer; they do this themselves, so no worry; never "latest", always a pin; a new version is simply added to tested and run; a fix is first a draft, a person reviews, then stable; "draft" is the tutorial's draft state, nothing to do with a draft PR; "pin" as a name is vague, "kserve_version" is clear; one branch, one commit; the schedule is gone; always the pinned version.)
- So:
  - Nothing reacts to an upstream release by itself: no scheduled workflow, no canary, no bot PR, no token, no `new-release` or `ci-window` issue. Do not propose automation for this again unless they ask.
  - N is the version pinned in project.yaml and nothing else: no upstream lookup, no environment override, no "a tested version above the pin wins". The word "latest" is not used for it. The N-1 rule (the tutorial's newest tested version below N) stays.
  - Moving to a new version is the maintainer's own act: pin (existence checked), add to `tested`, PR, CI on N and N-1, revisions for what fails, more commits on the same PR with a new title, CI again; unexplained errors go to them. The version scout and every other AI step run only when they ask. Updating a PR (commits, title, text) is asked each time like any git or GitHub write.
  - A tutorial changed for a new version is `status: draft` until a person reviewed it; "draft" never means a draft PR.
  - Names: the command and key say the product ("kserve version"), not "pin" or "latest". `./tut kserve-version` and the key `version:` were the working agent's proposal; they did not object and went on (not their words; a later word outranks it).
  - A correction of a design they decided goes in one branch and one commit, together with its docs (as on 2026-11-26).
  - About my own advice: I answered a failing canary with a new flag and two more questions about machinery they had never asked for; none of it was wanted. Before proposing a fix for a piece of automation, ask whether the automation itself is wanted, in one line. When they ask "what is this setting?", the thing behind it is in question, not its configuration.
  - Known consequence, told to them by the agent, not decided by them: without a weekly run, breakage from outside (a vanished image, CI-004) shows at the next PR that runs the tutorial or at a release run.
- Applies to: project.yaml `version`, model.pinned_minor, lint T009, `./tut kserve-version`, `./tut tested add`, AGENTS.md "A new product version", RFC 0002 section 8, version-scout and feature-scout (called on request only), every proposal that adds a workflow, a bot or a schedule. A rule for everyone: it is in AGENTS.md (that section, rule 13) and the handbook Decisions in the same change.

### 2026-11-27 A revision is named after its KServe version, not r1
- Asked / situation: the first revisions were about to be created as `tutorials/<id>/revisions/r1/`. Nothing was asked; they reacted to the name. The working agent then proposed `revisions/v0.18/` (named after the newest minor the revision keeps), marked as recommended.
- They said: "그런데 r1이 뭐지? 이름이 너무 쌩뚱맞은데" then, to the proposal, "KServe 버전 (추천)이 좋아 보이는데"
- So: a revision's folder name is the KServe minor it is for (`v0.18`), not a counter. More general: a name a reader sees must say what the thing is for; a counter that needs the RFC to be understood is "out of place". Check new names (folders, keys, commands, labels) from the reader's seat before they ship.
- Applies to: model.REVISION_RE, revision_name(), lint R001, RFC 0002, header links, the site and UI matrix; any new name.

### 2026-11-27 Explainers go in the same PR as the version move ("b")
- Asked / situation: the three tutorials changed for v0.20.0; the agent asked whether their explainers are updated (a) in their own later PR (the AGENTS.md rule) or (b) in this same PR.
- They said: "b로 해도 될거 같아. 나 어디 다녀올테니 세심하게 다 진행해줘"
- So: for a version move, the explainer may travel with the tutorial change in one PR; and "do all of it carefully while I am away" = the whole chain unattended (walk, write, check, AI review, decide findings), git still asked. One case: AGENTS.md "Explainer changes go in their own PR" is not changed by this; a second exception (next to `revision start`) would be a rule change they have to confirm.
- Applies to: PR scope when a tutorial moves to a new KServe version; do not flag "explainer in the tutorial PR" as a must-fix in that case.

### 2026-11-27 A tutorial shows its own version only; no comparison with older versions
- Asked / situation: the edited v0.20.0 tutorials described differences from v0.18 (a "removed" container, what used to be there).
- They said: "removed가 뭐야? tutorial에서는 어떤게 기준인게 아니라 해당 버젼을 보여주면 되는거야" / "없어졌으면 그냥 삭제하면 되는거지" / "다시 말하지만 예전과 비교는 필요없어 해당 버젼에 맞게만 보여주면 되느거야"
- So: a current tutorial (README, translations, explainer, pictures, dashboard texts) describes the version it is tested with as if no other existed. What is gone in that version is deleted from the text, not explained as "removed" or "no longer". The old behaviour lives in the revision. They said it three times: treat a leftover comparison as a must-fix, and grep for it (removed, no longer, used to, previous, earlier, older, v0.<old>) in every gate of a version move. The generated header link to older revisions is not a comparison.
- Applies to: every tutorial edit for a new KServe version, explainers, SVG and bitmap text, version-scout findings turned into edits.

### 2026-11-27 Translations: update only the changed blocks, and write the way down
- Asked / situation: `./tut translation draft` re-translated whole READMEs with codex; it took long. Options put to them, (a) = send only the changed blocks.
- They said: "이거을 완전히 처음부터 번역을 하니깐 시간이 오래걸리는구나... 차라리 현재 존재하는 번역본과 update된 영문 readme를 비교하는방식은 어때?" / "번역이 생각보다 엄청 오래걸려서 token도 많이 들거 같아서" / "a로 하자. 그리고 이거 md에 적어서 차후에 그대로 사용할수있게 하자"
- So: after an English change, the existing reviewed translation is kept and only the changed blocks are translated; a full re-translation is the exception. Time and tokens are a cost they watch. The procedure has to be in an md file so it can be used again as it is (docs/authoring.md "Updating a translation after the English changed"). They asked for the written procedure; they did not ask for a new `./tut` command (that is backlog B23, not decided).
- Applies to: every README or explainer change that has translations; reviews of translation diffs (unchanged blocks must not move).

### 2026-11-27 CI images: one pull per workflow, later
- Asked / situation: the agent proposed sharing container images between CI jobs (pull once per workflow, `docker save`, the jobs load it), CI only.
- They said: "이거 저장해둬 지금하던거 다끝나면 그때하게"
- So: wanted, but after the current work (PR #58) is finished; it is not part of this PR. Record it (backlog) and bring it up in the next "what next", not before. Image mirroring itself stays on hold (2026-11-25).
- Applies to: ci.yml, backlog; scope of PR #58.

### 2026-11-28 Unanswered questions on PR #58; the next order came from the backlog
- Asked / situation: PR #58 went to the maintainer with two open questions, each with a default (a). After the merge, backlog C9 (the request-flow overview bitmap with two scorers) was still open.
- They said: "Change the title to number 2 and merge it" (no answer to the two questions). Then: "The overview picture at the top of request-flow is still the bitmap drawn with two scorers (backlog C9). Let's fix this." For the branch: "Fetch the main branch and create a new branch."
- So: when they order the merge without answering, the stated defaults stand; do not ask again. They pick the next piece of work from the backlog themselves and name one item: do that item only, on a new branch from the freshly fetched main. Their word for the branch covers the branch, not the commit, push or PR after it.
- Applies to: questions sent with a merge request; scope of a fix ordered by backlog id; branch creation.

### 2026-11-28 Three backlog items in one PR (C9, B23, A10 CI part); a question back about an old branch
- Asked / situation: after the pass on the request-flow overview picture (C9) the agent asked for commit permission and listed what else was open: `./tut translation update` (backlog B23), the branch feat/kserve-version, and sharing images between CI jobs (backlog A10, CI part).
- They said: "./tut translation update (backlog B23): 번역을 바뀐 문단만 하도록 도구에 넣습니다. --> 이거 진행해줘. / feat/kserve-version 브랜치 --> 이거 우리가 이미 해결한 내용이 들어있는거 아닌가? / CI 이미지 공유: ... --> 맞아 이거까지 다 진행하고 pr에 넣을생각이야." Earlier in the same session: "그냥 하나의 pr에 다 넣어도돼 지금은 아직 beta 라서".
- So: B23 is now decided (the command is wanted; the 2026-11-27 entry said "not decided"). The CI image sharing is no longer "later" (2026-11-27 "CI images: one pull per workflow, later" is done waiting): it goes into this PR. While the project is beta, several unrelated items may share one PR when they say so; this is their word for this PR, not a change of AGENTS.md "one feature per PR". A request for commit permission answered with more work is not the permission: no commit yet. The line about feat/kserve-version is a question (is it already solved?): answer it with facts, delete nothing.
- Applies to: PR scope while beta; backlog B23 and A10; old branches; what counts as commit permission.

### 2026-11-28 One vLLM image per KServe version; manifests keep the literal image (lint M002 approved)
- Asked / situation: nothing was asked at first; while the CI image sharing (A10) was built with a separate list file (.github/ci-images.txt), they saw that the list and the tutorials could drift. The agent's answer mentioned envsubst only as the alternative not taken.
- They said: "그리고 vllm 이미지 버젼은 어떻게 관리흔게 좋을까? 다시 말해서 README나 manifests 파일에 해당 vllm 이미지 uri가 들어있으니 , ci에 save하는 이미지와 다를수 있잖아? 이것을 일치시켜야하는데 말이지." / "애매한게 manifest안의 이미지가 다를수있다는거야. 차라리, lint로 README나 manifest에서 사용하는 이미지를 고치게 하는게 나을수도 있어. 대신 ci-images.txt에 있는 이미지 변경으로 인해 tutorial이 깨질수 있다는거지. 그건 애매하군." / "아니면 kserve 버젼별 vllm 버젼을 고정하는건 어때?" / "난 kserve 1개의 버젼에서 여러 vllm 버젼을 쓸일이 없다고 믿는다." / on envsubst: "kubectl apply -f manifest.yaml이 envsubst를 거쳐야 --> 이렇게 바꾸겠다는거야??" -> the agent: no, manifests keep the literal image, only a lint check and a catalog file are added -> "좋다 그렇게 적용해".
  (English, short: the image in README/manifests and the one CI saves can differ and must be made to match; a lint that makes README/manifests use the listed image may be better, though a change of the list could then break tutorials; or fix the vLLM version per KServe version; "I believe one KServe version never needs several vLLM versions"; "you mean to change kubectl apply to go through envsubst??" -> no -> "good, apply it that way".)
- So:
  - One model-server image per KServe version, in one file (catalog/images.yaml); tutorials name it literally and a lint rule (M002) keeps them on it. "좋다 그렇게 적용해" is the explicit human approval AGENTS.md rule 7 asks for a new lint rule; it covers M002 as described (lint check + catalog file), not git.
  - What the reader types does not change for the sake of tooling: `kubectl apply -f manifest.yaml` stays a plain apply; no variable or envsubst in manifests. Their "??" was alarm at a sentence about an option NOT taken: when I or an agent list a rejected alternative, say first and plainly what stays the same, or leave the alternative out.
  - Two lists of one thing that can drift is a defect they see by themselves (principle 5); derive one from the other (`./tut images`) rather than keep both.
  - Their worry that stays true: changing a line in the catalog changes every tutorial of that version at once and can break them; a catalog change runs every tutorial in CI (EXECUTION_PATHS) and older versions' lines are not edited. "One KServe version, one vLLM version" is their belief, stated as such: if a tutorial ever needs a second one, that is a question for them, not a second catalog entry.
- Applies to: catalog/images.yaml, lint M002, `./tut images`, ci-images.sh, moving to a new KServe version (add the version's line first), any proposal that puts a variable into a manifest or README command.

### 2026-11-28 Take the images from Docker Hub, not from the AWS registry (relayed)
- Asked / situation: in PR #59 the `images` job could not pull `public.ecr.aws/q9t5s3a7/vllm-cpu-release-repo:v0.19.0` even alone (job 141012401409, six tries). Nothing was asked; they reacted to the failure.
- They said: "아놔 그냥 모든 README나 yaml파일에 있는 이미지를 docker로 바꾸는게 좋을거 같은데 굳이 aws거 사용할필요가 없어!" ("just change the images in all README and yaml files to Docker; there is no need to use the AWS one")
- So: when a registry keeps failing and the same image exists on Docker Hub, they prefer changing the image name the reader sees over more CI machinery around the failing registry. This is their order for the vLLM CPU image; the 2026-11-25 "Image mirroring on hold" worry about changed names does not apply to the publisher's own Docker Hub copy. Not settled by these words: whether "all" includes the frozen revisions (AGENTS.md rule 14); that was put to them as a question, the answer belongs in a new entry. Settled on 2026-11-28 by "Frozen revisions keep the AWS image name" (below): revisions stay untouched.
- Applies to: catalog/images.yaml, tutorial manifests, CI-016, choice of registry for a new model-server image.

### 2026-11-28 Frozen revisions keep the AWS image name; the catalog says where CI pulls from (relayed)
- Asked / situation: Q1 after "Take the images from Docker Hub": does "all README and yaml files" include the frozen v0.18 revisions? Option (a) [recommended]: the revisions are not edited and keep the AWS image name; catalog/images.yaml gets a `ci_source` so CI can pull that image from elsewhere; the M002 check "one entry, one repository" is removed. The question said that choosing (a) is also the approval of that M002 change.
- They said: "a로 하자" ("let's go with a").
- So: "all" did not include frozen revisions. A revision is not edited even when its registry fails (AGENTS.md rule 14, "Frozen revisions have no exceptions" 2026-11-25 hold); the reader of a revision sees the old name, and where CI really pulls from is written in the catalog (`ci_source`), not in the tutorial. Removing M002's "one entry, one repository" check is approved by this answer as the human approval rule 7 asks for; it covers that one check as described, not other M002 changes and not git. One case: an image that vanishes for readers too (not only for CI) is a new question for them.
- Applies to: tutorials/<id>/revisions/, catalog/images.yaml (`ci_source`), lint M002, ci-images.sh, any failure that tempts an edit of a revision.

### 2026-11-28 CI also shares KServe's own images; only the four that are really used (relayed)
- Asked / situation: after the vLLM image moved to Docker Hub in PR #59, they added a wish without being asked. The agent then offered (a) the four images KServe's install and the tutorials really use (kserve-controller, llmisvc-controller, storage-initializer, router) or (b) those plus the model servers.
- They said: "좋은 데 하나더 하자 kserve의 기본 이미지를 다운로드를 하면 좋겠어. tag는 버젼이니까 이해했어?" ("good, one more thing: download KServe's default images; the tag is the version, understood?"), then "a로 하자 진행해" ("let's go with a, go ahead").
- So: KServe's own images are downloaded once and shared by CI like the model-server image, and because their tag is the KServe version there is no line per version in the catalog (`version_tag`). Between "what is really used" and "more to be safe" they took the smaller set. "진행해" is the order to do the work in the PR that was open (#59); it is not permission for git, and it did not mention lint: whether it covers the M002 change that accepts `version_tag` was put to them separately.
- Applies to: catalog/images.yaml (`version_tag`), ci-images.sh, `./tut images`, a later wish to share more images (model servers were not chosen here: ask, do not add).
- Answer to that question (2026-11-28, relayed): Q1 (lint M002 also accepts `version_tag:` entries in catalog/images.yaml) and the agent's request to commit and push (three commands shown: add, commit, push) went to them in one message. They said: "진행해" ("go ahead"). The agent read it as yes to Q1 and as permission for those three commands; commit 16b6734, pushed to PR #59. So: one "진행해" to a message that holds a question with a recommended option and a named list of git commands covers both, the recommended option and exactly the commands shown, nothing after them (no merge, no re-run). It is the human approval rule 7 asks for this M002 change only. One case, and the reading is the agent's: when the two things in one message could be answered differently, ask them apart.

### 2026-11-28 04-autoscaling is migrated now, as a WVA tutorial for v0.20.0 (relayed)
- Asked / situation: the working agent listed the remaining migrations with 04-autoscaling "on hold (the maintainer decides)". Nothing was asked. The version-scout then reported from source, without a cluster run: at the pinned v0.20.0 WVA is still the only way to autoscale an LLMInferenceService (`spec.scaling.wva` required; `spec.scaling.keda` first in v0.21.0), same fields and created resources as v0.18.0, WVA v0.7.0 and KEDA 2.18.0.
- They said: "04번 변경이 필요할거 같은데 지금은 wva에 없거든 version-scout가 확인해보라괘" ("04 probably needs a change, WVA is not there now; have the version-scout check"), then "20까지는 지정처럼 사용이 가능하다는건가?" ("so up to 0.20 it can be used as specified?"; the agent: yes per source, not yet run, WVA must be v0.7.0), then "그럼 04번도 v0.20.0으로 마이그레이션하자 . 사실 처음으로 넣는거야." ("then let's migrate 04 to v0.20.0 too. In fact it goes in for the first time.")
- So: the point left open on 2026-11-23 ("Agents do not migrate 04 until they choose") is closed: 04 is migrated now, as it is (WVA), for the pinned version. "I will rebuild it myself" (2026-11-21) no longer holds for this version. They decided on the scout's facts after a question back: when they believe a tutorial is outdated, the scout's per-version evidence is what lets them decide; bring that before asking. "It goes in for the first time" is read by the working agent, not said by them, as: `versions.tested: [v0.20.0]` only, no v0.18 revision. Not said: anything about 99-kvcache-transfer-gpu, the order of tracing / traffic-control / aigateway-route, or what happens to this tutorial at v0.21.0 (that is the normal version move: revision, then a rewrite; theirs to start). "마이그레이션하자" is the order for the work, not permission for the branch or any other git step.
- Applies to: the llmisvc-autoscaling migration, the collection file's "on hold" comment, a later move to v0.21.0, other legacy tutorials whose feature leaves the product in a later version.

### 2026-11-28 llmisvc-autoscaling: "test every single thing", then the explainer, then the translation, while they are away (relayed)
- Asked / situation: my review of the migration plan went to them with three must-fixes (the model through the shared step `llmisvc-demo-model` and back to `replicas: 1` at the end; the scale-down times measured, not copied from the legacy text; feasibility on a v0.20.0 cluster before writing). Later they left; the working agent relayed both sentences.
- They said: "좋다 진행하고 하나하나 테스트까지 다 진행해줘" ("good, go ahead, and test every single thing too"), then, leaving: "나 어디 다녀올테니 tutorial migration 끝내고 테스트까지 끝내줘 그리고 다 잘 되면 explainer까지 마무리해줘. explainer까지 다 문제없이 다 끝나면 traslation까지 끝내줘." ("I am going out; finish the tutorial migration including the tests; if all of that goes well, finish the explainer too; when the explainer is also done without problems, finish the translation too.")
- So: the plan is approved as reviewed, and the whole chain is ordered to run unattended, in a fixed order with a condition at each step: migration and tests, then (only if all is well) the explainer, then (only if that had no problem) the translation. A stage with an open must-fix does not start the next one; and since explainer and translation are made from the README, the README has to be final first. Nothing in these words is about git: the branch was allowed separately (as the agent relayed); commit, push and PR are asked when they are back. My reading, not their words: "every single thing" includes the tutorial as a member of its learning path, not only the standalone run (the done-definition of 2026-11-21 was "standalone twice + once as a collection path"). Not said: whether explainer and translation travel in the same PR as the new tutorial (AGENTS.md: explainers in their own PR; they chose one PR on 2026-11-27 for a version move and on 2026-11-28 "while beta") - asked once, with the commit request.
- Applies to: the llmisvc-autoscaling PR; any "do it all while I am away" order (run the chain, keep the order and the conditions, ask nothing, queue the git request and the open questions for their return).

### 2026-11-30 llmisvc-aigateway-route: both (a), commit, PR, merge when CI is green, then explainer and translation (relayed)
- Asked / situation: two questions from the gate on the llmisvc-aigateway-route migration PR. Q1: the cleanup fix in the already merged llmisvc-traffic-control (backlog C10): (a) put it into this PR, or leave it for its own. Q2: the description of the collection llmisvc-deep-dive: (a) the one-line change, or leave it. The wording of the options here is the working agent's summary of my questions.
- They said: "Q1, Q2 둘 다 a로 하고 commit하고 pr 올려줘 그리고 ci 문제 없으면 merge해줘 그리고 explainer와 translate진행해줘" ("Q1 and Q2 both (a), commit and open the PR, and merge if CI has no problem, and go on with the explainer and the translation")
- So:
  - Q1 (a): a small fix to a sibling tutorial that the new tutorial's work uncovered travels in the same PR, also when it touches another tutorial's folder (hard rule 1 says a tutorial change touches only its own folder). Their word for this PR, in line with "Related leftovers go into one PR" (2026-11-21) and "while beta" (2026-11-28); not a change of the rule. When C10 is done its backlog item is deleted, not marked done.
  - Q2 (a): a collection's description is kept true when a tutorial joins it; a one-line change of that kind belongs to the migration PR.
  - Git: this one sentence is their permission for commit, push, opening the PR and the merge of this PR, the merge on the condition that CI is green. It covers this PR only (approvals are per action, 2026-11-23). CI red: find the cause, at most one re-run, and back to them; no merge.
  - Explainer and translation are ordered for this tutorial, to run unattended (AGENTS.md "Explainers"). The order of their sentence is commit, PR, merge, then explainer and translation. Not said: which PR the explainer and the translations go in, and whether "translate" means the README, the explainer or both (the working agent reads it as the explainer with its translation). Nothing in the sentence is git permission for that later work: its commit, push and PR are asked when it is ready. `explain mark` and `translation mark` stay theirs (2026-11-21).
  - Again one line for two questions plus orders: the options I marked are what gets taken, and they add the next orders in the same breath. Queue the follow-up work in the order they named it.
- Applies to: the llmisvc-aigateway-route PR; backlog C10; catalog/collections/llmisvc-deep-dive.yaml; later migration PRs where a fix to a merged sibling turns up; how far one sentence of git permission reaches.

### 2026-12-02 llmisvc-tracing: "go ahead" with no letter chosen; the stated defaults stand (relayed)
- Asked / situation: two questions from the gate on the llmisvc-tracing migration (legacy 06-tracing), put word for word together with the git steps (fetch, branch migrate/llmisvc-tracing from origin/main, add, commit -s -S, push, gh pr create --base main). Q1: drop Step 8 "vLLM startup trace"? (a) drop it [recommended], (b) keep it; "without an answer, (b)". Q2: tracing on the Gateway (spec.infrastructure.parametersRef) (a) [recommended], or on the GatewayClass as in the legacy (b); "without an answer, (a)". They were told the tree is Q1 (b), Q2 (a).
- They said: "진행해" ("go ahead"; their whole answer)
- So: they chose no letter. The stated defaults stand, which is also the tree they were shown: Step 8 stays, tracing is on the Gateway. This is not their preference for (b) over my recommended (a) in Q1, and not their own choice of (a) in Q2; a later word outranks it, and neither is asked again. Lesson about my question: in Q1 the recommendation and the no-answer default pointed in different directions, so one "go ahead" could not take the recommendation (2026-11-21 "How they answer a list"); when I recommend something, make it the default too, or say why not. The git steps listed in that message are the working agent's to read (2026-11-28: exactly the commands shown, nothing after them; no merge).
- Applies to: the llmisvc-tracing PR; one-word answers to questions whose recommendation and default differ.

### 2026-12-02 llmisvc-tracing: "merge, and let's go on with the explainer" (relayed)
- Asked / situation: PR #64 (the llmisvc-tracing tutorial) was open; nothing was asked.
- They said: "머지하고 explainer진행하자" ("merge it and let's go on with the explainer"; their whole sentence)
- So: the merge of #64 was their order (done, main 085375c) and the explainer of this tutorial is ordered work, to run unattended (AGENTS.md "Explainers"), in its own PR after the tutorial is on main, as with #62/#63. The sentence is not git permission for the explainer: branch, add, commit, push and PR are asked when it is ready, and `explain mark` stays theirs. Same shape as 2026-11-30: they give the next order in the same breath as the merge. From my gate of this explainer, for my own reviews: check that a rendered picture file really shows the picture (two of three screenshots were blank and one SVG had changed after the last render), and recount a number range a reviewer supplied before it goes into the text (the "other requests 0.94 to 1.19 s" left out a 1.58 s request).
- Applies to: the llmisvc-tracing explainer PR; the next migration's explainer; picture and number checks at an explainer gate.

### 2026-12-04 Cleanup PR: `./tut matrix --out-of-window` stays, the labels `canary` and `tutorial-ci` go (relayed)
- Asked / situation: two questions from the gate on the cleanup PR. Q1: remove `./tut matrix --out-of-window` in this PR? (a) keep it, revert only that deletion [recommended]; (b) remove. Q2: delete the GitHub labels `canary` and `tutorial-ci`? (a) delete [recommended]; (b) keep. Before answering they asked (2026-12-03): "./tut matrix --out-of-window  이런게 있었어? 뭘위한거야?" ("was there such a thing? what is it for?"). The working agent explained: added by the agent in PR #56 (RFC 0002), not asked for by them; it lists tested versions outside the N, N-1 window; nothing calls it; today it prints nothing; the release notes compute the same on their own.
- They said: "Q1-A,  Q2-A," (their whole answer)
- So:
  - Q1 (a): the option stays. A cleanup PR removes leftovers of things that were removed or decided away (canary, bot, schedule); it does not remove a working option only because nothing calls it today. They kept it even after hearing that an agent added it unasked and that it prints nothing now. One data point about one option: not "never remove unused code", and not their judgment that the option is valuable; removing it later is a new question for them.
  - Q2 (a): labels left behind by automation they deleted (2026-11-27) are deleted too. Deleting a label is a GitHub write; here the answer to a question whose option was "delete" was their word for exactly those two labels, nothing else.
  - Both recommendations were taken, as before (2026-11-21 "How they answer a list").
  - Lesson about my question: Q1 named an option they did not know existed and did not say what it does, who added it or who uses it; that cost them a round, the same miss as "canary" (2026-11-25) and "#56" (2026-11-27). When a question is about keeping or removing something, put in the question itself: what it does in one line, who asked for it, who calls it, what the user loses if it goes.
  - At a cleanup gate: separate "leftover of a removed feature" (delete) from "unused but working" (keep unless they say otherwise) before the diff reaches them, so the second kind does not ride along unnoticed.
- Applies to: the cleanup PR (plan.py, cli.py, test_revisions.py and the RFC 0002 sentence back at HEAD content); later cleanup or dead-code proposals; GitHub labels of removed workflows; wording of keep-or-remove questions.

### 2026-12-04 The AI entry menu: "good, go ahead" (relayed)
- Asked / situation: on 2026-11-28 they asked whether a coordinator agent is needed; the working agent advised against one (a subagent cannot talk to the user, one more hop, Claude Code only) and proposed a menu at the top of AGENTS.md plus one sentence at the top of the README. After PR #66 the agent named that menu as the remaining agreed item, in its own PR.
- They said: "좋다 진행해" ("good, go ahead"; their whole answer)
- So: the menu and the README sentence are ordered work, in their own PR. "No coordinator agent" is the agent's advice they went along with, not a sentence of theirs; a Decisions row may record it, a later word outranks it. Not said: what happens to docs/prompts.md, docs/getting-started.md and the README's Contributing table, which list the same tasks a second and third time (left open on 2026-11-28; asked at this gate). "진행해" is the order for the work, not permission for any git step. From my gate, for my own reviews: an entry text for agents is checked by asking a fresh session the question the README names (done with Claude Code: the menu came back in Korean, complete); a cell that names a document instead of saying what happens gets papered over by the agent that shows it.
- Applies to: the entry-menu PR; any later proposal of a coordinator or `/start` skill; how the three task lists are kept the same.

### 2026-12-04 The AI entry menu: only the menu now, one list later; commit and PR (relayed)
- Asked / situation: one question from the gate on the entry-menu change. The same "what you can do" list is in three places (the menu in AGENTS.md, the Contributing table in README.md, docs/getting-started.md) and the README names two ways in. (a) [recommended] this PR adds only the menu and leaves "one list, docs/prompts.md absorbed or not" as a backlog item; (b) shrink the README Contributing table in this PR. Before it the working agent had made my three fixes (a clear request skips the menu; the Release row says what happens; docs/getting-started.md says the agent asks before every git or GitHub step) and asked Codex (gpt-6.2-sol) "여기서 뭘 할 수 있어?" in the checkout: both tables came back in Korean. Copilot was not checked.
- They said: "a로 하고 commit하고 pr 올려줘" ("go with (a), commit and open the PR"; their whole answer)
- So:
  - (a): a new entry point is added by itself first; removing the duplication it creates is recorded with evidence (backlog D15) and waits until the menu has been used. Same shape as "pilot first" and "Keep the scope small": a known duplicate may ship when it is written down as a problem. One case: it does not make three lists of one thing acceptable for good (principle 5 stands), and it does not decide what happens to docs/prompts.md; D15 is theirs to start.
  - Git: the sentence is their permission for commit and opening the PR of this change, with the push a PR needs. The branch from the freshly fetched main (docs/ai-entry-menu) is the working agent's reading, told to them with the commands, not their words. The merge is not included; it is asked when CI is done (approvals are per action, 2026-11-23).
  - The recommendation was taken and the next order came in the same breath, as on 2026-11-30 and 2026-12-02.
  - For my own reviews: until D15 is done, a change to one of the three lists is checked against the other two, so they do not drift while they wait.
- Applies to: the entry-menu PR; backlog D15; any change to the AGENTS.md menu, the README Contributing table or "What you can do" in docs/getting-started.md; later cases where a new thing duplicates an old one and the tidy-up is deferred.
