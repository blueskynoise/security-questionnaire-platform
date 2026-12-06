# M3.1 question-context discovery experiment: design and criteria

Written **before** the experiment was run. Bounds and criteria are fixed here and are not changed after results are seen.

## Why

The holdout2 miss analysis attributed 39 of the missed gold contradictions to *candidate discovery*: the two statements share too few subject words to be compared at all.

- Many of these answer the same or a similar *question* in different words.
- Choice-only Yes/No answers already carry the question's meaning: the engine derives their claim from the question text.

This experiment asks one bounded question. Does pairing statements through their question context discover more real contradictions end-to-end, at an acceptable review burden?

## Integrity notes

- Holdout2 was already evaluated for approaches A, B and C, and its misses motivated this experiment. Holdout2 results here are reported as **informed, not independent**.
- Selection uses dev and regression only.
- Approach D (model adjudication) was not run: the credential was unavailable (`d-run-blocked.md`). All adjudication here is deterministic rules. Nothing here is model reasoning.
- No approved knowledge is used. Only the synthetic datasets in `eval/` are used.

## What is held fixed

- **Grouping (equivalence)** is approach A's exact grouping, unchanged. Discovery for equivalence and for contradiction need not be the same; this experiment changes contradiction discovery only. Material false merges, scope violations, restricted leakage and fragmentation are therefore identical to A by construction.
- **Scoring** is `eval/m31/score.py`, on the same engine result as A, with the same gold denominators.
- **Edges.** Every variant keeps all of A's relation edges and only *adds* edges for newly nominated node pairs.

## Variants (discovery of additional comparison pairs between nodes)

| Id | Discovery signal |
|---|---|
| Q | Nodes whose source questions are identical or embedding neighbours. |
| S | Nodes whose statement texts are embedding neighbours (approach C's semantic discovery). |
| QA | Embedding of the combined text `question + "\n" + statement`. |
| QX | Q, then a scope/temporal compatibility filter: drop pairs with different timing, or with disjoint scope or disjoint named entities. Gold rule: period and population differences are not contradictions. |

**Embeddings.** Local `BAAI/bge-small-en-v1.5`, as in C. No API.

**Primary setting.** k = 10 neighbours, cosine ≥ 0.80. These are C's frozen values.

**One sensitivity setting** (k = 20, cosine ≥ 0.75). It is reported for the best primary variant only and is not used for selection. No further threshold lowering.

## Adjudication (fixed, the same for every variant)

For each added pair (i, j):

- Same feature key: no edge. Grouping is unchanged and equivalence is not inferred.
- Otherwise: `engine.classify(features_i, features_j)` mapped through the harness's `_label`. The lexical subject-overlap gate is replaced by the discovery evidence itself (shared question context), because that gate is exactly what fails on these pairs.

## Measures (per dataset, per variant, with A as the baseline)

- **Discovery.** Gold contradiction pairs nominated (A's lexical pairs ∪ added pairs) / gold present, plus the number of added comparisons.
- **Adjudication outcomes** on added pairs: a label × gold-label confusion.
- **End to end.** Contradiction recall and strict precision from `score.py`; relation review items and total review items.
- **Runtime.** Discovery plus adjudication seconds. Cost: local CPU only, $0.
- **Examples.** Up to six false-positive contradiction edges and six still-missed gold pairs.

## Pre-declared criteria

A variant is recommended as an **optional contradiction-discovery aid** in the application only if all of the following hold on **both** dev and regression, at the primary setting:

1. End-to-end contradiction recall is at least **0.10 absolute** above A.
2. Strict contradiction precision is **≥ 0.60** and no more than **0.10** below A.
3. Relation review items are **≤ 1.5×** A's.

If no variant meets all three, the recommendation is unchanged:

- exact grouping;
- manual consolidation;
- human discovery of contradictions, aided by search.

The variants then remain evaluation diagnostics only. Meeting the criteria shows experimental benefit on synthetic data. It does not by itself show application correctness on real questionnaires.
