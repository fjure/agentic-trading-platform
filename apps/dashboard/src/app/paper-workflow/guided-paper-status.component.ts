import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { PaperService, type PaperFill, type PaperOperation, type PaperOrder, type PaperSnapshot, type PaperTrace } from '../api/generated/control-api';
import { httpStatus } from '../state/supervisor-api';
import { DIRECT_PAPER, PAPER_OPERATION_ID } from './guided-paper-binding';
import { paperFills, paperOperation, paperOrders, paperSnapshot, paperTrace } from './paper-view';

@Component({
  selector: 'atl-guided-paper-status', imports: [DatePipe, MatButtonModule, RouterLink],
  templateUrl: './guided-paper-status.component.html', styleUrl: './guided-paper.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GuidedPaperStatusComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly paper = inject(PaperService);
  private readonly destroy = inject(DestroyRef);
  private generation = 0;
  readonly operationId = signal<string | null>(null);
  readonly operation = signal<PaperOperation | null>(null);
  readonly order = signal<PaperOrder | null>(null);
  readonly fills = signal<PaperFill[]>([]);
  readonly trace = signal<PaperTrace | null>(null);
  readonly snapshot = signal<PaperSnapshot | null>(null);
  readonly fillCursor = signal<string | null>(null);
  readonly orderCursor = signal<string | null>(null);
  readonly fillRead = signal(false);
  readonly loading = signal(false);
  readonly error = signal('');
  readonly detailError = signal('');
  readonly unknown = computed(() => this.order()?.status === 'UNKNOWN' || this.operation()?.errorCode === 'BROKER_STATUS_UNKNOWN');

  readonly operationStates: Record<PaperOperation['status'], string> = {
    ACCEPTED: 'Anforderung gespeichert', RUNNING: 'Anforderung in Bearbeitung',
    SUCCEEDED: 'Vorgang abgeschlossen', BLOCKED: 'Vorgang blockiert', FAILED: 'Vorgang fehlgeschlagen',
  };
  readonly orderStates: Record<PaperOrder['status'], string> = {
    CREATED: 'Erfasst', RISK_RESERVED: 'Risikoreserve gebunden', SUBMITTING: 'Übermittlung läuft',
    ACKNOWLEDGED: 'Vom Broker bestätigt', PARTIALLY_FILLED: 'Teilweise ausgeführt', FILLED: 'Ausgeführt',
    REJECTED: 'Abgelehnt', CANCEL_PENDING: 'Abbruch wird geprüft', CANCELED: 'Storniert', UNKNOWN: 'Brokerstatus ungeklärt',
  };

  constructor() {
    this.route.paramMap.pipe(takeUntilDestroyed(this.destroy)).subscribe(params => {
      const value = params.get('operationId');
      this.operationId.set(value && PAPER_OPERATION_ID.test(value) ? value : null);
      void this.reload();
    });
    this.destroy.onDestroy(() => { this.generation++; });
  }

  async reload(): Promise<void> {
    const generation = ++this.generation;
    this.operation.set(null);
    this.order.set(null);
    this.fills.set([]);
    this.trace.set(null);
    this.snapshot.set(null);
    this.orderCursor.set(null);
    this.fillCursor.set(null);
    this.fillRead.set(false);
    this.error.set('');
    this.detailError.set('');
    const id = this.operationId();
    if (!id) {
      this.loading.set(false);
      this.error.set('Der Link enthält keine gültige Vorgangs-ID.');
      return;
    }
    this.loading.set(true);
    try {
      const operation = paperOperation(await firstValueFrom(this.paper.getPaperOperation(id, undefined, 'body', false, DIRECT_PAPER)
        .pipe(takeUntilDestroyed(this.destroy))));
      if (generation !== this.generation) return;
      if (operation.operationId !== id || operation.operationType !== 'PLACE_LIMIT_ORDER') {
        this.error.set('Die zurückgegebene Anforderung gehört nicht zum gebundenen Paper-Vorgang.');
        return;
      }
      this.operation.set(operation);
      const results = await Promise.allSettled([
        this.readOrder(operation, generation), this.readFills(operation, generation),
        this.readSource(operation, generation),
      ]);
      if (generation === this.generation && results.some(result => result.status === 'rejected')) {
        this.detailError.set('Ein Teil der gebundenen Order-, Fill- oder Quellenbelege konnte nicht gelesen werden.');
      }
    } catch (error) {
      if (generation !== this.generation) return;
      this.error.set(httpStatus(error) === 401 ? 'Die lokale Sitzung fehlt oder ist abgelaufen.'
        : 'Der gebundene Paper-Vorgang konnte nicht gelesen werden.');
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  async more(kind: 'order' | 'fills', cursor: string): Promise<void> {
    const op = this.operation();
    if (!op || this.loading()) return;
    this.loading.set(true);
    this.detailError.set('');
    const generation = this.generation;
    try {
      if (kind === 'order') await this.readOrder(op, generation, cursor);
      else await this.readFills(op, generation, cursor);
    } catch {
      if (generation === this.generation) this.detailError.set('Die nächste belegte Seite konnte nicht gelesen werden.');
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  private async readOrder(op: PaperOperation, generation: number, cursor?: string): Promise<void> {
    if (!op.orderId) return;
    const page = paperOrders(await firstValueFrom(this.paper.listPaperOrders(30, cursor, 'body', false, DIRECT_PAPER)
      .pipe(takeUntilDestroyed(this.destroy))));
    if (generation !== this.generation) return;
    const item = page.items.find(candidate => candidate.orderId === op.orderId);
    if (item && (item.proposalSource !== 'HUMAN_REQUEST' || item.orderType !== 'LIMIT' || item.traceId !== op.traceId)) {
      throw new Error('Invalid order binding');
    }
    if (item) this.order.set(item);
    this.orderCursor.set(item ? null : page.nextCursor);
  }

  private async readFills(op: PaperOperation, generation: number, cursor?: string): Promise<void> {
    if (!op.orderId) return;
    const page = paperFills(await firstValueFrom(this.paper.listPaperFills(30, cursor, 'body', false, DIRECT_PAPER)
      .pipe(takeUntilDestroyed(this.destroy))));
    if (generation !== this.generation) return;
    const items = page.items.filter(candidate => candidate.orderId === op.orderId);
    this.fills.update(prior => [...new Map([...prior, ...items].map(item => [item.fillId, item])).values()]);
    this.fillCursor.set(page.nextCursor);
    this.fillRead.set(true);
  }

  private async readSource(op: PaperOperation, generation: number): Promise<void> {
    const [source, trace] = await Promise.allSettled([
      firstValueFrom(this.paper.getPaperSnapshot('body', false, DIRECT_PAPER).pipe(takeUntilDestroyed(this.destroy))).then(paperSnapshot),
      firstValueFrom(this.paper.getPaperTrace(op.traceId, 'body', false, DIRECT_PAPER).pipe(takeUntilDestroyed(this.destroy))).then(paperTrace),
    ]);
    if (generation !== this.generation) return;
    if (source.status === 'fulfilled') this.snapshot.set(source.value);
    if (trace.status === 'fulfilled' && trace.value.traceId === op.traceId) this.trace.set(trace.value);
    else throw new Error('Invalid trace binding');
    if (source.status !== 'fulfilled') throw new Error('Paper source unavailable');
  }
}
