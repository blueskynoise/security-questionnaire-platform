// Railway Infrastructure as Code for the synthetic-data evaluation deployment (docs/operations/railway.md).
// It mirrors what is configured in the "Security Questionnaire" project. Not yet validated with
// `railway config plan`; run `railway config pull` to compare it with the live project first.
//
// Secrets are never written here. `preserve()` keeps whatever value is set in the Railway dashboard:
// SQP_SECRET_KEY, SQP_ENCRYPTION_KEY and ANTHROPIC_API_KEY (shared variables), and SQP_SETUP_TOKEN.
// Both services build the repository's Dockerfile (detected automatically). Settings not expressed
// here (restart on failure, health-check timeout, the deploy branch `main` with Wait for CI) are set on
// the services in Railway; see docs/operations/railway.md §2a.
import { defineRailway, github, postgres, preserve, project, service } from "railway/iac";

export default defineRailway(() => {
  const db = postgres("Postgres");

  const common = {
    SQP_ENVIRONMENT: "demo",
    SQP_DATABASE_URL: db.env.DATABASE_URL,
    SQP_BLOB_BACKEND: "postgres",
    SQP_AI_SPEND_CEILING_USD: "10",
    // Rank knowledge by meaning with the local model in the image (docs/14-answer-generation.md §1.1).
    // Set on both services or neither.
    SQP_SEMANTIC_RETRIEVAL: "true",
    SQP_SECRET_KEY: preserve(),
    SQP_ENCRYPTION_KEY: preserve(),
    ANTHROPIC_API_KEY: preserve(),
  };

  // Image default command: migrate, then serve on $PORT.
  const web = service("web", {
    source: github("blueskynoise/security-questionnaire-platform"),
    healthcheck: "/api/health",
    env: { ...common, SQP_SETUP_TOKEN: preserve() },
  });

  const worker = service("worker", {
    source: github("blueskynoise/security-questionnaire-platform"),
    start: "sh -c 'python -m sqp check-env && exec python -m sqp worker'",
    env: common,
  });

  return project("Security Questionnaire", { resources: [db, web, worker] });
});
