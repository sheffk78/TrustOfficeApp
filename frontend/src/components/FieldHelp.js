import React, { useCallback, useEffect, useRef, useState } from 'react';
import * as PopoverPrimitive from '@radix-ui/react-popover';
import { X } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * FieldHelp — question-mark field help.
 *
 * Design proposal: Kit/life/brands/TrustOffice/FIELD-HELP-PATTERN-PROPOSAL-2026-12-20.md
 *
 * Behaviour contract:
 *  - Hover: opens after 350ms of continuous pointer presence.
 *  - Pointer into the panel keeps it open; leaving both closes after 150ms.
 *  - Click pins it open; Escape or the close button unpins.
 *  - Keyboard focus opens immediately; Enter/Space toggles the pin.
 *  - First tap on touch opens pinned; second tap closes.
 *  - Only one FieldHelp is open at a time, site-wide.
 *
 * Implementation note: a single Radix Popover carries both the hover and the
 * pinned state. The proposal describes Tooltip + Popover coordinated through
 * shared controlled state; one primitive is used instead so the two panels
 * cannot render simultaneously, and so pointer timing lives in one place.
 * Radix's DismissableLayer stack already gives us "Escape closes help before
 * the dialog" and correct behaviour inside DialogContent focus traps.
 */

const HOVER_OPEN_MS = 350;
const HOVER_CLOSE_MS = 150;
const WORD_CEILING = 45;

// Single-open registry: opening one help panel closes whichever is open.
// Entries are identity-checked so a panel that is closing itself cannot wipe
// the registration of a panel that has already taken over.
let activeHelp = null;

const countWords = (s) => (s ? String(s).trim().split(/\s+/).filter(Boolean).length : 0);

const HelpGlyph = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
    <circle cx="12" cy="12" r="9" />
    <path d="M9.1 9a3 3 0 015.8 1c0 2-3 2.5-3 4" />
    <circle cx="12" cy="17.5" r=".6" fill="currentColor" stroke="none" />
  </svg>
);

/**
 * @param {string} fieldId        Stable id of the associated input.
 * @param {string} label          Human-readable field name.
 * @param {string} explanation    Plain-English explanation (required).
 * @param {string} [example]      Sample entry, rendered monospace.
 * @param {string} [note]         Exception, reassurance or common mistake.
 * @param {string} [usedIn]       Where the value shows up.
 * @param {boolean} [hasError]    Field currently invalid.
 * @param {string} [side]         Preferred placement. Default 'top'.
 * @param {string} [className]    Layout only — no per-instance visual styling.
 */
const FieldHelp = ({
  fieldId,
  label,
  explanation,
  example,
  note,
  usedIn,
  hasError = false,
  side = 'top',
  className,
}) => {
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);

  const openTimer = useRef(null);
  const closeTimer = useRef(null);
  const triggerRef = useRef(null);
  const suppressedHover = useRef(false);

  const panelId = `${fieldId}-help`;
  const triggerId = `${fieldId}-help-trigger`;

  const clearOpenTimer = () => {
    if (openTimer.current) {
      clearTimeout(openTimer.current);
      openTimer.current = null;
    }
  };

  const clearCloseTimer = () => {
    if (closeTimer.current) {
      clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  };

  const doOpen = useCallback((pin = false) => {
    clearOpenTimer();
    clearCloseTimer();
    // Close any other open panel before registering ourselves.
    if (activeHelp && activeHelp !== closeSelfRef.current) {
      activeHelp();
    }
    setOpen(true);
    if (pin) setPinned(true);
  }, []);

  const doClose = useCallback(() => {
    clearOpenTimer();
    clearCloseTimer();
    setOpen(false);
    setPinned(false);
  }, []);

  // Register this instance as the active panel only while it is open, and
  // only if it is still the current holder when it closes.
  const closeSelfRef = useRef(null);
  closeSelfRef.current = doClose;

  useEffect(() => {
    if (!open) return undefined;
    activeHelp = doClose;
    return () => {
      if (activeHelp === doClose) activeHelp = null;
    };
  }, [open, doClose]);

  // Clear our registry slot on unmount so a stale callback can't close a
  // sibling's panel after we're gone.
  useEffect(() => () => {
    clearOpenTimer();
    clearCloseTimer();
  }, []);

  const handlePointerEnter = (e) => {
    if (e.pointerType === 'touch' || suppressedHover.current) return;
    clearCloseTimer();
    if (open) return;
    clearOpenTimer();
    openTimer.current = setTimeout(() => doOpen(false), HOVER_OPEN_MS);
  };

  const handlePointerLeave = (e) => {
    if (e.pointerType === 'touch') return;
    clearOpenTimer();
    if (pinned) return;
    clearCloseTimer();
    closeTimer.current = setTimeout(() => {
      if (!pinned) doClose();
    }, HOVER_CLOSE_MS);
  };

  // Pointer moved from the trigger into the panel: stay open.
  const handlePanelEnter = () => {
    clearCloseTimer();
    clearOpenTimer();
  };

  const handlePanelLeave = (e) => {
    if (e.pointerType === 'touch' || pinned) return;
    clearCloseTimer();
    closeTimer.current = setTimeout(() => {
      if (!pinned) doClose();
    }, HOVER_CLOSE_MS);
  };

  const handleClick = (e) => {
    if (e.pointerType === 'touch') {
      // Suppress the synthetic hover sequence that follows a tap.
      suppressedHover.current = true;
      setTimeout(() => { suppressedHover.current = false; }, 600);
      if (open && pinned) doClose();
      else doOpen(true);
      return;
    }
    if (open && pinned) doClose();
    else doOpen(true);
  };

  const handleFocus = () => {
    // Only keyboard focus auto-opens; mouse clicks are handled above.
    if (typeof triggerRef.current?.matches === 'function'
        && triggerRef.current.matches(':focus-visible')) {
      doOpen(false);
    }
  };

  const handleBlur = (e) => {
    if (pinned) return;
    const next = e.relatedTarget;
    if (next && e.currentTarget.contains?.(next)) return;
    doClose();
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Escape' && open) {
      // Close help only — the surrounding dialog must stay open.
      e.stopPropagation();
      doClose();
      triggerRef.current?.focus?.();
    }
  };

  if (process.env.NODE_ENV !== 'production') {
    const words = countWords(explanation) + countWords(note) + countWords(usedIn);
    if (words > WORD_CEILING) {
      // eslint-disable-next-line no-console
      console.warn(
        `[FieldHelp] "${label}" help copy is ${words} words (ceiling ${WORD_CEILING}). ` +
        'Move detail into the field label or drop it.'
      );
    }
  }

  return (
    <PopoverPrimitive.Root open={open} onOpenChange={(next) => { if (!next) doClose(); }}>
      <PopoverPrimitive.Trigger asChild>
        <button
          ref={triggerRef}
          type="button"
          id={triggerId}
          className={cn('field-help-trigger', hasError && 'is-error', className)}
          aria-label={`Help for ${label}`}
          aria-expanded={pinned}
          aria-controls={pinned ? panelId : undefined}
          onPointerEnter={handlePointerEnter}
          onPointerLeave={handlePointerLeave}
          onClick={handleClick}
          onFocus={handleFocus}
          onBlur={handleBlur}
          onKeyDown={handleKeyDown}
        >
          <HelpGlyph />
        </button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          id={panelId}
          aria-label={`Help for ${label}`}
          side={side}
          align="start"
          sideOffset={8}
          collisionPadding={12}
          avoidCollisions
          onPointerEnter={handlePanelEnter}
          onPointerLeave={handlePanelLeave}
          onEscapeKeyDown={(e) => { e.stopPropagation(); doClose(); triggerRef.current?.focus?.(); }}
          onOpenAutoFocus={(e) => e.preventDefault()}
          className="field-help-panel"
        >
          <p className="field-help-body">{explanation}</p>
          {example && <div className="field-help-example">{example}</div>}
          {note && <p className="field-help-note">{note}</p>}
          {usedIn && (
            <div className="field-help-used">
              <b>Used in</b>
              {usedIn}
            </div>
          )}
          {pinned && (
            <button
              type="button"
              className="field-help-close"
              aria-label="Close help"
              onClick={doClose}
            >
              <X aria-hidden="true" />
            </button>
          )}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
};

/**
 * FieldLabel — label text with the help trigger beside it.
 *
 * The trigger is a sibling of the <label>, never a descendant, so clicking
 * help cannot move focus into the field or submit anything.
 */
export const FieldLabel = ({ htmlFor, children, help, className }) => (
  <div className={cn('field-help-label-row', className)}>
    <label htmlFor={htmlFor} className="label-trust">{children}</label>
    {help && <FieldHelp {...help} />}
  </div>
);

export default FieldHelp;
