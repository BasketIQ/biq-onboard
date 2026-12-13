import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { createServer } from 'http';
import { readFileSync, existsSync } from 'fs';
import { join, dirname, resolve } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = resolve(__dirname, '..');
const REPO_ROOT = resolve(APP_ROOT, '..');
const DIST_EMBED = join(REPO_ROOT, 'dist', 'embed', 'biq-onboard.js');

if (!existsSync(DIST_EMBED)) {
  throw new Error('Build output not found. Run `npm run build:lib` first.');
}

const bundle = readFileSync(DIST_EMBED, 'utf-8');
let server;
let port = 0;

const HARNESS = `<!doctype html>
<html lang="es-ES">
<head>
  <meta charset="utf-8">
  <title>Onboard shellHeader v2</title>
  <style>
    :root {
      --biq-surface-1: #ffffff;
      --biq-surface-2: #f1f5f9;
      --biq-line: #cbd5e1;
      --biq-text: #0f172a;
      --biq-muted: #475569;
      --biq-shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.06);
      --biq-shell-chrome-top: 56px;
    }
    body { margin: 0; font-family: system-ui, sans-serif; }
  </style>
</head>
<body>
  <biq-onboard-app id="app"></biq-onboard-app>
  <script>
    window.__hdrConfigs = [];
    window.__hdrResets = 0;
    const el = document.getElementById('app');
    el.shellHosted = true;
    el.shellHeader = {
      version: 2,
      set(cfg) { window.__hdrConfigs.push(cfg); window.__lastHdrCfg = cfg; },
      reset() { window.__hdrResets += 1; },
    };
  </script>
  <script type="module" src="/embed/biq-onboard.js"></script>
</body>
</html>`;

const TEAMS = [
  { id: 't1', club_id: 'club1', name: 'Junior Femenino', category: 'junior', gender: 'F', label: '', archived: false, players: [{ name: 'Ana García', number: 7 }] },
];
const MEMBERS = [
  { id: 'u1', display_name: 'Ana Pérez', email: 'ana@club.es', role: 'coach', roles: ['coach'], status: 'active' },
];
const PERSONAL_TEAMS = [
  {
    team_id: 'pt1',
    name: 'Personal Infantil',
    category_key: 'infantil',
    category_label: 'Infantil',
    gender: 'X',
    age_band: '',
    section_applicability: 'all',
    timezone: 'Europe/Madrid',
    season: '2026-27',
    archived: false,
    team_revision: 1,
  },
];

test.before(async () => {
  server = createServer((req, res) => {
    if (req.url === '/embed/biq-onboard.js') {
      res.writeHead(200, { 'Content-Type': 'text/javascript' });
      res.end(bundle);
      return;
    }
    res.writeHead(200, { 'Content-Type': 'text/html' });
    res.end(HARNESS);
  });
  await new Promise((r) => server.listen(0, r));
  port = server.address().port;
});

test.after(async () => {
  await new Promise((r) => server.close(r));
});

async function newPage(browser) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await page.route('**/api/**', async (route) => {
    const u = route.request().url();
    const method = route.request().method();
    const json = (data, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(data),
    });
    if (u.includes('/api/context/v1/bootstrap')) {
      return json({
        schema_version: '1',
        state: 'context_selection_required',
        account_id: 'acc-1',
        identity_verified: true,
        active: { owner_scope: { kind: 'club', club_id: 'club1' } },
        contexts: [{ kind: 'club', owner_scope: { kind: 'club', club_id: 'club1' }, name: 'CB BasketIQ' }],
        entry_actions: { 'club.create': { allowed: true }, 'personal.enter': { allowed: true } },
      });
    }
    if (u.includes('/api/context/v1/invitations') && method === 'GET') {
      return json({ invitations: [] });
    }
    if (u.includes('/api/context/v1/personal-teams/pt1/roster') && method === 'GET') {
      return json({
        schema_version: '1.0',
        context_id: 'ctx-p1',
        context_epoch: 1,
        owner_scope: { kind: 'personal', workspace_id: 'ws1', account_id: 'acc-1' },
        team: { id: 'pt1', name: 'Personal Infantil', competitive_level: 'local', players: [], team_revision: 1 },
      });
    }
    if (u.includes('/api/context/v1/personal-teams') && method === 'GET') {
      return json({ teams: PERSONAL_TEAMS });
    }
    if (u.includes('/api/clubs/club1/theme') && method === 'GET') {
      return json({ theme: null, themeJob: null });
    }
    if (u.includes('/api/clubs/club1/teams/t1') && method === 'GET') {
      return json({
        id: 't1', club_id: 'club1', name: 'Junior Femenino', category: 'junior', gender: 'F',
        competitive_level: 'regional', players: [{ name: 'Ana García', number: 7 }],
        permissions: { edit: true }, revision: 1,
      });
    }
    if (u.includes('/api/org/my-teams')) return json({ ok: true, selected: [], catalog: TEAMS });
    if (u.includes('/team-seeding')) return json({ ok: true, team_seeding_job: { status: 'done' } });
    if (u.match(/\/teams$/) && method === 'GET') return json({ teams: TEAMS, total: TEAMS.length });
    if (u.match(/\/users$/) && method === 'GET') return json(MEMBERS);
    if (u.match(/\/roles$/) && method === 'GET') return json({ assignments: [] });
    return json({ ok: true });
  });
  await page.goto(`http://127.0.0.1:${port}/`);
  await page.waitForFunction(() => !!document.getElementById('app')?.shadowRoot, { timeout: 10000 });
  return page;
}

test('BiqOnboardApp shellHeader v2 suppresses .onboard-subhead, docks .onboard-nav sticky, wires editors/personal/spaces/EN/disconnect, and keeps !v2 fallback', async () => {
  const browser = await chromium.launch();
  try {
    const page = await newPage(browser);

    // 1. Club tabs (club-details, teams, members, profile)
    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.org = { club: { id: 'club1', name: 'CB BasketIQ' }, role: 'administrator' };
      el.user = 'admin1';
    });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('.onboard-nav'));
    const clubState = await page.evaluate(() => {
      const el = document.getElementById('app');
      const sr = el.shadowRoot;
      const appDiv = sr.querySelector('.onboard-app');
      const nav = sr.querySelector('.onboard-nav');
      const cs = getComputedStyle(nav);
      return {
        hasShellHostedClass: appDiv.classList.contains('shell-hosted'),
        subheadCount: sr.querySelectorAll('[data-section-subhead]').length,
        navPosition: cs.position,
        navTop: cs.top,
        overflowX: document.documentElement.scrollWidth > window.innerWidth,
        cfg: window.__lastHdrCfg,
      };
    });
    assert.equal(clubState.hasShellHostedClass, true);
    assert.equal(clubState.subheadCount, 0);
    assert.equal(clubState.navPosition, 'sticky');
    assert.equal(clubState.navTop, '56px');
    assert.equal(clubState.overflowX, false);
    assert.equal(clubState.cfg.title, 'Mi Club');
    assert.equal(clubState.cfg.subtitle, 'CB BasketIQ');
    assert.equal(clubState.cfg.leading, 'back');
    assert.equal(clubState.cfg.backTarget, '#/');
    assert.equal(clubState.cfg.hideBottomNav, false);

    // Switch to members & profile: still no stacked .onboard-subhead
    for (const tab of ['members', 'profile']) {
      await page.evaluate((t) => { document.getElementById('app').route = t; }, tab);
      await page.waitForFunction((t) => document.getElementById('app').shadowRoot.querySelector(`.onboard-nav-item[data-nav="${t}"].active`), tab);
      const tabInfo = await page.evaluate(() => ({
        subheadCount: document.getElementById('app').shadowRoot.querySelectorAll('[data-section-subhead]').length,
        title: window.__lastHdrCfg.title,
        backTarget: window.__lastHdrCfg.backTarget,
        hideBottomNav: window.__lastHdrCfg.hideBottomNav,
      }));
      assert.equal(tabInfo.subheadCount, 0);
      assert.equal(tabInfo.title, 'Mi Club');
      assert.equal(tabInfo.backTarget, '#/');
      assert.equal(tabInfo.hideBottomNav, false);
    }

    // 2. Team edit subscreen hides .onboard-nav + sets hideBottomNav: true + clears ?edit= on back
    await page.evaluate(() => {
      location.hash = '#/onboard/teams?edit=t1';
      document.getElementById('app').route = 'teams?edit=t1';
    });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('[data-edit-modal]'));
    const editState = await page.evaluate(() => {
      const sr = document.getElementById('app').shadowRoot;
      return {
        navCount: sr.querySelectorAll('.onboard-nav').length,
        subheadCount: sr.querySelectorAll('[data-section-subhead]').length,
        title: window.__lastHdrCfg.title,
        subtitle: window.__lastHdrCfg.subtitle,
        hideBottomNav: window.__lastHdrCfg.hideBottomNav,
      };
    });
    assert.equal(editState.navCount, 0);
    assert.equal(editState.subheadCount, 0);
    assert.equal(editState.title, 'Mi Club: Equipos');
    assert.equal(editState.subtitle, 'Junior Femenino');
    assert.equal(editState.hideBottomNav, true);

    await page.evaluate(() => { window.__lastHdrCfg.onBack(); });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('.onboard-nav'));
    const afterTeamBack = await page.evaluate(() => ({
      hash: location.hash,
      hideBottomNav: window.__lastHdrCfg.hideBottomNav,
    }));
    assert.equal(afterTeamBack.hash, '#/onboard/teams');
    assert.equal(afterTeamBack.hideBottomNav, false);

    // 3. Member edit subscreen + EN live switch
    await page.evaluate(() => { document.getElementById('app').route = 'members'; });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('[data-member-edit="u1"]'));
    await page.evaluate(() => {
      document.getElementById('app').shadowRoot.querySelector('[data-member-edit="u1"]').click();
    });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('[data-member-edit-screen]'));
    let memberEditCfg = await page.evaluate(() => ({
      subheadCount: document.getElementById('app').shadowRoot.querySelectorAll('[data-section-subhead]').length,
      title: window.__lastHdrCfg.title,
      subtitle: window.__lastHdrCfg.subtitle,
      hideBottomNav: window.__lastHdrCfg.hideBottomNav,
    }));
    assert.equal(memberEditCfg.subheadCount, 0);
    assert.equal(memberEditCfg.title, 'Mi Club: Miembros');
    assert.equal(memberEditCfg.subtitle, 'Ana Pérez');
    assert.equal(memberEditCfg.hideBottomNav, true);

    await page.evaluate(() => {
      document.getElementById('app').i18n = { locale: 'en' };
      window.dispatchEvent(new CustomEvent('biq-locale:changed'));
    });
    memberEditCfg = await page.evaluate(() => ({
      title: window.__lastHdrCfg.title,
      backLabel: window.__lastHdrCfg.backLabel,
    }));
    assert.equal(memberEditCfg.title, 'My Club: Members');
    assert.equal(memberEditCfg.backLabel, 'Back to Members');

    // Back from member edit restores members list and My Club title in EN
    await page.evaluate(() => { window.__lastHdrCfg.onBack(); });
    const afterMemberBack = await page.evaluate(() => ({
      title: window.__lastHdrCfg.title,
      hideBottomNav: window.__lastHdrCfg.hideBottomNav,
      hasEditScreen: !!document.getElementById('app').shadowRoot.querySelector('[data-member-edit-screen]'),
    }));
    assert.equal(afterMemberBack.hasEditScreen, false);
    assert.equal(afterMemberBack.title, 'My Club');
    assert.equal(afterMemberBack.hideBottomNav, false);

    // 4. Spaces selector resets owned shell header
    const resetsBeforeSpaces = await page.evaluate(() => window.__hdrResets);
    await page.evaluate(() => { document.getElementById('app').route = 'spaces'; });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('.onboard-clubstep'));
    const resetsAfterSpaces = await page.evaluate(() => window.__hdrResets);
    assert.equal(resetsAfterSpaces, resetsBeforeSpaces + 1);

    // 5. Personal workspace + personal team edit
    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.route = '';
      el.context = {
        context_id: 'ctx-p1',
        context_epoch: 1,
        owner_scope: { kind: 'personal', workspace_id: 'ws1', account_id: 'acc-1' },
        team_ids: ['pt1'],
        working_team_ids: ['pt1'],
        active_team_id: 'pt1',
      };
    });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('.entry-title'));
    const personalState = await page.evaluate(() => ({
      title: window.__lastHdrCfg.title,
      hideBottomNav: window.__lastHdrCfg.hideBottomNav,
      backTarget: window.__lastHdrCfg.backTarget,
    }));
    assert.equal(personalState.title, 'My personal space');
    assert.equal(personalState.hideBottomNav, false);
    assert.equal(personalState.backTarget, '#/');

    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('[data-personal-team-roster-open="pt1"]'));
    await page.evaluate(() => {
      document.getElementById('app').shadowRoot.querySelector('[data-personal-team-roster-open="pt1"]').click();
    });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('[data-edit-modal]'));
    const personalEdit = await page.evaluate(() => ({
      title: window.__lastHdrCfg.title,
      subtitle: window.__lastHdrCfg.subtitle,
      hideBottomNav: window.__lastHdrCfg.hideBottomNav,
    }));
    assert.equal(personalEdit.title, 'Personal Infantil');
    assert.equal(personalEdit.subtitle, 'Personal space');
    assert.equal(personalEdit.hideBottomNav, true);
    await page.evaluate(() => { window.__lastHdrCfg.onBack(); });
    await page.waitForFunction(() => !!document.getElementById('app').shadowRoot.querySelector('.entry-title'));
    assert.equal(await page.evaluate(() => window.__lastHdrCfg.hideBottomNav), false);

    // 6. Downgrades (!usesShellHeader via null, shellHosted=false) and disconnectedCallback reset header cleanly
    const resetsBeforeDowngrade = await page.evaluate(() => window.__hdrResets);
    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.context = null;
      el.route = 'members';
      el.i18n = { locale: 'es-ES' };
      el.org = { club: { id: 'club1', name: 'CB BasketIQ' }, role: 'administrator' };
    });
    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.shellHeader = null;
    });
    const fallbackState = await page.evaluate(() => ({
      resets: window.__hdrResets,
      subheadCount: document.getElementById('app').shadowRoot.querySelectorAll('[data-section-subhead]').length,
      navClassHasShellHosted: document.getElementById('app').shadowRoot.querySelector('.onboard-app').classList.contains('shell-hosted'),
    }));
    assert.equal(fallbackState.subheadCount, 1);
    assert.equal(fallbackState.navClassHasShellHosted, false);
    assert.equal(fallbackState.resets, resetsBeforeDowngrade + 1);

    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.shellHeader = {
        version: 2,
        set(cfg) { window.__hdrConfigs.push(cfg); window.__lastHdrCfg = cfg; },
        reset() { window.__hdrResets += 1; },
      };
    });
    assert.equal(
      await page.evaluate(() => document.getElementById('app').shadowRoot.querySelectorAll('[data-section-subhead]').length),
      0,
    );
    await page.evaluate(() => {
      document.getElementById('app').shellHosted = false;
    });
    const hostedFalseState = await page.evaluate(() => ({
      resets: window.__hdrResets,
      subheadCount: document.getElementById('app').shadowRoot.querySelectorAll('[data-section-subhead]').length,
      navClassHasShellHosted: document.getElementById('app').shadowRoot.querySelector('.onboard-app').classList.contains('shell-hosted'),
    }));
    assert.equal(hostedFalseState.subheadCount, 1);
    assert.equal(hostedFalseState.navClassHasShellHosted, false);
    assert.equal(hostedFalseState.resets, resetsBeforeDowngrade + 2);

    await page.evaluate(() => {
      const el = document.getElementById('app');
      el.shellHosted = true;
      el.shellHeader = {
        version: 2,
        set(cfg) { window.__hdrConfigs.push(cfg); window.__lastHdrCfg = cfg; },
        reset() { window.__hdrResets += 1; },
      };
      el.remove();
    });
    const disconnectResets = await page.evaluate(() => window.__hdrResets);
    assert.equal(disconnectResets, resetsBeforeDowngrade + 3);
  } finally {
    await browser.close();
  }
});
