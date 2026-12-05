import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const API = '/api/v1/research/agent';
const TITLE = 'Technologiefrage zum historischen Research';
const ORIGINAL = 'Wie entwickeln sich Technologiewerte nach einem Rückgang?';
const BINDING = '/operations?researchIdea=idea-ief&researchDialogue=dialogue-ief&researchDialogueVersion=2&taskRun=run-ief&taskRunVersion=4';

async function setup(page: Page) {
  const idea = {
    id: 'idea-ief', version: 1, title: TITLE, originalText: ORIGINAL, status: 'DRAFT',
    dialogueId: 'dialogue-ief', hypothesis: null, uncertainties: [],
    experimentIds: [], experimentDraftIds: ['draft-ief'], evidence: [],
  };
  const writes: string[] = [];
  let dialogueVersion = 2;
  let runVersion = 4;
  let approvalRunVersion = 4;
  let approvalVersion = 1;
  let saved = false;
  await page.route('**' + API + '/**', route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(API.length);
    if (request.method() !== 'GET') writes.push(path);
    switch (path) {
      case '/ideas':
        if (request.method() === 'POST') {
          saved = true;
          return route.fulfill({ status: 201, json: idea });
        }
        return route.fulfill({ json: { items: saved ? [idea] : [], nextCursor: null } });
      case '/ideas/idea-ief':
        return route.fulfill({ json: idea });
      case '/dialogues/dialogue-ief':
        return route.fulfill({ json: {
          id: 'dialogue-ief', version: dialogueVersion, ideaId: idea.id, ideaVersion: 1, turns: [],
          nextCursor: null, confirmedHypothesis: null, confirmedFields: [], confirmedAssumptions: [],
        } });
      case '/runs/run-ief':
        return route.fulfill({ json: {
          runId: 'run-ief', version: runVersion, state: 'WAITING_FOR_INPUT',
          ideaId: idea.id, dialogueId: idea.dialogueId, dialogueVersion: 2,
        } });
      case '/runs/run-approval':
        return route.fulfill({ json: {
          runId: 'run-approval', version: 4, state: 'WAITING_FOR_APPROVAL', approvalId: 'approval-ief',
        } });
      case '/approvals/approval-ief':
        return route.fulfill({ json: {
          approvalId: 'approval-ief', approvalVersion, state: 'PENDING', question: 'Gebundene Freigabe prüfen',
          hypothesis: ORIGINAL, assumptions: [], evidence: [], bindingHash: 'synthetic-approval',
          binding: { runId: 'run-approval', runVersion: approvalRunVersion, experimentId: 'experiment-ief' },
        } });
      case '/providers':
        return route.fulfill({ json: { items: [], nextCursor: null } });
      default:
        return route.fulfill({ status: 404, json: { code: 'RESOURCE_NOT_FOUND' } });
    }
  });
  await page.request.post('/__test/reset');
  await page.goto('/operations');
  await page.getByLabel('Aktivierungscode').fill('synthetic-local-activation-code-000001');
  await page.getByRole('button', { name: 'Sitzung aktivieren' }).click();
  return {
    writes,
    advancedDialogue: () => { dialogueVersion = 3; },
    advancedRun: () => { runVersion = 5; },
    advancedApprovalRun: () => { approvalRunVersion = 5; },
    advancedApproval: () => { approvalVersion = 2; },
    companion: page.locator('atl-agent-companion'),
  };
}

test('Research compose consumes its entry marker after local save and reopens the exact saved idea', async ({ page }) => {
  const { companion, writes } = await setup(page);
  await page.goto('/operations?researchCompose=1');
  await companion.getByLabel('Titel', { exact: true }).fill(TITLE);
  await companion.getByLabel('Forschungsfrage', { exact: true }).fill(ORIGINAL);
  await companion.getByRole('button', { name: 'Forschungsfrage speichern' }).click();
  await expect(page).toHaveURL(/\/operations\?researchIdea=idea-ief$/);
  await expect(companion.getByRole('link', { name: 'Entwurf draft-ief im Quant Lab öffnen' }))
    .toHaveAttribute('href', '/operations?researchIdea=idea-ief&quantExperiment=draft-ief');
  await page.reload();
  await expect(companion.getByRole('heading', { name: TITLE, exact: true })).toBeVisible();
  expect(writes).toEqual(['/ideas']);
});

test('a task continuation verifies run, idea and dialogue revisions before exposing the dialog', async ({ page }) => {
  const { advancedDialogue, advancedRun, companion, writes } = await setup(page);
  await page.goto(BINDING);
  await expect(companion.getByRole('heading', { name: TITLE, exact: true })).toBeVisible();
  await expect(companion.getByRole('link', { name: 'Entwurf draft-ief im Quant Lab öffnen' }))
    .toHaveAttribute('href', '/operations?researchIdea=idea-ief&quantExperiment=draft-ief');
  await page.reload();
  await expect(companion.getByRole('heading', { name: TITLE, exact: true })).toBeVisible();
  advancedDialogue();
  await page.reload();
  await expect(companion.getByRole('alert')).toContainText('Der gebundene Researchstand hat sich geändert');
  await expect(companion.getByRole('heading', { name: TITLE, exact: true })).toHaveCount(0);
  advancedRun();
  const readPaths: string[] = [];
  page.on('request', request => readPaths.push(new URL(request.url()).pathname));
  await page.reload();
  await expect(companion.getByRole('alert')).toContainText('Der gebundene Researchstand hat sich geändert');
  expect(readPaths).not.toContain(API + '/dialogues/dialogue-ief');
  expect(writes).toEqual([]);
});

test('incomplete task links and stale approval bindings do not open a decision', async ({ page }) => {
  const { advancedApprovalRun, advancedApproval, companion, writes } = await setup(page);
  await page.goto('/operations?researchApproval=approval-ief&taskRun=run-approval');
  await expect(page.getByRole('heading', { name: 'Link kann nicht sicher geöffnet werden' })).toBeVisible();
  await page.goto('/operations?researchApproval=approval-ief&researchApprovalVersion=1&taskRun=run-approval&taskRunVersion=4');
  await expect(companion.getByRole('heading', { name: 'Gebundene Freigabe prüfen' })).toBeVisible();
  await companion.getByText('Quant-Entscheidung treffen', { exact: true }).click();
  const decision = companion.getByRole('button', { name: 'Freigeben und Quant-Lauf starten' });
  await expect(decision).toBeEnabled();

  advancedApproval();
  await page.reload();
  await expect(companion.getByRole('alert')).toContainText('Der gebundene Researchstand hat sich geändert');
  await expect(decision).toHaveCount(0);

  advancedApprovalRun();
  await page.goto('/operations?researchApproval=approval-ief&researchApprovalVersion=2&taskRun=run-approval&taskRunVersion=4');
  await expect(companion.getByRole('alert')).toContainText('Der gebundene Researchstand hat sich geändert');
  await expect(decision).toHaveCount(0);
  expect(writes).toEqual([]);
});
