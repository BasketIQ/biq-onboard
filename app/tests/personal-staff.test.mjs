import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { chromium } from 'playwright';

const bundle = readFileSync(new URL('../../dist/embed/biq-onboard.js', import.meta.url));
let browser;
let server;
let origin;
before(async () => {
  server = createServer((request, response) => {
    response.setHeader('Content-Type', request.url === '/embed.js' ? 'text/javascript' : 'text/html');
    const lang = request.url === '/embed.js' ? 'es-ES' : new URL(request.url, 'http://localhost').searchParams.get('lang') || 'es-ES';
    response.end(request.url === '/embed.js' ? bundle
      : `<!doctype html><html lang="${lang}"><meta charset="utf-8"><biq-personal-staff></biq-personal-staff><script type="module" src="/embed.js"></script></html>`);
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  origin = `http://127.0.0.1:${server.address().port}`;
  try { browser = await chromium.launch({ headless: true }); }
  catch (error) { await new Promise(resolve => server.close(resolve)); throw error; }
});
after(async () => {
  await browser?.close();
  server?.closeAllConnections();
  if (server?.listening) await new Promise(resolve => server.close(resolve));
});

const initial = () => ({
  teams: [{ team_id: 'team-one', name: 'Infantil Azul' }],
  invitations: [],
  directory: {
    name: 'Infantil Azul',
    grant: { account_id: 'owner', owner_account_id: 'owner', generation: 1, plan_state: 'premium', archived: false },
    members: [
      { account_id: 'owner', generation: 1, revision: 1, display_name: 'Entrenadora Ana', premium_access_enabled: true },
      { account_id: 'guest', generation: 2, revision: 1, display_name: 'Entrenador Luis', premium_access_enabled: false },
    ],
    invitations: [], transfer: null,
  },
});

async function scenario(state, command, fn, width = 390, lang = 'es-ES') {
  const context = await browser.newContext({ viewport: { width, height: 844 } });
  const page = await context.newPage();
  const operations = [];
  try {
    await page.route('**/api/context/v1/personal-staff/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname.split('/personal-staff')[1];
      if (request.method() === 'GET') {
        const payload = path === '/teams' ? { teams: state.teams }
          : path === '/invitations' ? { invitations: state.invitations } : state.directory;
        return route.fulfill({ json: payload });
      }
      const body = request.postDataJSON();
      operations.push({ path, body, method: request.method() });
      return route.fulfill({ json: await command(path, body, state) });
    });
    await page.goto(`${origin}?lang=${encodeURIComponent(lang)}`);
    await page.getByRole('heading', { name: lang === 'en' ? 'Team staff' : 'Staff del equipo' }).waitFor();
    await fn(page, operations);
  } finally { await context.close(); }
}

test('failed email leaves a durable invitation with resend and original expiry', async () => {
  const state = initial();
  const expires = 1_900_000_000;
  await scenario(state, async (path, body) => {
    if (path.endsWith('/invitations')) {
      assert.match(body.operation_id, /^[a-f0-9-]{36}$/);
      assert.equal(body.email, 'new@example.test');
      const invitation = { invitation_id: 'invite-one', email: body.email, expires_at: expires, mail_delivery_state: 'failed' };
      state.directory.invitations = [invitation];
      return invitation;
    }
    assert.equal(path, '/invitations/resend');
    assert.equal(body.invitation_id, 'invite-one');
    state.directory.invitations[0].mail_delivery_state = 'sent';
    return state.directory.invitations[0];
  }, async (page, operations) => {
    await page.getByLabel('Correo del entrenador').fill('new@example.test');
    await page.getByRole('button', { name: 'Invitar al staff', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: 'Invitación guardada' }).waitFor();
    await page.getByRole('button', { name: 'Reenviar', exact: true }).click();
    await page.getByText('sent', { exact: true }).waitFor();
    assert.equal(state.directory.invitations[0].expires_at, expires);
    assert.equal(operations.length, 2);
  });
});

test('account entry accepts pending staff without sending an actor or locator', async () => {
  const state = initial();
  state.teams = [];
  state.invitations = [{ invitation_id: 'invite-one', team_id: 'team-one', name: 'Infantil Azul', expires_at: 1_900_000_000 }];
  await scenario(state, async (path, body) => {
    assert.equal(path, '/invitations/accept');
    assert.deepEqual(body, { invitation_id: 'invite-one' });
    state.invitations = [];
    state.teams = [{ team_id: 'team-one', name: 'Infantil Azul' }];
    state.directory.grant.account_id = 'guest';
    state.directory.grant.generation = 2;
    return { team_id: 'team-one', generation: 2, premium_access_enabled: false };
  }, async (page, operations) => {
    await page.getByRole('button', { name: 'Aceptar invitación', exact: true }).click();
    await page.getByRole('button', { name: 'Salir del equipo', exact: true }).waitFor();
    assert.equal(operations.length, 1);
    assert.equal(await page.getByRole('checkbox', { name: 'Permitir Premium y Smart' }).count(), 0);
  }, 1280);
});

test('owner permission uses current generation and revision; transfer stays pending', async () => {
  const state = initial();
  await scenario(state, async (path, body) => {
    if (path.endsWith('/permission')) {
      assert.deepEqual(body, { account_id: 'guest', generation: 2, expected_revision: 1, enabled: true });
      state.directory.members[1].premium_access_enabled = true;
      state.directory.members[1].revision++;
      return state.directory.members[1];
    }
    assert.equal(path, '/teams/team-one/transfers');
    assert.equal(body.account_id, 'guest');
    state.directory.transfer = { transfer_id: 'transfer-one', to_account_id: 'guest' };
    return state.directory.transfer;
  }, async (page, operations) => {
    await page.getByRole('checkbox', { name: 'Permitir Premium y Smart' }).check();
    await page.waitForFunction(() => !document.querySelector('biq-personal-staff [data-permission]')?.disabled);
    await page.getByRole('button', { name: 'Proponer transferencia', exact: true }).click();
    await page.getByText('Transferencia de propiedad pendiente de aceptación.').waitFor();
    assert.equal(await page.getByRole('button', { name: 'Aceptar propiedad', exact: true }).count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Salir del equipo', exact: true }).count(), 0);
    assert.equal(state.directory.grant.owner_account_id, 'owner');
    assert.equal(operations.length, 2);
  });
});

test('courtesy exposes ordinary work but no invitation form or consumption permission for guests', async () => {
  const state = initial();
  state.directory.grant.plan_state = 'grace';
  state.directory.grant.account_id = 'guest';
  await scenario(state, async () => assert.fail('No automatic mutation is allowed'), async page => {
    await page.getByText(/Cortesía: trabajo ordinario/).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Invitar al staff', exact: true }).count(), 0);
    assert.equal(await page.getByRole('checkbox', { name: 'Permitir Premium y Smart' }).count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Salir del equipo', exact: true }).count(), 1);
  });
});

test('English renders Coach, staff actions and Smart permission without overflow', async () => {
  const state = initial();
  state.directory.grant.plan_state = 'free';
  await scenario(state, async () => assert.fail('No automatic mutation is allowed'), async page => {
    await page.getByRole('heading', { name: 'Team staff' }).waitFor();
    await page.getByText('Coach', { exact: true }).waitFor();
    await page.getByRole('checkbox', { name: 'Allow Premium and Smart' }).waitFor();
    await page.getByRole('button', { name: 'Refresh staff', exact: true }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= 1280));
  }, 1280, 'en');
});


for (const lang of ['es-ES','en']) test(`continuation selects the exact team and member without performing a command (${lang})`, async () => {
  const state = initial();
  state.teams.unshift({team_id:'other',name:'Other team'});
  await scenario(state, async () => {throw new Error('Navigation must not write');}, async (page, operations) => {
    await page.locator('biq-personal-staff').evaluate(el => {
      const next = el.cloneNode(false);
      next.setAttribute('target-team','team-one');
      next.setAttribute('target-action','permission');
      next.setAttribute('target-resource','guest');
      el.replaceWith(next);
    });
    await page.locator('[data-permission="guest"][data-continuation-active]').waitFor();
    assert.equal(await page.locator('[data-team]').inputValue(),'team-one');
    assert.equal(operations.length,0);
    await page.locator('biq-personal-staff').evaluate(el => {
      const next=el.cloneNode(false);next.setAttribute('target-resource','revoked');el.replaceWith(next);
    });
    await page.getByRole('alert').waitFor();
    assert.equal(await page.locator('[data-permission]').count(),0);
    assert.equal(operations.length,0);
  },390,lang);
});

// Mount the actual parent too. A successful membership alone does not select a team.
async function invitationPage(t, { lang = 'es', named = false, reject = false, failSave = false, panel = false, wrongTeam = false, width = 390 } = {}) {
  const page = await browser.newPage({ viewport: { width, height: 844 } });
  t.after(() => page.close());
  page.setDefaultTimeout(4000);
  const writes = [];
  const active = { context_id: 'ctx', context_epoch: 7, owner_scope: { kind: 'personal' },
    personal_team_contract: 'personal_team/1.0', active_team_id: 'previous', work_mode: 'coach' };
  const invitation = { invitation_id: 'inv-2', team_id: 'invited', name: 'Azul', expires_at: 1900000000 };
  let accepted = false;
  await page.route('**/api/**', route => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace('/api/context/v1/', '');
    if (req.method() !== 'GET') writes.push([path, req.postDataJSON()]);
    const reply = (json, status = 200) => route.fulfill({ json, status });
    switch (path) {
      case 'bootstrap': return reply({ state: 'context_selection_required', account_id: 'guest',
        active: named ? active : null, contexts: [], entry_actions: {
          'personal.staff.manage': { allowed: true }, 'personal.enter': { allowed: true },
          'personal.team.create': { allowed: true },
        } });
      case 'workspaces': return reply({ schema_version: '1.0', entries: [{ kind: 'personal',
        owner_scope: { kind: 'personal' }, teams: named ? [{ id: 'previous', name: 'Rojo' }] : [] }] });
      case 'personal-staff/teams': case 'personal-teams': return reply({ teams: [] });
      case 'personal-staff/invitations': return reply({ invitations: accepted ? [] : [invitation] });
      case 'personal-staff/invitations/accept':
        if (reject) return reply({}, 403);
        accepted = true;
        return reply({ team_id: 'invited', generation: 1 });
      case '/api/auth/profile':
        if (req.method() === 'GET') return reply({ display_name: named ? 'Alex' : '  ' });
        if (failSave) { failSave = false; return reply({}, 503); }
        return reply(req.postDataJSON());
      case 'active': case 'activate': return reply({ context: active });
      case 'work-mode': return reply({ context: wrongTeam ? active : { ...active, active_team_id: 'invited' } });
      default: return reply({});
    }
  });
  await page.route(origin + '/invite', route => route.fulfill({ contentType: 'text/html',
    body: '<!doctype html><html lang="' + lang + '"><meta charset="utf-8"><body><script type="module" src="/embed.js"></script>' }));
  await page.goto(origin + '/invite');
  await page.evaluate(async context => {
    await customElements.whenDefined('biq-onboard-app');
    const app = document.createElement('biq-onboard-app');
    window.activated = [];
    window.addEventListener('biq-context:activated', e => window.activated.push(e.detail));
    if (context) app.context = context;
    app.user = 'guest';
    document.body.append(app);
  }, panel ? active : null);
  const accept = page.getByRole('button', { name: lang === 'es' ? 'Aceptar invitación' : 'Accept invitation', exact: true });
  await accept.click();
  return { page, writes };
}

for (const lang of ['es', 'en']) {
  for (const named of [false, true]) {
    test('staff acceptance opens invited Home, ' + lang + (named ? ', previous team' : ', name only'), async t => {
      const { page, writes } = await invitationPage(t, { lang, named });
      if (!named) {
        const name = page.getByLabel(lang === 'es' ? '¿Cómo quieres que te llamemos?' : 'What should we call you?');
        await name.waitFor();
        assert.equal(await page.locator('input').count(), 1);
        assert.equal(await page.locator('.guided-roles, [data-entry-personal-create]').count(), 0);
        await name.fill('  Alex Ruiz  ');
        await page.getByRole('button', { name: lang === 'es' ? 'Continuar' : 'Continue', exact: true }).click();
      }
      await page.waitForFunction(() => window.activated.length);
      assert.deepEqual(await page.evaluate(() => window.activated), [
        { kind: 'personal', club_id: null, team_id: 'invited', return_home: true },
      ]);
      assert.deepEqual(writes, [
        ['personal-staff/invitations/accept', { invitation_id: 'inv-2' }],
        ...(named ? [] : [['/api/auth/profile', { display_name: 'Alex Ruiz' }], ['activate', { kind: 'personal', session_focus: true }]]),
        ['work-mode', { mode: 'coach', team_id: 'invited', expected_context_id: 'ctx', expected_epoch: 7 }],
      ]);
    });
  }
}

test('staff acceptance from the active personal panel also selects the invited team', async t => {
  const { page, writes } = await invitationPage(t, { named: true, panel: true });
  await page.waitForFunction(() => window.activated.length);
  assert.deepEqual(writes.map(([path]) => path), ['personal-staff/invitations/accept', 'work-mode']);
  assert.equal(writes.at(-1)[1].team_id, 'invited');
});

test('failed acceptance never changes context', async t => {
  const { page, writes } = await invitationPage(t, { reject: true });
  await page.locator('biq-personal-staff [role=alert]').waitFor();
  assert.equal(writes.length, 1);
  assert.deepEqual(await page.evaluate(() => window.activated), []);
});

test('name validation and save retry preserve membership and do not replay acceptance', async t => {
  const { page, writes } = await invitationPage(t, { failSave: true });
  const input = page.locator('input[name=nickname]');
  const next = page.getByRole('button', { name: 'Continuar', exact: true });
  await input.fill('   ');
  await next.click();
  assert.equal(writes.length, 1);
  await input.fill('Alex');
  await next.click();
  await page.getByRole('alert').waitFor();
  assert.equal(await input.inputValue(), 'Alex');
  assert.equal(writes.length, 2);
  await next.click();
  await page.waitForFunction(() => window.activated.length);
  assert.deepEqual(writes.map(([path]) => path), ['personal-staff/invitations/accept', '/api/auth/profile',
    '/api/auth/profile', 'activate', 'work-mode']);
});

test('a different active team in the reply never opens the wrong Home', async t => {
  const { page, writes } = await invitationPage(t, { named: true, wrongTeam: true, width: 1280 });
  await page.getByRole('alert').waitFor();
  assert.equal(writes.length, 2);
  assert.deepEqual(await page.evaluate(() => window.activated), []);
  assert.equal(await page.locator('.guided-roles, [data-entry-personal-create]').count(), 0);
});

test('changing accounts retires the invitation and any unsaved name', async t => {
  const { page, writes } = await invitationPage(t, { width: 320 });
  await page.locator('#staff-name').fill('Alex');
  await page.evaluate(() => { document.querySelector('biq-onboard-app').user = 'other'; });
  await page.locator('.guided-roles').waitFor();
  assert.equal(await page.locator('#staff-name, [data-accept]').count(), 0);
  assert.equal(writes.length, 1);
  assert.deepEqual(await page.evaluate(() => window.activated), []);
});
