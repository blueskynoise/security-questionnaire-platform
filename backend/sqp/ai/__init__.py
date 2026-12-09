"""External AI calls. `sqp.ai.gateway.AIGateway.invoke` is the only way to reach a provider (D27).

Provider adapters live in `sqp.ai.providers`; nothing outside `sqp.ai` and `sqp.wiring` may import them
(import-linter contract), and only the gateway can build the requests they accept.
"""
