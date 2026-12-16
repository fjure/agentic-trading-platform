import { ChangeDetectionStrategy, Component, computed, DestroyRef, effect, inject, signal } from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { Router, RouterLink, RouterLinkActive, RouterOutlet, NavigationEnd } from '@angular/router';
import { BreakpointObserver } from '@angular/cdk/layout';
import { MatSidenav, MatSidenavModule } from '@angular/material/sidenav';
import { MatButtonModule } from '@angular/material/button';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { legacyLinkProblem } from './app.routes';
@Component({
  selector: 'atl-root', imports: [RouterOutlet, RouterLink, RouterLinkActive, MatSidenavModule, MatButtonModule],
  templateUrl: './app.html', styleUrls: ['./app.css', './light-shell.css'], changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.light-frame]': 'lightFrame()' },
})
export class AppComponent {
  readonly router = inject(Router);
  readonly narrow = signal(false);
  readonly linkProblem = signal<string | null>(null);
  readonly prototype = signal(false);
  readonly operations = signal(false);
  readonly lightFrame = computed(() => this.prototype() || this.operations());
  readonly navigation = [['/home', 'Mein Überblick'], ['/portfolio', 'Portfolio'], ['/strategies', 'Strategien'], ['/tasks', 'AI-Aufgaben'], ['/activity', 'Aktivität'], ['/operations', 'Daten und Betrieb']];
  private previousPath = '';
  private previousStrategyPhase: string | null = null;
  async closeNavigation(drawer: MatSidenav): Promise<void> {
    if (!this.narrow()) return;
    await drawer.close();
    (document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('main h2') ?? document.querySelector<HTMLElement>('main'))?.focus();
  }
  constructor() {
    const destroy = inject(DestroyRef);
    const document = inject(DOCUMENT);
    effect(onCleanup => {
      if (!this.lightFrame()) return;
      const stylesheetHost = document.createElement('link');
      stylesheetHost.rel = 'preconnect';
      stylesheetHost.href = 'https://fonts.googleapis.com';
      const fontHost = document.createElement('link');
      fontHost.rel = 'preconnect';
      fontHost.href = 'https://fonts.gstatic.com';
      fontHost.crossOrigin = 'anonymous';
      const stylesheet = document.createElement('link');
      stylesheet.rel = 'stylesheet';
      stylesheet.href = 'https://fonts.googleapis.com/css2?family=Geist:wght@100..900&display=swap';
      stylesheet.referrerPolicy = 'no-referrer';
      document.head.append(stylesheetHost, fontHost, stylesheet);
      onCleanup(() => {
        stylesheetHost.remove();
        fontHost.remove();
        stylesheet.remove();
      });
    });
    inject(BreakpointObserver).observe('(max-width: 1023px)').pipe(takeUntilDestroyed(destroy)).subscribe(value => this.narrow.set(value.matches));
    const validate = () => this.linkProblem.set(legacyLinkProblem(new URL(location.href).searchParams, location.hash.slice(1)));
    validate();
    this.router.events.pipe(takeUntilDestroyed(destroy)).subscribe(event => {
      if (!(event instanceof NavigationEnd)) return;
      validate();
      const {pathname, searchParams} = new URL(event.urlAfterRedirects, location.origin);
      this.prototype.set(pathname.startsWith('/prototype/'));
      this.operations.set(pathname === '/operations' || pathname === '/operations/' || pathname === '/');
      const strategyPhase = pathname.startsWith('/prototype/strategies/') ? searchParams.get('phase') : null;
      if (pathname !== this.previousPath) {
        setTimeout(() => (document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('main h2') ?? document.querySelector<HTMLElement>('main'))?.focus(), 0);
      } else if (strategyPhase !== this.previousStrategyPhase) {
        const headingId = strategyPhase === 'evidence' ? 'strategy-evidence-heading'
          : strategyPhase === 'eligibility' ? 'strategy-eligibility-heading' : null;
        if (headingId) {
          setTimeout(() => {
            const heading = document.getElementById(headingId);
            heading?.focus({preventScroll: true});
            heading?.scrollIntoView({block: 'start'});
          }, 0);
        }
      }
      this.previousPath = pathname;
      this.previousStrategyPhase = strategyPhase;
    });
  }
}
