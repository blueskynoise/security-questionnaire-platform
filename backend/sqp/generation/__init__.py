"""M5: AI-assisted answer generation for live questionnaires (docs/14-answer-generation.md).

Knowledge comes only from `sqp.knowledge.retrieval` (approved, eligible, rechecked before use); every
model call goes through `sqp.ai.gateway.AIGateway` (D27 boundary, usage limits). Generated text is a
draft for human review: it is never approved or submitted automatically, and it never replaces an
existing answer without a person choosing to.
"""
