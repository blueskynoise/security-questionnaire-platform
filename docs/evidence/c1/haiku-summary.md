# C1 pass: deterministic / claude-haiku (out of band) (effort low, max output 2000)

230 questions, 222 model calls, 201943 input + 18988 output tokens, no price, 13 s wall.

| Group | n | Usable gold | Retrieval full / part / miss (of usable) | Drafted | Insufficient | Other |
|---|---|---|---|---|---|---|
| T | 140 | 105 | 86 / 2 / 17 | 101 | 39 | 0 |
| P | 50 | 43 | 21 / 1 / 21 | 23 | 27 | 0 |
| U | 16 | 0 | 0 / 0 / 0 | 1 | 15 | 0 |
| B | 24 | 0 | 0 / 0 / 0 | 16 | 8 | 0 |

**T**, questions with usable gold (105):
- retrieval offered a complete gold option: 82% (86/105; 73–88)
- a draft was produced: 86% (90/105; 78–91)
- drafts citing a gold statement: 93% (84/90; 86–97)
- yes/no drafts whose choice matches the gold: 66% (41/62; 54–77)
**T**, questions with no usable gold (35): drafted anyway 31% (11/35; 19–48)

**P**, questions with usable gold (43):
- retrieval offered a complete gold option: 49% (21/43; 35–63)
- a draft was produced: 51% (22/43; 37–65)
- drafts citing a gold statement: 95% (21/22; 78–99)
- yes/no drafts whose choice matches the gold: 74% (14/19; 51–88)
**P**, questions with no usable gold (7): drafted anyway 14% (1/7; 3–51)

**U** (nothing in the corpus answers these): drafted anyway 6% (1/16; 1–28)

Outcomes: drafted 141; insufficient/insufficient 81; insufficient/no_eligible_knowledge 8

Flags: partial_support 60; choice_needs_review 31; false_premise 11; stronger_assertion 2; empty_answer 2

