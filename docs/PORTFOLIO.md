# Portfolio launch kit

## GitHub description

Retail demand forecasting and inventory decision support with versioned CSV ingestion, time-aware model evaluation, explainable forecasts, budget-constrained replenishment, and saved scenario comparisons.

**Topics**
`retail-analytics`, `demand-forecasting`, `inventory-planning`, `time-series`, `machine-learning`, `explainable-ai`, `scikit-learn`, `fastapi`, `react`, `typescript`, `postgresql`, `docker-compose`

## Demo video outline

| Time | Show |
| --- | --- |
| 0:00–0:25 | Explain the product/store stockout problem and identify the synthetic dataset. |
| 0:25–0:55 | Open Data Center and show the active version, CSV mapping, and quality findings. |
| 0:55–1:30 | Show Model Lab's chronological windows, eligible baselines, and held-out errors. |
| 1:30–2:00 | Generate a forecast and inspect a lag source and its saved model. |
| 2:00–2:35 | Explain the stockout assessment and build a budget-constrained order plan. |
| 2:35–3:00 | Compare and save a scenario. Close with the architecture and limitations. |

## Resume bullets

- Built a full-stack retail planning application with versioned CSV ingestion, data-quality reports, and product/store demand analytics using React, TypeScript, FastAPI, and SQLAlchemy.
- Implemented leakage-safe calendar features, chronological backtests, saved model artifacts, and forecast explanations using statistical baselines, Ridge, Random Forest, and optional XGBoost.
- Designed a replenishment planner with explicit inventory provenance, lead-time and safety-stock policies, a mixed-integer budget optimizer, and auditable scenario snapshots.
- Prepared Docker Compose deployment with PostgreSQL, Alembic, a non-root serving configuration, health checks, and read-only public demonstrations.

## Review materials

- [Architecture diagram and overview](../README.md#architecture)
- [Screenshots](../README.md#screenshots-and-portfolio)
- [Release checks and limitations](RELEASE.md)

All screenshots and demo figures use synthetic data. Resume bullets describe implemented capabilities.
