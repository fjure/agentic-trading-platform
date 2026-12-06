import { ParamMap } from '@angular/router';
import { InvestmentTaskViewV1, type InvestmentPreferencesV1 } from '../api/generated/control-api';
import { httpStatus } from '../state/supervisor-api';

export const SCOPES = {
  RESEARCH: 'Research', DEMO: 'Gespeicherte Demo', FAKE: 'Übungsportfolio', ALPACA_PAPER: 'Alpaca Paper',
} as const;
const NAMESPACES = { RESEARCH: 'research', DEMO: 'demo', FAKE: 'fake', ALPACA_PAPER: 'alpaca-paper' } as const;
export type Context = keyof typeof SCOPES;
export type PortfolioContext = Exclude<Context, 'RESEARCH'>;
export type Scope<C extends Context = Context> = { context: C; demoRunId?: string };

export const DIRECT = { transferCache: false };
const ID = /^(?!\.{1,2}$)[A-Za-z0-9._:-]{1,128}$/;
const UTC = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;
export const validId = (id: unknown): id is string => typeof id === 'string' && ID.test(id);
export const validRevision = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value) > 0;
export const validUtc = (value: unknown): value is string => typeof value === 'string' && UTC.test(value) && Number.isFinite(Date.parse(value));

export function readScope(params: ParamMap, extra: readonly string[] = []): Scope | null | undefined {
  if (params.keys.some(key => !['context', 'demoRunId', ...extra].includes(key) || params.getAll(key).length !== 1)) return;
  const context = params.get('context');
  const demo = params.get('demoRunId');
  if (context === null && demo === null) return null;
  if (!context || !Object.hasOwn(SCOPES, context) ||
      (context === 'DEMO' ? !validId(demo) : demo !== null)) return;
  return { context: context as Context, ...(demo === null ? {} : { demoRunId: demo }) };
}

export function sameScope(value: unknown, expected: Scope): boolean {
  if (typeof value !== 'object' || value === null || !('context' in value) || !('namespace' in value)) return false;
  return value.context === expected.context && value.namespace === NAMESPACES[expected.context] &&
    (('demoRunId' in value ? value.demoRunId : undefined) === expected.demoRunId);
}

export function savedScope(preferences: InvestmentPreferencesV1): Scope<PortfolioContext> | null {
  const ref = preferences?.contextReference;
  if (preferences?.schemaVersion !== '1' || !validRevision(preferences.version) || !validUtc(preferences.updatedAt) ||
      !ref || !Object.hasOwn(NAMESPACES, ref.context) || !Array.isArray(preferences.onboardingSteps) ||
      !preferences.onboardingSteps.some(step => step?.step === 'CONTEXT' && step.state === 'COMPLETED')) return null;
  const scope = { context: ref.context, ...(ref.context === 'DEMO' ? { demoRunId: ref.demoRunId } : {}) };
  if (ref.context === 'DEMO' && !validId(ref.demoRunId)) return null;
  return sameScope(ref, scope) ? scope : null;
}

export type Failure = 'offline' | 'conflict' | 'unavailable' | 'session';
export const ERRORS: Record<Failure, string> = {
  offline: 'Die Quelle ist derzeit nicht erreichbar.',
  conflict: 'Der Stand hat sich geändert. Lesen Sie die Quelle erneut.',
  unavailable: 'Die Quelle oder ihre Bindung konnte nicht bestätigt werden.',
  session: 'Die lokale Sitzung fehlt oder ist abgelaufen. Melden Sie sich an und lesen Sie die Ansicht erneut.',
};

export function readFailure(error: unknown): Failure {
  const status = httpStatus(error);
  if (status === 401) return 'session';
  if (status === 409 || status === 410) return 'conflict';
  if (status === 0 || (status !== null && status >= 500)) return 'offline';
  return 'unavailable';
}

export type ReadState<T> =
  | { state: 'idle' | 'loading' }
  | { state: 'ready'; value: T }
  | { state: 'error'; error: Failure };

export const TASK_LABELS: Record<InvestmentTaskViewV1.DisplayStateEnum, string> = {
  CREATED: 'Angelegt', QUEUED: 'Eingeplant', RUNNING: 'In Bearbeitung',
  WAITING_FOR_INPUT: 'Rückfrage offen', WAITING_FOR_PROCESSING_DECISION: 'Daten- oder Kostenentscheidung offen',
  WAITING_FOR_APPROVAL: 'Experimentfreigabe offen', WAITING_FOR_BATCH: 'Experiment wird abgewartet',
  COMPLETED: 'Abgeschlossen', BLOCKED: 'Blockiert', FAILED: 'Fehlgeschlagen', CANCELLED: 'Abgebrochen',
  TIMED_OUT: 'Frist überschritten', BUDGET_EXHAUSTED: 'Budget ausgeschöpft',
};
export const OPEN_DECISIONS = new Set(['WAITING_FOR_INPUT', 'WAITING_FOR_PROCESSING_DECISION', 'WAITING_FOR_APPROVAL']);
