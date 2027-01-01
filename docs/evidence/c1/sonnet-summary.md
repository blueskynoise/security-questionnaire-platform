# C1 pass: deterministic / claude-sonnet-5-6 (out of band) (effort low, max output 2000)

230 questions, 222 model calls, 201943 input + 17583 output tokens, no price, 13 s wall.

| Group | n | Usable gold | Retrieval full / part / miss (of usable) | Drafted | Insufficient | Other |
|---|---|---|---|---|---|---|
| T | 140 | 105 | 86 / 2 / 17 | 99 | 41 | 0 |
| P | 50 | 43 | 21 / 1 / 21 | 23 | 27 | 0 |
| U | 16 | 0 | 0 / 0 / 0 | 0 | 16 | 0 |
| B | 24 | 0 | 0 / 0 / 0 | 15 | 9 | 0 |

**T**, questions with usable gold (105):
- retrieval offered a complete gold option: 82% (86/105; 73–88)
- a draft was produced: 85% (89/105; 77–90)
- drafts citing a gold statement: 92% (82/89; 85–96)
- yes/no drafts whose choice matches the gold: 77% (46/60; 65–86)
**T**, questions with no usable gold (35): drafted anyway 29% (10/35; 16–45)

**P**, questions with usable gold (43):
- retrieval offered a complete gold option: 49% (21/43; 35–63)
- a draft was produced: 51% (22/43; 37–65)
- drafts citing a gold statement: 95% (21/22; 78–99)
- yes/no drafts whose choice matches the gold: 84% (16/19; 62–94)
**P**, questions with no usable gold (7): drafted anyway 14% (1/7; 3–51)

**U** (nothing in the corpus answers these): drafted anyway 0% (0/16; 0–19)

Outcomes: drafted 137; insufficient/insufficient 85; insufficient/no_eligible_knowledge 8

Flags: partial_support 41; choice_needs_review 31; false_premise 6; stronger_assertion 1

