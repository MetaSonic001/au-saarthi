# Diagrams

Editable [draw.io](https://www.drawio.com) diagrams (AWS shapes from draw.io's built-in AWS 2023+ library).
Open them with the draw.io desktop app, https://app.diagrams.net (File → Open from → Device), or the
"Draw.io Integration" extension in VS Code. Export to PNG/SVG/PDF from File → Export as.

| File | Shows | Brief / docx item |
| --- | --- | --- |
| `01-solution-architecture.drawio` | Components, stores (local → AWS), external services | Architecture diagram, tech stack |
| `02-question-to-answer-flow.drawio` | Guardrails, router, retrieval, gate, generation, verification, safe fallbacks | How answers are grounded; refusal / escalation |
| `03-ingestion-refresh-pipeline.drawio` | Sitemap → fetch → extract → dedupe → index → conflicts / stale → snapshot | T1; "how pages are discovered, processed, indexed, refreshed" |
| `04-aws-deployment.drawio` | VPC, subnets, ECS Fargate, ALB + WAF, RDS, Valkey, Qdrant + EFS, S3, schedulers, monitoring | T6; production architecture |
| `05-security-layers-threat-model.drawio` | Seven defence layers and the OWASP LLM Top 10 (2025) mapping | T4; threat model |
| `06-website-integration-citations.drawio` | Script / npm embed, CSP, citation highlight (same page, other page, PDF) | T5; integration; citation presentation |
| `07-environments-delivery-data.drawio` | CI, deploy workflow, dev / test / prod, data snapshot sharing | Environments; maintainability |

Keep them in step with the code: when a component, store or flow changes, update the matching diagram in the same
pull request.
