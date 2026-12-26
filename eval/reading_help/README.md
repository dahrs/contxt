# Reading-help evaluation

Measures how well the app's reading help matches a hand-checked answer key, for any language pair and
option, and compares models, efforts or instructions. It is a manual tool: the app never runs it. Each
run makes real model calls (about 2 calls per 150 words) on the owner's subscription.

```
eval/reading_help/
  answer_keys/   <native>-<target>-<option key>.json - one hand-checked key per pair and option
  answer_key.py  key format and loading (checks a key lists exactly the pieces the app annotates)
  scoring.py     the "exact" and "marks" scorers
  run.py         command line: annotate the key's messages as the app does, score, summarize
  results/       one JSON file per run (git-ignored)
```

## Running it

```bash
# The pair's stored option, with the reading-help settings (default model and effort):
uv run python -m eval.reading_help.run eng fra liaison
# Compare settings, 3 runs each to see the run-to-run variation (a few points):
uv run python -m eval.reading_help.run eng fra liaison --config opus:high --config opus:low --runs 3
# Try other instructions than the stored ones:
uv run python -m eval.reading_help.run eng fra liaison --instructions app/readings/rules/eng-fra-liaison.txt
```

The option (label, display, ...) is read from the app's database without changing it, so the pair's
options must exist there. Each run's file lists every mistake and every reading given.

## Answer keys

```json
{"native_lang": "eng", "target_lang": "fra", "help_key": "liaison", "scorer": "marks",
 "notes": "who checked it, conventions",
 "messages": [{"text": "Les amis sont là.",
               "pieces": [{"piece": "Les", "accept": ["Les‿"]}, {"piece": "amis", "accept": ["ami[s]"]},
                          {"piece": "sont", "accept": ["son[t]"]}, {"piece": "là", "accept": ["là"]}]}]}
```

- `pieces`: every piece the app annotates (words, or runs of Han characters for kana/pinyin help), in
  order - loading fails otherwise. A piece with nothing to show accepts its own text.
- `accept`: every reading that is right for it in that sentence. List all the forms a native speaker
  would accept (an optional liaison made or not, a casual and a careful form), and only those.
- `scorer`:
  - `exact` - the reading must equal an accepted one, ignoring spacing, case and one pair of enclosing
    `/.../` or `[...]`. For kana, romaji, pinyin, IPA, respellings, stress or vowel marks.
  - `marks` - for help that marks silent letters and ties words: only which letters are silent and
    whether the word is tied to the next one count, so `[t]`, `(t)` and a struck-through t are the same.
    Also reports silent-letter precision and recall, required ties made and wrong ties.
- Write messages like the personas' texts, packed with the cases that are hard for this help, and have
  a native speaker check the key: the first French key had 8 mistakes of its own.

`eng-fra-liaison.json` (24 messages, 188 words) gave these results on 2026-12-25, with three runs each
for the new instructions: Sonnet low with the quick first-draft instructions 72%; Opus high with them
81-86%; Opus high with `app/readings/rules/eng-fra-liaison.txt` 96%, Opus low with it 92%.
