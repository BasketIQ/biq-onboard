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
    BiqApp["biq-app BFF (/api/onboarding/*, /api/clubs/*, /api/context/v1/*, /api/auth/*, /api/org/*)"]
    Method["biq-methodology (BIQ_METHODOLOGY_URL)"]
    Season["biq-season-plan (BIQ_SEASON_PLAN_URL)"]
    Player["biq-player (/api/m/player/* via biq-app)"]
  end

  El -->|"/embed/biq-onboard.js and direct /api/auth/*, /api/onboarding/clubs (standalone)"| FastAPI
  El -->|"/api/onboarding/*, /api/clubs/*, /api/context/v1/*, /api/auth/*, /api/org/*, /api/club-checklist/*, /api/director-smart/v1/*, /api/preferences/last-club, /api/m/player/* (shell-hosted)"| BiqApp
  BiqApp -->|"S2S /api/onboarding/*, /api/admin/*, /api/ops/* (BIQ_ONBOARD_S2S_SECRET)"| FastAPI
  FastAPI -->|"Enqueue theme job"| Tasks
  FastAPI -->|"X-Internal-Token: /api/ops/club-teams/v1, /api/ops/ai-consumption/v1/identity/*, /internal/email/invite"| BiqApp
  FastAPI -->|"Summary status links"| Method
  FastAPI -->|"Summary status links"| Season
  El -.->|"Player birth dates in club rosters"| Player
```

### System & Infrastructure Inventory

| System | Hosting / Provider | Auth / Secret Names | Guardrails / Notes | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `biq-onboard-app` Bundle | Cloud Run (`dist/embed/biq-onboard.js` served at `/embed/biq-onboard.js`) | Browser session cookie + host `biq-app` proxy (`BIQ_EMBED_JWT_SECRET`, `BIQ_INTERNAL_TOKEN`) | Standalone calls only `/api/auth/*` and `/api/onboarding/clubs`; shell-hosted calls `biq-app` (`/api/onboarding/*`, `/api/clubs/*`, `/api/context/v1/*`, `/api/auth/*`, `/api/org/*`, `/api/club-checklist/*`, `/api/director-smart/v1/*`, `/api/preferences/last-club`, `/api/m/player/*`); uses `shellHeader` v2 + `.onboard-subhead` fallback | Renders entry workspace selector, personal teams panel, Mi Club identity/theme editor, team/roster editors, member roles, and profile |
| `biq-onboard` FastAPI BFF | GCP Cloud Run (`biq-onboard`, `biq-onboard-staging`) | `BIQ_INTERNAL_TOKEN` (`BIQ_INTERNAL_TOKEN_VERSION`), `BIQ_EMBED_JWT_SECRET`, `BIQ_ONBOARD_USER`, `BIQ_ONBOARD_PASSWORD`, `BIQ_ONBOARD_SESSION_SECRET`, `BIQ_ONBOARD_S2S_SECRET`, `BIQ_THEME_JOB_RESULT_TOKEN` (`BIQ_THEME_JOB_RESULT_TOKEN_VERSION`) | `SessionMiddleware` (`BIQ_ONBOARD_HTTPS_ONLY=1`), `CORSMiddleware` (`BIQ_ONBOARD_EMBED_ALLOW_ORIGIN`), private VPC egress in production (`BIQ_APP_PRIVATE_NETWORK`, `BIQ_APP_PRIVATE_SUBNET`); excluded from `/api/m/onboard/*` gateway | Serves embed bundle plus `/api/auth/*`, `/api/onboarding/*`, `/api/admin/*`, and `/api/ops/*` S2S/admin endpoints |
| Firestore | GCP Firestore | Cloud Run runtime SA (`GCP_RUNTIME_SA` in prod, Compute Engine default SA in staging); GitHub WIF deployer uses `GCP_DEPLOYER_SA` | CI uses memory stores (`BIQ_ORG_STORE=memory`, `BIQ_ROLES_STORE=memory`) and fail-closed `update_club` provenance tests | Persists clubs, teams, rosters, users, roles, invitations, and theme state |
| Cloud Tasks + Branding Job | GCP Cloud Tasks & Cloud Run Job (`club-theme-generation`) | `GCP_TASK_INVOKER_SA` (`biq-task-invoker`) with `roles/run.jobsExecutorWithOverrides`, callback secret `BIQ_THEME_JOB_RESULT_TOKEN` (`BIQ_THEME_JOB_RESULT_TOKEN_VERSION`) | Verified fail-closed in `deploy.yml`; runtime SA holds `roles/cloudtasks.enqueuer` and `roles/iam.serviceAccountUser` | Extracts club logo and color theme proposals asynchronously and posts results to `POST /api/admin/clubs/{club_id}/theme/result` |
| Upstream BasketIQ Services | Cloud Run (`BIQ_APP_URL`, `BIQ_METHODOLOGY_URL`, `BIQ_SEASON_PLAN_URL`) | `BIQ_INTERNAL_TOKEN`, `BIQ_ONBOARD_S2S_SECRET` | `biq-app` (`onboard_proxy.py`, `entry_client.py`) proxies S2S to `biq-onboard`; `biq-onboard` calls `biq-app` (`X-Internal-Token`) at `POST /api/ops/club-teams/v1`, `POST /api/ops/ai-consumption/v1/identity/{begin|.../finish}`, and `POST /internal/email/invite` | Context activation, atomic club-team writes, identity AI quota receipts, invite email delivery, methodology/planning status summaries, and logout |

### Functionality → System Call Matrix

| Functionality / User Flow | Entry Point | Target System | When Called / Trigger | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| Unified mobile top bar & Chrome handoff | `BiqOnboardApp._syncShellHeader()` | `biq-app` `el.shellHeader` v2 | On `render()`, `connectedCallback()`, `biq-locale:changed`, and route/subscreen changes | Publishes header titles, subtitles, back navigation (`_sectionBack()`, `_requestEditorClose()`), `hideBottomNav` on editors, and resets chrome in `spaces`/no-club |
| Club identity & theme generation | `loadThemeData()`, `wireEvents()` -> `GET /api/clubs/{clubId}/theme`, `POST .../theme/generate`, `PUT .../logo{,/upload}`, `PUT`/`DELETE .../theme`, `retry`, `activate`, `deactivate`, `logo-rights` | `biq-app` (`onboard_proxy.py`) -> `biq-onboard` `/api/admin/clubs/{club_id}/theme/*` -> Cloud Tasks / Job + `biq-app` `/api/ops/ai-consumption/v1/identity/*` | Reading, generating, retrying, uploading logo, manually saving, activating, deactivating, or reverting club themes | Triggers async website theme extraction with AI consumption accounting and posts job results via `BIQ_THEME_JOB_RESULT_TOKEN` |
| Team, roster autosave & club import | `_renderTeamEditScreen()`, `_requestEditorClose()`, `wireTeamsEvents()` / `openClubImport()` | `biq-app` `/api/clubs/{clubId}/teams` & `PUT .../teams/{teamId}`, `/api/org/club-roster/transfer`, `/api/club-checklist/{clubId}/teams-setup/confirm`, `/api/director-smart/v1/*` (`biq-onboard` `/api/admin/clubs/{club_id}/import/commit`), `/api/context/v1/personal-teams/{id}/roster`, `biq-player` `/api/m/player/*` (`biq-onboard` -> `biq-app` `/api/ops/club-teams/v1`) | Editing club/personal rosters, transferring players, confirming team setup, importing club staff/roster (`club-import/*`), or editing birth dates | Flushes serialized save queues cleanly and persists club/personal rosters and AI imports |
| Member invitations & roles | `wireMembersEvents()`, `_renderMemberEditScreen()` | `biq-app` `/api/clubs/{clubId}/invite`, `/users*`, `/roles*` (`onboard_proxy.py` -> `biq-onboard` `/api/admin/clubs/{club_id}/*`; direct admin S2S `/api/admin/clubs/{club_id}/invitations*`) -> `biq-app` `/internal/email/invite` | Issuing invitations or managing club staff roles and activation status | Administers club staff memberships, role permissions, and invite delivery |
| Guided workspace switcher & logout | `renderEntryStep()`, `_entryLogout()`, `renderClubStep()`, `wireClubStepEvents()` | `el.requestLogout`, `biq-app` `/api/context/v1/*` (including `/invitations*` -> `biq-onboard` `/api/ops/invitations*`), `/api/auth/*`, `/api/onboarding/*`, `/api/preferences/last-club` | Switching personal/club contexts, standalone club selection/creation, previewing invitations, or signing out | Loads multi-context bootstrap entries, previews/redeems invitations, persists last club, activates selected space, or signs out |

---

## View 2 — Delivery & Dev/AI Automation Infrastructure

```mermaid
flowchart LR
  PR["Pull Request / Push to main"] --> Pick["ci.yml: pick (self-hosted runner routing)"]
  Pick --> Frontend["ci.yml: frontend (typecheck & build:lib)"]
  Frontend --> Staff["ci.yml: staff-browser (Playwright personal-staff)"]
  Pick --> Server["ci.yml: server (biq-core from GAR & pytest)"]
  Frontend --> Test["ci.yml: test (frontend & server status aggregator)"]
  Server --> Test
  PR --> IdentityVal["identity-validation.yml (fake AI branding browser test)"]
  PR --> DeployTest["deploy-staging.yml: test (pytest server/tests & AI guard)"]
  PushMain["Push to main (non-PR)"] --> DeployStage["deploy-staging.yml: test -> staging -> deploy.yml (staging Cloud Run)"]
  Release["GitHub Release Published"] --> DeployProd["deploy-production.yml -> deploy.yml (production Cloud Run)"]
  Manual["Manual dispatch"] --> Testers["mobile-tester-invites.yml (Play, TestFlight & Resend)"]
```

### Automation & Pipeline Matrix

| Workflow / Script | Trigger / Schedule | External Systems Called | Purpose |
| :--- | :--- | :--- | :--- |
| `.github/workflows/ci.yml` | `pull_request` and `push` to `main` (excluding docs/Markdown) | GitHub Actions self-hosted runners, Google Artifact Registry (WIF for `biq-core[org]`) | `frontend` typechecks/builds `app/`, `staff-browser` runs Playwright `tests/personal-staff.test.mjs` (`continue-on-error: true`), `server` runs `pytest`, and `test` aggregates `frontend` + `server` results |
| `.github/workflows/identity-validation.yml` | `pull_request` (frontend identity paths), `push` on mission branch, `workflow_dispatch` | GitHub self-hosted development runner (`BIQ_IDENTITY_AI=fake`) | Runs non-deploy browser verification for club identity flows with fake AI |
| `.github/workflows/deploy-staging.yml` | `pull_request` (`test` job only), `push` to `main` (`paths-ignore: ['docs/**', '**/*.md']`), `workflow_call`, `workflow_dispatch` | `.github/workflows/deploy.yml` (non-PR `refs/heads/main` only), GCP Cloud Build, GAR, Secret Manager, Cloud Run (`staging`) | Runs `pytest server/tests -q` + `test_ci_ai_guard.py`; on push to `main` deploys staging container and checks `/health` |
| `.github/workflows/deploy-production.yml` | GitHub `release` (`published`, non-prerelease) | `.github/workflows/deploy.yml`, Production GAR (`scripts/copy_admitted_release_image.sh`), Cloud Run (`production`) | Deploys admitted release digest with `DEPLOY-PRODUCTION` guard and private VPC egress |
| `.github/workflows/deploy.yml` | Reusable `workflow_call` & `workflow_dispatch` (`candidate_pr` supported via `--no-traffic --tag pr-...`) | GCP IAM, Cloud Tasks, Cloud Build, Secret Manager, Cloud Run | Shared fail-closed build, IAM verification, deployment (including `candidate_pr` preview tags), and health-check workflow |
| `.github/workflows/mobile-tester-invites.yml` | `workflow_dispatch` | GCP Secret Manager, Google Cloud Storage (`INVITE_LEDGER_BUCKET`), Google Play Developer API (`androidpublisher.googleapis.com`), App Store Connect / TestFlight (`api.appstoreconnect.apple.com`), Resend (`api.resend.com`) | Dispatches invited mobile tester builds for `staging` or `pro` environments |
