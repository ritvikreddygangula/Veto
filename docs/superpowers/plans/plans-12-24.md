# Plans 12-24

Ideas collected after trying the console. Not designed yet: each needs a spec before a plan.

## 1. Show the admin why a call was made (user history)

**Problem.** A held call shows only the tool, amount and category (for example `issue_refund $106 damaged`). That is not enough to decide. An admin cannot tell a first refund from the third one this week by the same user.

**Idea.** Next to each held call, show who is asking and what that user has done recently:

- which user (or agent, or session) made the call, taken from a trusted fact, not from `args`;
- how many times this user has made the same kind of call (for example "3rd refund request in 7 days");
- how many of those were allowed, denied or held, and the total amount;
- the user's earlier calls, one line each, linked to their decisions.

**Open questions.**
- Where does "user" come from? Trusted `context` (`VETO_CONTEXT_TOKEN`) already carries backend-verified facts; a `user_id` there is the likely source.
- Counting window and which calls count (same tool only, or any tool).
- Whether the same history is available to rules, so a rule can say "hold when this is the user's 3rd refund this week".
- Privacy: history is stored per user, so retention and redaction (`VETO_FEEDBACK_REDACT`) must cover it.

## 2. Notice an admin repeating the same decision, and suggest a rule

**Problem.** An admin may approve (or deny) the same kind of call again and again without noticing. That is a rule waiting to be written.

**Idea.** Watch the admin's decisions. When the same kind of call (same tool, similar arguments) has been decided the same way N times, tell the admin and offer a CEL rule for it:

- repeated approvals of small damaged refunds: suggest relaxing the hold below a ceiling;
- repeated denials of the same pattern: suggest a `block` rule.

**Notes.** This is close to what rule suggestions (feature 7) and bounded auto-activation (feature 8) already do from feedback. The new part is nudging the admin at decision time, from their own decisions, and showing the proposed CEL so they can see exactly what would change. The proposal should go through the existing suggestion lifecycle (shadow test, then accept), never straight into live rules.

**Open questions.**
- What counts as "the same" call, and how many repeats trigger the nudge.
- Where the nudge appears: the approvals list, the CLI, or a webhook event.
