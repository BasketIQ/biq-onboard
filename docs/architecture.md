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
    Job -->|"Callback (BIQ_ONBOARD_CALLBACK_URL)"| FastAPI
  end

  subgraph Upstreams["BasketIQ Internal Services"]
    BiqApp["biq-app (BIQ_APP_URL)"]
    Method["biq-methodology (BIQ_METHODOLOGY_URL)"]
    Season["biq-season-plan (BIQ_SEASON_PLAN_URL)"]
  end

  El -->|"/embed/biq-onboard.js and /api/* (via /api/m/onboard/* in biq-app)"| FastAPI
  FastAPI -->|"Enqueue theme job"| Tasks
  FastAPI -->|"X-Internal-Token / entry proof"| BiqApp
  FastAPI -->|"Summary status links"| Method
  FastAPI -->|"Summary status links"| Season
```

### System & Infrastructure Inventory

| System | Hosting / Provider | Auth / Secret Names | Guardrails / Notes | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `<biq-onboard-app>` Bundle | Cloud Run (`dist/embed/biq-onboard.js` served at `/embed/biq-onboard.js`) | Browser session cookie + host `remoteConfig` / `biq-app` proxy (`BIQ_EMBED_JWT_SECRET`, `BIQ_INTERNAL_TOKEN`) | Uses `shellHeader` v2 across club tabs, editors (`hideBottomNav: true`), and personal space; calls `shellHeader.reset()` on `spaces` / no-club gates; retains `.onboard-subhead` fallback | Renders entry workspace selector, personal teams panel, Mi Club identity/theme editor, team/roster editors, member roles, and profile |
| `biq-onboard` FastAPI BFF | GCP Cloud Run (`biq-onboard`, `biq-onboard-staging`) | `BIQ_INTERNAL_TOKEN` (pinned version `BIQ_INTERNAL_TOKEN_VERSION`), `BIQ_EMBED_JWT_SECRET`, `BIQ_ONBOARD_USER`, `BIQ_ONBOARD_PASSWORD`, `BIQ_ONBOARD_SESSION_SECRET`, `BIQ_ONBOARD_S2S_SECRET` | `SessionMiddleware` (`BIQ_ONBOARD_HTTPS_ONLY=1`), `CORSMiddleware` (`BIQ_ONBOARD_EMBED_ALLOW_ORIGIN`), private VPC egress in production (`BIQ_APP_PRIVATE_NETWORK`, `BIQ_APP_PRIVATE_SUBNET`) | Serves embed bundles, `/api/onboarding/*`, `/api/admin/*`, and `/api/entry/*` context operations |
| Firestore | GCP Firestore | GitHub `vars.GCP_RUNTIME_SA` / `vars.GCP_DEPLOYER_SA` | CI uses memory stores (`BIQ_ORG_STORE=memory`, `BIQ_ROLES_STORE=memory`) and fail-closed `update_club` provenance tests | Persists clubs, teams, rosters, users, roles, invitations, and theme state |
| Cloud Tasks + Branding Job | GCP Cloud Tasks & Cloud Run Job (`club-theme-generation`) | `GCP_TASK_INVOKER_SA` (`biq-task-invoker`) with `roles/run.jobsExecutorWithOverrides` | Verified fail-closed in `deploy.yml`; runtime SA holds `roles/cloudtasks.enqueuer` and `roles/iam.serviceAccountUser` | Extracts club logo and color theme proposals asynchronously from club websites |
| Upstream BasketIQ Services | Cloud Run (`BIQ_APP_URL`, `BIQ_METHODOLOGY_URL`, `BIQ_SEASON_PLAN_URL`) | `BIQ_INTERNAL_TOKEN` | Production admission validates non-staging HTTPS URLs and `biq-app` direct URL | Context activation, methodology/planning status summaries, and logout coordination (`requestLogout`) |

### Functionality → System Call Matrix

| Functionality / User Flow | Entry Point | Target System | When Called / Trigger | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| Unified mobile top bar & Chrome handoff | `BiqOnboardApp._syncShellHeader()` | `biq-app` `el.shellHeader` v2 | On `render()`, `connectedCallback()`, `biq-locale:changed`, and route/subscreen changes | Publishes header titles, subtitles, back navigation (`_sectionBack()`, `_requestEditorClose()`), `hideBottomNav` on editors, and resets chrome in `spaces`/no-club |
| Club identity & theme generation | `wireEvents()` -> `POST /api/clubs/{clubId}/theme` | `biq-onboard` BFF -> Cloud Tasks / Job | Generating, polling, activating, or reverting club themes | Triggers async website theme extraction and polls completion |
| Team & roster autosave editor | `_renderTeamEditScreen()`, `_requestEditorClose()` | `biq-onboard` `/api/clubs/{clubId}/teams` & personal-teams APIs | Editing club/personal rosters or navigating Back | Flushes serialized save queue before closing subscreen cleanly |
| Member invitations & roles | `wireMembersEvents()`, `_renderMemberEditScreen()` | `biq-onboard` `/api/admin/*` & entry ops | Managing club invitations, roles, and activation status | Administers club staff memberships and permissions |
| Guided workspace switcher & logout | `renderEntryStep()`, `_entryLogout()` | `el.requestLogout` & `/api/entry/*` | Switching between personal/club contexts or signing out | Loads multi-context bootstrap entries and activates selected space |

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
  Merge["Merge / PR Event"] --> DeployStage["deploy-staging.yml -> deploy.yml (staging Cloud Run)"]
  Release["GitHub Release Published"] --> DeployProd["deploy-production.yml -> deploy.yml (production Cloud Run)"]
  Manual["Manual dispatch"] --> Testers["mobile-tester-invites.yml (Android/iOS tester invites)"]
```

### Automation & Pipeline Matrix

| Workflow / Script | Trigger / Schedule | External Systems Called | Purpose |
| :--- | :--- | :--- | :--- |
| `.github/workflows/ci.yml` | `pull_request` and `push` to `main` (excluding docs/Markdown) | GitHub Actions self-hosted runners, Google Artifact Registry (WIF for `biq-core[org]`) | Typechecks and builds `app/`, runs Playwright `personal-staff.test.mjs`, and runs Python server tests with memory stores |
| `.github/workflows/identity-validation.yml` | `pull_request` (frontend identity paths), `push` on mission branch, `workflow_dispatch` | GitHub self-hosted development runner (`BIQ_IDENTITY_AI=fake`) | Runs non-deploy browser verification for club identity flows with fake AI |
| `.github/workflows/deploy-staging.yml` | `pull_request`, `push` to `main`, `workflow_call`, `workflow_dispatch` | `.github/workflows/deploy.yml`, GCP Cloud Build, GAR, Secret Manager, Cloud Run (`staging`) | Builds container with `biq-core` wheelhouse, verifies IAM/secrets fail-closed, deploys staging service, and checks `/health` |
| `.github/workflows/deploy-production.yml` | GitHub `release` (`published`, non-prerelease) | `.github/workflows/deploy.yml`, Production GAR (`scripts/copy_admitted_release_image.sh`), Cloud Run (`production`) | Deploys admitted release digest with `DEPLOY-PRODUCTION` guard and private VPC egress |
| `.github/workflows/deploy.yml` | Reusable `workflow_call` & `workflow_dispatch` | GCP IAM, Cloud Tasks, Cloud Build, Secret Manager, Cloud Run | Shared fail-closed build, IAM verification, deployment, and health-check workflow |
| `.github/workflows/mobile-tester-invites.yml` | `workflow_dispatch` | Firebase App Distribution / Play / TestFlight invite tooling | Dispatches invited mobile tester builds for `staging` or `pro` environments |
