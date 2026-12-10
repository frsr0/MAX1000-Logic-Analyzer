import { useState } from 'react';

interface ConfirmButtonProps {
  /** Text of the button that starts the action. */
  label: string;
  /** Question shown next to the confirm and cancel buttons. */
  question: string;
  /** Text of the button that carries the action out. */
  confirmLabel: string;
  onConfirm: () => void;
  disabled?: boolean;
  /** Extra class for all three buttons (for example "slim"). */
  className?: string;
}

/**
 * A button that asks inside the page before a destructive action.
 *
 * It replaces window.confirm(): in the Electron desktop app a native dialog
 * left the window unable to take keyboard input after it closed (clicks no
 * longer focused a text field, typing did nothing) until the window was
 * refocused, seen on Windows on 2026-12-10.
 */
export function ConfirmButton({ label, question, confirmLabel, onConfirm, disabled = false, className = '' }: ConfirmButtonProps) {
  const [asking, setAsking] = useState(false);
  const extra = className ? ` ${className}` : '';
  if (!asking) {
    return <button className={className || undefined} disabled={disabled} onClick={() => setAsking(true)}>{label}</button>;
  }
  return (
    <span className="confirm-inline" role="group" aria-label={question}>
      <span className="confirm-question">{question}</span>
      <button className={`danger${extra}`} disabled={disabled}
        onClick={() => { setAsking(false); onConfirm(); }}>{confirmLabel}</button>
      <button className={className || undefined} onClick={() => setAsking(false)}>Cancel</button>
    </span>
  );
}
