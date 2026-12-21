# How this repository is verified

This repository is part of a portfolio that follows one release gate. The rule is
simple: nothing is published as verified until it has passed this process.

AI review is a second read, not proof. Tests, the committed evidence, and the
author's final decision remain the gate.

## The gate

1. **Build** with AI models and harnesses.
2. **Cross-model review.** A second AI, on a different model or harness, reads the
   repository against a fixed release rubric. It is read-only and returns a verdict
   plus findings. The review record names the model and whether it is
   independent-family. It does not see the author's self-assessment.
3. **Manual verification.** Clean clone, install, run the quickstart, run the tests,
   and check every number against the code or the committed evidence.
4. **Plain-English definition.** Another AI writes what the project is and what it
   is not, in simple language. We use it to remove jargon and overclaim.
5. **Inversion.** We ask what would make this fail, mislead, or break, then fix the
   credible failure modes before release.
6. **Fix and recheck.** Findings are accepted, rejected with evidence, or deferred.
   Any high-severity finding is rechecked.
7. **Human approval.** The author makes the final publish decision.

## What the review checks

- A one-sentence promise, the audience, the benefit, and what it is not.
- The clean-clone quickstart and its expected output.
- Every claim linked to code, a test, or a trace; mock results clearly labelled.
- Code quality, error handling, tests, secrets, absolute paths, and licence.
- Plain English, short sections, and no marketing filler.
- Repository description, topics, links, and release notes.

## What verification does not mean

- It is not a guarantee of correctness.
- AI review can miss things; the tests and the author remain accountable.
- This is independent work, not a Microsoft product or endorsement.
