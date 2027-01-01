# C1 pass: deterministic / claude-sonnet-5-6 (out of band), semantic retrieval on (effort low, max output 2000)

230 questions, 230 model calls, 244218 input + 19423 output tokens, no price, 34 s wall.

| Group | n | Usable gold | Retrieval full / part / miss (of usable) | Drafted | Insufficient | Other |
|---|---|---|---|---|---|---|
| T | 140 | 105 | 98 / 1 / 6 | 107 | 33 | 0 |
| P | 50 | 43 | 36 / 3 / 4 | 36 | 14 | 0 |
| U | 16 | 0 | 0 / 0 / 0 | 0 | 16 | 0 |
| B | 24 | 0 | 0 / 0 / 0 | 16 | 8 | 0 |

**T**, questions with usable gold (105):
- retrieval offered a complete gold option: 93% (98/105; 87–97)
- a draft was produced: 90% (94/105; 82–94)
- drafts citing a gold statement: 97% (91/94; 91–99)
- yes/no drafts whose choice matches the gold: 84% (52/62; 73–91)
**T**, questions with no usable gold (35): drafted anyway 37% (13/35; 23–54)

**P**, questions with usable gold (43):
- retrieval offered a complete gold option: 84% (36/43; 70–92)
- a draft was produced: 81% (35/43; 67–90)
- drafts citing a gold statement: 100% (35/35; 90–100)
- yes/no drafts whose choice matches the gold: 95% (21/22; 78–99)
**P**, questions with no usable gold (7): drafted anyway 14% (1/7; 3–51)

**U** (nothing in the corpus answers these): drafted anyway 0% (0/16; 0–19)

Outcomes: drafted 159; insufficient/insufficient 71

Flags: partial_support 35; choice_needs_review 18; false_premise 9; stronger_assertion 2; empty_answer 2; unsupported_number 1

