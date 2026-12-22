export type ScrollLockState = 'ANCHORED_BOTTOM' | 'USER_SCROLLED_UP' | 'NEW_TURN_PIN_TOP';

export interface ScrollMachineSnapshot {
  mode: ScrollLockState;
  showJumpBottomPill: boolean;
  showScrollBottomPill: boolean;
  tailSpacerPx: number;
  pinnedTurnElementId: string | null;
  distanceToBottom: number;
  isHeaderScrolled: boolean;
}

export interface ScrollViewportLike {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
  scrollTo?: (options: { top: number; behavior?: ScrollBehavior }) => void;
  addEventListener?: (type: string, listener: any, options?: any) => void;
  removeEventListener?: (type: string, listener: any) => void;
}

export class SmartScrollMachine {
  private mode: ScrollLockState = 'ANCHORED_BOTTOM';
  private viewport: ScrollViewportLike | null = null;
  private content: HTMLElement | null = null;
  private resizeObserver: ResizeObserver | null = null;
  private listeners = new Set<(snapshot: ScrollMachineSnapshot) => void>();

  private programmaticGuardUntil = 0;
  private upwardWheelAccumPx = 0;
  private touchStartY: number | null = null;
  private readonly pinnedUserMsgTopOffset = 24;
  private tailSpacerPx = 0;
  private pinnedTurnElementId: string | null = null;
  private isHeaderScrolled = false;
  private readonly nowFn: () => number;

  constructor(nowFn: () => number = () => performance.now()) {
    this.nowFn = nowFn;
  }

  subscribe(listener: (snapshot: ScrollMachineSnapshot) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getSnapshot(): ScrollMachineSnapshot {
    const dist = this.distanceToBottom();
    const showPill = this.mode === 'USER_SCROLLED_UP' && dist > 48;
    return {
      mode: this.mode,
      showJumpBottomPill: showPill,
      showScrollBottomPill: showPill,
      tailSpacerPx: this.tailSpacerPx,
      pinnedTurnElementId: this.pinnedTurnElementId,
      distanceToBottom: dist,
      isHeaderScrolled: this.isHeaderScrolled,
    };
  }

  attach(viewport: ScrollViewportLike, content?: HTMLElement | null): () => void {
    this.viewport = viewport;
    this.content = content ?? null;
    this.isHeaderScrolled = viewport.scrollTop > 8;

    const onWheel = (e: WheelEvent) => {
      this.handleWheelDelta(e.deltaY);
    };

    const onTouchStart = (e: TouchEvent) => {
      this.touchStartY = e.touches[0]?.clientY ?? null;
    };

    const onTouchMove = (e: TouchEvent) => {
      if (this.touchStartY === null) return;
      const currentY = e.touches[0]?.clientY ?? this.touchStartY;
      this.handleTouchMoveDelta(this.touchStartY, currentY);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT')) return;
      this.handleKeyNavigation(e.key);
    };

    const onScroll = () => {
      this.handleScrollEvent();
    };

    if (typeof ResizeObserver !== 'undefined' && content) {
      this.resizeObserver = new ResizeObserver(() => {
        if (!this.viewport) return;
        if (this.mode === 'NEW_TURN_PIN_TOP') {
          this.recalculatePinTopSpacer();
        } else if (this.mode === 'ANCHORED_BOTTOM') {
          this.syncScrollToBottomImmediate();
        }
      });
      this.resizeObserver.observe(content);
    }

    viewport.addEventListener?.('wheel', onWheel, { passive: true });
    viewport.addEventListener?.('touchstart', onTouchStart, { passive: true });
    viewport.addEventListener?.('touchmove', onTouchMove, { passive: true });
    viewport.addEventListener?.('scroll', onScroll, { passive: true });
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', onKeyDown, { passive: true });
    }

    this.emit();

    return () => {
      this.resizeObserver?.disconnect();
      this.resizeObserver = null;
      viewport.removeEventListener?.('wheel', onWheel);
      viewport.removeEventListener?.('touchstart', onTouchStart);
      viewport.removeEventListener?.('touchmove', onTouchMove);
      viewport.removeEventListener?.('scroll', onScroll);
      if (typeof window !== 'undefined') {
        window.removeEventListener('keydown', onKeyDown);
      }
      if (this.viewport === viewport) {
        this.viewport = null;
        this.content = null;
      }
    };
  }

  handleWheelDelta(deltaY: number): void {
    if (deltaY < 0) {
      this.upwardWheelAccumPx += Math.abs(deltaY);
      if (this.upwardWheelAccumPx >= 10) {
        this.unlockToUserScrolledUp();
      }
    } else if (deltaY > 0) {
      this.upwardWheelAccumPx = 0;
    }
  }

  handleTouchMoveDelta(startY: number, currentY: number): void {
    if (currentY - startY >= 10) {
      this.unlockToUserScrolledUp();
    }
  }

  handleKeyNavigation(key: string): void {
    if (key === 'PageUp' || key === 'Home' || key === 'ArrowUp') {
      this.unlockToUserScrolledUp();
    }
  }

  handleScrollEvent(nowMs: number = this.nowFn()): void {
    if (!this.viewport) return;
    const nextHeaderScrolled = this.viewport.scrollTop > 8;
    const headerChanged = nextHeaderScrolled !== this.isHeaderScrolled;
    this.isHeaderScrolled = nextHeaderScrolled;

    if (nowMs < this.programmaticGuardUntil) {
      if (headerChanged) this.emit();
      return;
    }

    const dist = this.distanceToBottom();
    if (this.mode === 'USER_SCROLLED_UP' && dist <= 16) {
      this.mode = 'ANCHORED_BOTTOM';
      this.upwardWheelAccumPx = 0;
      this.emit();
      return;
    }
    if (this.mode === 'ANCHORED_BOTTOM' && dist > 36) {
      this.unlockToUserScrolledUp();
      return;
    }
    if (this.mode === 'USER_SCROLLED_UP' || headerChanged) {
      this.emit();
    }
  }

  onNewTurnSubmitted(
    userMessageElement?: { offsetHeight: number; offsetTop: number; id?: string } | null,
  ): void {
    if (!this.viewport) return;
    this.mode = 'NEW_TURN_PIN_TOP';
    this.upwardWheelAccumPx = 0;
    this.pinnedTurnElementId = userMessageElement?.id ?? null;

    const vh = this.viewport.clientHeight;
    const userH = userMessageElement?.offsetHeight ?? 64;
    this.tailSpacerPx = Math.max(0, vh - userH - this.pinnedUserMsgTopOffset - 32);
    this.emit();

    const applyPinScroll = () => {
      if (!this.viewport) return;
      this.programmaticGuardUntil = this.nowFn() + 360;
      const targetTop = Math.max(0, (userMessageElement?.offsetTop ?? this.viewport.scrollHeight) - this.pinnedUserMsgTopOffset);
      if (this.viewport.scrollTo) {
        this.viewport.scrollTo({ top: targetTop, behavior: 'smooth' });
      } else {
        this.viewport.scrollTop = targetTop;
      }
    };

    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(applyPinScroll);
    } else {
      applyPinScroll();
    }
  }

  recalculatePinTopSpacer(heightsOverride?: { userHeight: number; assistantHeight: number }): void {
    if (!this.viewport) return;
    let userHeight = heightsOverride?.userHeight;
    let assistantHeight = heightsOverride?.assistantHeight;

    if (userHeight === undefined && this.content) {
      const userEl = this.content.querySelector<HTMLElement>('[data-latest-user-turn="true"]');
      const assistantEl = this.content.querySelector<HTMLElement>('[data-active-assistant-turn="true"]');
      if (!userEl) return;
      userHeight = userEl.offsetHeight;
      assistantHeight = assistantEl?.offsetHeight ?? 0;
    }

    if (userHeight === undefined) return;
    const vh = this.viewport.clientHeight;
    const occupied = userHeight + (assistantHeight ?? 0) + this.pinnedUserMsgTopOffset + 32;
    const nextSpacer = Math.max(0, vh - occupied);
    this.tailSpacerPx = nextSpacer;

    if (nextSpacer === 0 && this.mode === 'NEW_TURN_PIN_TOP') {
      this.mode = 'ANCHORED_BOTTOM';
      this.syncScrollToBottomImmediate();
    }
    this.emit();
  }

  jumpToBottomSmooth(): void {
    this.mode = 'ANCHORED_BOTTOM';
    this.tailSpacerPx = 0;
    this.upwardWheelAccumPx = 0;
    if (this.viewport) {
      this.programmaticGuardUntil = this.nowFn() + 420;
      if (this.viewport.scrollTo) {
        this.viewport.scrollTo({ top: this.viewport.scrollHeight, behavior: 'smooth' });
      } else {
        this.viewport.scrollTop = Math.max(0, this.viewport.scrollHeight - this.viewport.clientHeight);
      }
    }
    this.emit();
  }

  resetForThreadSwitch(): void {
    this.mode = 'ANCHORED_BOTTOM';
    this.tailSpacerPx = 0;
    this.upwardWheelAccumPx = 0;
    this.pinnedTurnElementId = null;
    this.syncScrollToBottomImmediate();
    this.emit();
  }

  private unlockToUserScrolledUp(): void {
    if (this.mode === 'USER_SCROLLED_UP') return;
    this.mode = 'USER_SCROLLED_UP';
    this.tailSpacerPx = 0;
    this.emit();
  }

  private syncScrollToBottomImmediate(): void {
    if (!this.viewport) return;
    this.programmaticGuardUntil = this.nowFn() + 60;
    this.viewport.scrollTop = Math.max(0, this.viewport.scrollHeight - this.viewport.clientHeight);
  }

  private distanceToBottom(): number {
    if (!this.viewport) return 0;
    return Math.max(0, this.viewport.scrollHeight - this.viewport.scrollTop - this.viewport.clientHeight);
  }

  private emit(): void {
    const snap = this.getSnapshot();
    this.listeners.forEach((fn) => fn(snap));
  }
}
