import { inject } from '@angular/core';
import { Router, Routes } from '@angular/router';
import { readResearchSeed, researchSeedKeys } from './research/strategy-discovery/research-handoff';
const supervisor = () => import('./supervisor/supervisor.component').then(m => m.SupervisorComponent);
const strategyDiscovery = () => import('./research/strategy-discovery/strategy-discovery.component').then(m => m.StrategyDiscoveryComponent);
const taskCenter = () => import('./research/task-center/task-center.component').then(m => m.TaskCenterComponent);
const prototype = () => import('./experience/prototype.component').then(m => m.PrototypeComponent);
export const legacyKeys = ['researchIdea', 'researchApproval', 'researchReport', 'researchReportVersion', 'quantExperiment', 'quantBatch', 'quantReport', 'backtestAssessment', 'backtestRun', 'backtestReport', 'readinessAssessment'] as const;
export const researchTaskKeys = ['taskRun', 'taskRunVersion', 'researchDialogue', 'researchDialogueVersion', 'researchApprovalVersion'] as const;
const legacyId = /^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,159}$/;
const legacyVersion = /^[1-9]\d{0,8}$/;

export type ResearchTaskSelection =
  | { kind: 'dialogue'; runId: string; runVersion: number; ideaId: string; dialogueId: string; dialogueVersion: number }
  | { kind: 'approval'; runId: string; runVersion: number; approvalId: string; approvalVersion: number };

export function readResearchTaskSelection(params: URLSearchParams): ResearchTaskSelection | null {
  const values = (key: string, pattern: RegExp): string | null => {
    const value = params.get(key);
    return value !== null && params.getAll(key).length === 1 && pattern.test(value) ? value : null;
  };
  const runId = values('taskRun', legacyId);
  const version = values('taskRunVersion', legacyVersion);
  if (!runId || !version) return null;
  const runVersion = Number(version);
  const selected = legacyKeys.filter(key => params.has(key));
  if (selected.length !== 1) return null;

  if (selected[0] === 'researchIdea') {
    const ideaId = values('researchIdea', legacyId);
    const dialogueId = values('researchDialogue', legacyId);
    const dialogueVersion = values('researchDialogueVersion', legacyVersion);
    return ideaId && dialogueId && dialogueVersion && !params.has('researchApprovalVersion')
      ? { kind: 'dialogue', runId, runVersion, ideaId, dialogueId, dialogueVersion: Number(dialogueVersion) }
      : null;
  }

  const approvalId = values('researchApproval', legacyId);
  const approvalVersion = values('researchApprovalVersion', legacyVersion);
  return approvalId && approvalVersion && !params.has('researchDialogue') && !params.has('researchDialogueVersion')
    ? { kind: 'approval', runId, runVersion, approvalId, approvalVersion: Number(approvalVersion) }
    : null;
}

export function legacyLinkProblem(params: URLSearchParams, fragment: string): string | null {
  const hasSeed = researchSeedKeys.some(key => params.has(key));
  if (hasSeed && (!readResearchSeed(params) || legacyKeys.some(key => params.has(key)) ||
      params.has('researchCompose'))) return 'Der Quant-Entwurf benötigt eine eindeutige Strategieversion und ein Researchinstrument.';
  if (params.has('researchCompose') && (params.getAll('researchCompose').length !== 1 ||
      params.get('researchCompose') !== '1' || legacyKeys.some(key => params.has(key)))) return 'Der Research-Einstieg ist mehrdeutig.';
  if (researchTaskKeys.some(key => params.has(key)) && (hasSeed || params.has('researchCompose') ||
      !readResearchTaskSelection(params))) return 'Der Research-Auftrag benötigt seine vollständige Dialog- oder Freigabebindung.';
  const selected = legacyKeys.filter(key => params.has(key));
  if (selected.some(key => params.getAll(key).length !== 1 || !legacyId.test(params.get(key) ?? ''))) return 'Ungültige oder mehrfach gebundene Objektkennung. Bitte den ursprünglichen Link prüfen.';
  if (params.has('researchReportVersion') && (!params.has('researchReport') || !legacyVersion.test(params.get('researchReportVersion') ?? ''))) return 'Die Berichtversion benötigt einen eindeutigen Bericht und eine positive Versionsnummer.';
  if (params.has('researchReport') && !params.has('researchReportVersion')) return 'Der Researchbericht benötigt seine ursprüngliche Versionsbindung.';
  if (params.has('quantReport') && !params.has('quantBatch')) return 'Der Quantbericht benötigt seine ursprüngliche Batchbindung.';
  // Companion.quantLink and selectPaper preserve research provenance. These combinations
  // are supported by the existing read components, so retain every identity unchanged.
  const researchOrQuant = selected.some(k => k.startsWith('research') || k.startsWith('quant'));
  if ((params.has('readinessAssessment') && selected.length > 1) || (researchOrQuant && selected.some(k => k.startsWith('backtest')))) return 'Dieser Link enthält widersprüchliche Objektauswahlen. Bitte den ursprünglichen Link prüfen.';
  return null;
}
export const routes: Routes = [
  { path: '', pathMatch: 'full', loadComponent: supervisor, title: 'Daten und Betrieb · Agentic Trading Lab', canActivate: [route => {
    if ([...legacyKeys, ...researchSeedKeys, ...researchTaskKeys, 'researchCompose'].some(key => route.queryParamMap.has(key)) || route.fragment === 'alpaca-paper') {
      return inject(Router).createUrlTree(['/operations'], { queryParams: route.queryParams, fragment: route.fragment ?? undefined });
    }
    return true;
  }] },
  { path: 'operations', loadComponent: supervisor, title: 'Daten und Betrieb · Agentic Trading Lab' },
  { path: 'home', pathMatch: 'full', title: 'Mein Überblick · Agentic Trading Lab',
    loadComponent: () => import('./experience/personal-dashboard.component').then(m => m.PersonalDashboardComponent),
    canActivate: [route => route.queryParamMap.keys.length === 2 &&
      route.queryParamMap.getAll('context').length === 1 && route.queryParamMap.get('context') === 'DEMO' &&
      route.queryParamMap.getAll('demoRunId').length === 1 && route.queryParamMap.get('demoRunId') === 'prototype-demo-01'
      ? inject(Router).createUrlTree(['/prototype/home'], { queryParams: route.queryParams }) : true] },
  { path: 'activity', pathMatch: 'full', title: 'Aktivität · Agentic Trading Lab',
    loadComponent: () => import('./experience/activity-timeline.component').then(m => m.ActivityTimelineComponent) },
  { path: 'onboarding', loadComponent: () => import('./onboarding/onboarding.component').then(m => m.OnboardingComponent), title: 'Sicher einsteigen · Agentic Trading Lab' },
  { path: 'onboarding/demo/:runId', loadComponent: () => import('./onboarding/onboarding.component').then(m => m.OnboardingComponent), title: 'Gewähltes Demo-Cockpit · Agentic Trading Lab' },
  { path: 'portfolio', pathMatch: 'full', loadComponent: () => import('./portfolio/portfolio.component').then(m => m.PortfolioComponent), title: 'Mein Portfolio · Agentic Trading Lab' },
  { path: 'portfolio/insights', loadComponent: () => import('./portfolio-insights/portfolio-insights.component').then(m => m.PortfolioInsightsComponent), title: 'Portfolio verstehen · Agentic Trading Lab' },
  { path: 'strategies/trend-long-flat', pathMatch: 'full', redirectTo: ({ queryParams }) =>
    inject(Router).createUrlTree(['/prototype/strategies/trend-long-flat'], { queryParams }) },
  { path: 'strategies/:strategyId', loadComponent: strategyDiscovery, data: { screen: 'detail' }, title: 'Strategie verstehen · Agentic Trading Lab' },
  { path: 'strategies', pathMatch: 'full', loadComponent: strategyDiscovery, data: { screen: 'catalog' }, title: 'Strategien entdecken · Agentic Trading Lab' },
  { path: 'paper/orders/new', pathMatch: 'full', title: 'Paper-LIMIT-Anfrage · Agentic Trading Lab',
    loadComponent: () => import('./paper-workflow/guided-paper.component').then(m => m.GuidedPaperComponent) },
  { path: 'paper/operations/:operationId', title: 'Paper-Vorgangsstatus · Agentic Trading Lab',
    loadComponent: () => import('./paper-workflow/guided-paper-status.component').then(m => m.GuidedPaperStatusComponent) },
  ...(['local-analysis', 'tech-recovery', 'quant-example'].map(taskId => ({
    path: `tasks/${taskId}`, pathMatch: 'full' as const, redirectTo: ({ queryParams }: Pick<import('@angular/router').ActivatedRouteSnapshot, 'queryParams'>) =>
      inject(Router).createUrlTree(['/prototype/tasks', taskId], { queryParams }),
  }))),
  { path: 'tasks/:taskId', loadComponent: taskCenter, title: 'Auftrag verstehen · Agentic Trading Lab' },
  { path: 'tasks', pathMatch: 'full', loadComponent: taskCenter, title: 'AI-Aufgaben · Agentic Trading Lab' },
  ...[
    ['prototype/onboarding', 'onboarding', 'Willkommen'], ['prototype/home', 'home', 'Mein Überblick'],
    ['prototype/portfolio/insights', 'insights', 'Portfolio verstehen'], ['prototype/portfolio', 'portfolio', 'Mein Portfolio'],
    ['prototype/strategies/:strategyId', 'strategy', 'Strategie verstehen'], ['prototype/strategies', 'strategies', 'Strategien entdecken'],
    ['prototype/tasks/:taskId', 'task', 'Auftrag verstehen'], ['prototype/tasks', 'tasks', 'AI-Aufgaben'],
    ['prototype/paper/orders/new', 'order', 'Paperanforderung vorbereiten'], ['prototype/activity', 'activity', 'Aktivität'],
    ['**', 'missing', 'Seite nicht verfügbar'],
  ].map(([path, screen, title]) => ({ path, loadComponent: prototype, data: { screen, title }, title: `${title} · Prototyp` })),
];
