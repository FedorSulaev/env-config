# Scoping pull requests

Give the reviewer one decision. A PR should explain one outcome, show how to
verify it and be safe to revert without undoing unrelated work.

## Before opening a PR

1. Write a one-sentence title and name the affected hosts or outputs. If two
   changes could sensibly get different answers in review, split them.
2. Keep the change, its regression test and the instructions needed to use it
   together. Leave unrelated formatting, dependency updates and refactors out.
   For example, fix a Stonebark module with its test; update `flake.lock` in a
   different PR unless the fix actually needs a new input.
3. Review the full diff against the target branch, not just the last commit.
   Aim for a few files and about 200 changed lines or fewer. This is a prompt
   to reconsider scope, not a quota. If splitting would leave a broken module
   or an untested change, keep it together and explain why. Call out generated
   files and lock changes separately so reviewers can see the handwritten diff.

## When changes depend on each other

Land prerequisites first. For example, add a runnable local check before
adding the CI job that calls it. Each PR must work on its stated base without
files from a later PR. For stacked drafts, target the preceding branch, link
the prerequisite and state the merge order. Recheck the diff and rerun checks
when the base changes. Obtain fresh independent review of the resulting change.

In the description, state what is out of scope, link follow-ups, and report
what you actually tested. Distinguish evaluation from a build and a build from
runtime behavior. Describe how to revert the change. Flag permission changes
explicitly. A PR is not authorization to merge, activate or deploy.
