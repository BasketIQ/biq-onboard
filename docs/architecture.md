# biq-onboard — Architecture & Infrastructure

## Overview

`biq-onboard` is BasketIQ's club onboarding, workspace switching, identity/theme generation, team/roster management, and member administration service. Its stack combines a TypeScript Shadow-DOM Web Component frontend (`<biq-onboard-app>` in `app/src/`, built with Vite) served as a standalone bundle or embeddable micro-frontend (`/embed/biq-onboard.js`) and a FastAPI backend (`server/src/biq_onboard_server/app.py`) backed by Firestore, Cloud Tasks, and `biq-app` context/S2S APIs.

---

## View 1 — Runtime & Cloud Infrastructure

```mermaid
flowchart LR
  subgraph Client["Browser / Shell Host (biq-app or Standalone)"]
    Shell["biq-app Shell (#shell-header, chromeEntryMode)"]
    El["biq-onboard-app (app/src/onboard-app.ts)"]
    Shell <-->|"el.shellHosted, el.shellHeader v2, el.route, el.requestLogout"| El
  end

  subgraph BFF["Cloud Run Service (biq-onboard / biq-onboard-staging)"]
    FastAPI["FastAPI App (server/src/biq_onboard_server/app.py)"]
    FS[("Firestore (clubs, teams, roles, users) / Memory Store")]
    FastAPI --> FS
  end

  subgraph AsyncGCP["GCP Async Branding Pipeline"]
    Tasks["Cloud Tasks Queue (club-theme-generation)"]
    Job["Cloud Run Job (club-theme-generation)"]
    Tasks -->|"Impersonates GCP_TASK_INVOKER_SA"| Job
    Job -->|"POST /api/admin/clubs/{id}/theme/result (BIQ_THEME_JOB_RESULT_TOKEN)"| FastAPI
  end

  subgraph Upstreams["BasketIQ Internal Services"]
    BiqApp["biq-app BFF (/api/onboarding/*, /api/clubs/*, /api/context/v1/*, /api/auth/*)"]
    Method["biq-methodology (BIQ_METHODOLOGY_URL)"]
    Season["biq-season-plan (BIQ_SEASON_PLAN_URL)"]
    Player["biq-player (/api/m/player/* via biq-app)"]
  end

  El -->|"/embed/biq-onboard.js and direct /api/auth|onboarding|admin|ops/* (standalone)"| FastAPI
  El -->|"/api/onboarding|clubs|context/v1|auth/* and /api/m/player/* (shell-hosted)"| BiqApp
  BiqApp -->|"S2S /api/onboarding|admin|ops/* (BIQ_ONBOARD_S2S_SECRET)"| FastAPI
  FastAPI -->|"Enqueue theme job"| Tasks
  FastAPI -->|"X-Internal-Token / internal invite email"| BiqApp
  FastAPI -->|"Summary status links"| Method
  FastAPI -->|"Summary status links"| Season
  El -.->|"Player birth dates in club rosters"| Player
```

### System & Infrastructure Inventory

| System | Hosting / Provider | Auth / Secret Names | Guardrails / Notes | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `biq-onboard-app` Bundle | Cloud Run (`dist/embed/biq-onboard.js` served at `/embed/biq-onboard.js`) | Browser session cookie + host `biq-app` proxy (`BIQ_EMBED_JWT_SECRET`, `BIQ_INTERNAL_TOKEN`) | Uses `shellHeader` v2 across club tabs, editors (`hideBottomNav: true`), and personal space; calls `shellHeader.reset()` on `spaces` / no-club gates; retains `.onboard-subhead` fallback | Renders entry workspace selector, personal teams panel, Mi Club identity/theme editor, team/roster editors, member roles, and profile |
| `biq-onboard` FastAPI BFF | GCP Cloud Run (`biq-onboard`, `biq-onboard-staging`) | `BIQ_INTERNAL_TOKEN` (`BIQ_INTERNAL_TOKEN_VERSION`), `BIQ_EMBED_JWT_SECRET`, `BIQ_ONBOARD_USER`, `BIQ_ONBOARD_PASSWORD`, `BIQ_ONBOARD_SESSION_SECRET`, `BIQ_ONBOARD_S2S_SECRET`, `BIQ_THEME_JOB_RESULT_TOKEN` (`BIQ_THEME_JOB_RESULT_TOKEN_VERSION`) | `SessionMiddleware` (`BIQ_ONBOARD_HTTPS_ONLY=1`), `CORSMiddleware` (`BIQ_ONBOARD_EMBED_ALLOW_ORIGIN`), private VPC egress in production (`BIQ_APP_PRIVATE_NETWORK`, `BIQ_APP_PRIVATE_SUBNET`); excluded from `/api/m/onboard/*` gateway | Serves embed bundle plus `/api/auth/*`, `/api/onboarding/*`, `/api/admin/*`, and `/api/ops/*` endpoints |
| Firestore | GCP Firestore | GitHub `vars.GCP_RUNTIME_SA` / `vars.GCP_DEPLOYER_SA` | CI uses memory stores (`BIQ_ORG_STORE=memory`, `BIQ_ROLES_STORE=memory`) and fail-closed `update_club` provenance tests | Persists clubs, teams, rosters, users, roles, invitations, and theme state |
| Cloud Tasks + Branding Job | GCP Cloud Tasks & Cloud Run Job (`club-theme-generation`) | `GCP_TASK_INVOKER_SA` (`biq-task-invoker`) with `roles/run.jobsExecutorWithOverrides`, callback secret `BIQ_THEME_JOB_RESULT_TOKEN` (`BIQ_THEME_JOB_RESULT_TOKEN_VERSION`) | Verified fail-closed in `deploy.yml`; runtime SA holds `roles/cloudtasks.enqueuer` and `roles/iam.serviceAccountUser` | Extracts club logo and color theme proposals asynchronously and posts results to `POST /api/admin/clubs/{club_id}/theme/result` |
| Upstream BasketIQ Services | Cloud Run (`BIQ_APP_URL`, `BIQ_METHODOLOGY_URL`, `BIQ_SEASON_PLAN_URL`) | `BIQ_INTERNAL_TOKEN`, `BIQ_ONBOARD_S2S_SECRET` | `biq-app` (`onboard_proxy.py`, `entry_client.py`) proxies `/api/onboarding/*`, `/api/clubs/*`, `/api/context/v1/*`, `/api/auth/*` to `biq-onboard` S2S endpoints | Workspace/context activation, S2S proxy, invite email delivery, methodology/planning status summaries, and logout (`requestLogout`) |

### Functionality → System Call Matrix

| Functionality / User Flow | Entry Point | Target System | When Called / Trigger | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| Unified mobile top bar & Chrome handoff | `BiqOnboardApp._syncShellHeader()` | `biq-app` `el.shellHeader` v2 | On `render()`, `connectedCallback()`, `biq-locale:changed`, and route/subscreen changes | Publishes header titles, subtitles, back navigation (`_sectionBack()`, `_requestEditorClose()`), `hideBottomNav` on editors, and resets chrome in `spaces`/no-club |
| Club identity & theme generation | `wireEvents()` -> `POST /api/clubs/{clubId}/theme/generate` (plus `PUT`/`DELETE`, `retry`, `activate`, `deactivate`, `logo-rights`) | `biq-app` (`onboard_proxy.py`) -> `biq-onboard` `/api/admin/clubs/{club_id}/theme/*` -> Cloud Tasks / Job | Generating, retrying, manually saving, activating, deactivating, or reverting club themes | Triggers async website theme extraction, polls completion, and posts job results via `BIQ_THEME_JOB_RESULT_TOKEN` |
| Team & roster autosave editor | `_renderTeamEditScreen()`, `_requestEditorClose()` | `biq-app` `/api/clubs/{clubId}/teams` (`onboard_proxy.py` -> `biq-onboard`), `biq-app` `/api/context/v1/personal-teams/{id}/roster`, `biq-player` `/api/m/player/*` | Editing club or personal rosters, player birth dates, or navigating Back | Flushes serialized save queue before closing subscreen cleanly |
| Member invitations & roles | `wireMembersEvents()`, `_renderMemberEditScreen()` | `biq-app` `/api/clubs/{clubId}/invite`, `/users*`, `/roles*`, `/invitations*` -> `biq-onboard` `/api/admin/clubs/{club_id}/*` | Managing club invitations, staff roles, and activation status | Administers club staff memberships, invitations, and permissions |
| Guided workspace switcher & logout | `renderEntryStep()`, `_entryLogout()` | `el.requestLogout`, `biq-app` `/api/context/v1/*`, `/api/auth/*`, `/api/onboarding/*` (`biq-app` -> `biq-onboard` `/api/ops/*`, `/api/onboarding/*`) | Switching between personal/club contexts, onboarding setup, or signing out | Loads multi-context bootstrap entries and activates selected space or triggers logout |

---

## View 2 — Delivery & Dev/AI Automation Infrastructure

```mermaid
flowchart LR
  PR["Pull Request / Push to main"] --> Pick["ci.yml: pick (self-hosted runner routing)"]
  Pick --> Frontend["ci.yml: frontend (typecheck & build:lib)"]
  Frontend --> Staff["ci.yml: staff-browser (Playwright personal-staff)"]
  Pick --> Server["ci.yml: server (biq-core from GAR & pytest)"]
  Server --> Test["ci.yml: test (smoke tests)"]
  PR --> IdentityVal["identity-validation.yml (fake AI branding browser test)"]
  PR --> DeployTest["deploy-staging.yml: test (test_ci_ai_guard.py pytest)"]
  PushMain["Push to main (non-PR)"] --> DeployStage["deploy-staging.yml: test -> staging -> deploy.yml (staging Cloud Run)"]
  Release["GitHub Release Published"] --> DeployProd["deploy-production.yml -> deploy.yml (production Cloud Run)"]
  Manual["Manual dispatch"] --> Testers["mobile-tester-invites.yml (Android/iOS tester invites)"]
```

### Automation & Pipeline Matrix

| Workflow / Script | Trigger / Schedule | External Systems Called | Purpose |
| :--- | :--- | :--- | :--- |
| `.github/workflows/ci.yml` | `pull_request` and `push` to `main` (excluding docs/Markdown) | GitHub Actions self-hosted runners, Google Artifact Registry (WIF for `biq-core[org]`) | Typechecks and builds `app/`, runs Playwright `personal-staff.test.mjs`, and runs Python server tests with memory stores |
| `.github/workflows/identity-validation.yml` | `pull_request` (frontend identity paths), `push` on mission branch, `workflow_dispatch` | GitHub self-hosted development runner (`BIQ_IDENTITY_AI=fake`) | Runs non-deploy browser verification for club identity flows with fake AI |
| `.github/workflows/deploy-staging.yml` | `pull_request` (`test` job only), `push` to `main`, `workflow_call`, `workflow_dispatch` | `.github/workflows/deploy.yml` (non-PR `refs/heads/main` only), GCP Cloud Build, GAR, Secret Manager, Cloud Run (`staging`) | Runs `test_ci_ai_guard.py` on PRs; on push to `main` deploys staging container and checks `/health` |
| `.github/workflows/deploy-production.yml` | GitHub `release` (`published`, non-prerelease) | `.github/workflows/deploy.yml`, Production GAR (`scripts/copy_admitted_release_image.sh`), Cloud Run (`production`) | Deploys admitted release digest with `DEPLOY-PRODUCTION` guard and private VPC egress |
| `.github/workflows/deploy.yml` | Reusable `workflow_call` & `workflow_dispatch` | GCP IAM, Cloud Tasks, Cloud Build, Secret Manager, Cloud Run | Shared fail-closed build, IAM verification, deployment, and health-check workflow |
| `.github/workflows/mobile-tester-invites.yml` | `workflow_dispatch` | Firebase App Distribution / Play / TestFlight invite tooling | Dispatches invited mobile tester builds for `staging` or `pro` environments |
