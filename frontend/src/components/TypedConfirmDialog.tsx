import { useEffect, useRef, useState, type KeyboardEvent } from 'react';

interface TypedConfirmDialogProps {
  title: string;
  /** What is about to happen, one line each (count, search, filters). */
  details: string[];
  /** Typing this (any case) enables the confirm button; "delete" works too. */
  phrase: string;
  confirmLabel: string;
  /** The closing sentence, for actions that are not a deletion; with it only
   * the phrase confirms, not "delete". */
  note?: string;
  onConfirm: () => void;
  onCancel: () => void;
}

const FOCUSABLE = 'button:not([disabled]), input:not([disabled])';

/**
 * A modal that makes the user type what they are about to destroy before its
 * confirm button works. It traps focus, closes on Escape and gives focus back
 * to whatever opened it. Not window.confirm(): see ConfirmButton for why.
 */
export function TypedConfirmDialog({ title, details, phrase, confirmLabel, note, onConfirm, onCancel }: TypedConfirmDialogProps) {
  const [typed, setTyped] = useState('');
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const word = typed.trim().toLowerCase();
  const confirmed = word === phrase.toLowerCase() || (!note && word === 'delete');

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => opener?.focus?.();
  }, []);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onCancel();
    } else if (e.key === 'Tab') {
      const items = Array.from(dialogRef.current!.querySelectorAll<HTMLElement>(FOCUSABLE));
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onCancel(); }}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="typed-confirm-title"
        ref={dialogRef} onKeyDown={onKeyDown}>
        <h3 id="typed-confirm-title">{title}</h3>
        <ul className="modal-details">
          {details.map((line) => <li key={line}>{line}</li>)}
        </ul>
        <p>{note ?? 'This cannot be undone.'}</p>
        <label className="field">
          <span>Type {phrase}{note ? '' : ' (or delete)'} to confirm</span>
          <input ref={inputRef} value={typed} onChange={(e) => setTyped(e.target.value)}
            autoComplete="off" />
        </label>
        <div className="button-row wrap">
          <button className="danger" disabled={!confirmed} onClick={onConfirm}>{confirmLabel}</button>
          <button onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  );
}
