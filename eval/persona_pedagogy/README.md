# Persona-pedagogy evaluation

Measures how well persona replies teach, and compares two versions of the persona prompts
(`app/conversation/prompt.py`): the working tree's, and an earlier commit's. It is a manual tool: the app
never runs it. Each reply and each grade is a real model call on the owner's subscription (a full run of 11
scenarios, 2 versions and 3 runs is 132 calls), and it shares the subscription's usage limit with the live app.

```
eval/persona_pedagogy/
  scenarios.json  invented exchanges: the learner's latest message, the note shown, the mistake to work on
  run.py          builds the prompts as the app does, generates each reply, grades it blind, summarizes
  results/        one JSON file per run, with every reply and grade (git-ignored)
```

## Running it

```bash
uv run python -m eval.persona_pedagogy.run --baseline 818eb69 --runs 3
uv run python -m eval.persona_pedagogy.run --only negation-cooking --runs 1   # one scenario, as a smoke test
```

Personas are read from the app's database without changing it, so the scenarios' personas must exist there.
The reply is the persona's draft: the review pass that rewrites slips into another language isn't applied.
The exchange so far goes in the first turn, since a fresh session can't hold it.

## Scoring

A judge (Opus, medium effort) grades each reply 0-2 on each criterion that applies, without knowing which
version wrote it; the summary gives each as a percentage of the maximum, plus the overall score per run to
show the run-to-run spread:

- `recast` - the reply itself uses the right form of the mistake being worked on
- `elicit` - it asks a question whose natural answer needs that form
- `follows_learner` - it responds to what the learner said, and the subject they chose, before anything new
- `natural` - a real friend's text: no lesson, no quiz, no pointing out or quoting the mistake
- `level` - easy to follow and answer at the learner's level, without being childish
- `immersion` - only the target language
- `language_love` - shares something that brings the language or its culture alive
- `items` - target expressions used where they fit; ones the learner would say get a moment where they need them

Scenarios are invented, modelled on real chats but with no real learner text: keep it that way, since this
folder is in git.

## Results

2026-12-28, 11 scenarios x 3 runs, against `818eb69` (the prompts before the rework). Overall per run:
baseline 75.0-77.7%, final prompts 83.1-84.5% (run-to-run spread about 1 point).

| criterion | before | first rework | final |
| --- | --- | --- | --- |
| overall | 74-76% | 82.4% | 84.0% |
| recast | 63-70% | 100% | 94% |
| elicit | 26-28% | 91% | 83% |
| natural | 91-97% | 79% | 92% |
| level | 77-83% | 65% | 71% |
| items | 0% | 0% | 17% |
| language_love | 53-56% | 56% | 55% |

The first rework made replies teach (recast, elicit) but longer, denser and drill-like; the final one caps
length and questions at A1-A2, asks only questions a friend would really ask, and has shared words explained.
Still weak: replies are a bit denser than the old ones (level), expressions the learner would say rarely get
a moment (items), and sharing the language hasn't improved.
