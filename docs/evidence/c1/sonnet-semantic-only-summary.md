# C1 pass: deterministic / claude-sonnet-5-6 (out of band) + semantic retrieval (effort low, max output 2000)

230 questions, 230 model calls, 226509 input + 18365 output tokens, no price, 33 s wall.

| Group | n | Usable gold | Retrieval full / part / miss (of usable) | Drafted | Insufficient | Other |
|---|---|---|---|---|---|---|
| T | 140 | 105 | 91 / 2 / 12 | 102 | 38 | 0 |
| P | 50 | 43 | 35 / 3 / 5 | 35 | 15 | 0 |
| U | 16 | 0 | 0 / 0 / 0 | 0 | 16 | 0 |
| B | 24 | 0 | 0 / 0 / 0 | 16 | 8 | 0 |

**T**, questions with usable gold (105):
- retrieval offered a complete gold option: 87% (91/105; 79–92)
- a draft was produced: 85% (89/105; 77–90)
- drafts citing a gold statement: 94% (84/89; 88–98)
- yes/no drafts whose choice matches the gold: 79% (45/57; 67–88)
**T**, questions with no usable gold (35): drafted anyway 37% (13/35; 23–54)

**P**, questions with usable gold (43):
- retrieval offered a complete gold option: 81% (35/43; 67–90)
- a draft was produced: 79% (34/43; 65–89)
- drafts citing a gold statement: 100% (34/34; 90–100)
- yes/no drafts whose choice matches the gold: 90% (19/21; 71–97)
**P**, questions with no usable gold (7): drafted anyway 14% (1/7; 3–51)

**U** (nothing in the corpus answers these): drafted anyway 0% (0/16; 0–19)

Outcomes: drafted 153; insufficient/insufficient 77

Flags: partial_support 36; choice_needs_review 19; false_premise 2; empty_answer 2; stronger_assertion 1

