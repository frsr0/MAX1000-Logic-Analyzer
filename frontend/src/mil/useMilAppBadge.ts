// An always-mounted Hardware lab app calls this with a short label while it
// is doing something in the background ("logging"); null clears the badge.
// The launchpad tile for the app shows the label. Only data the app already
// has is published, so a badge never costs an extra request.
import { useEffect } from 'react';
import { useApp } from '../state/appStore';

export function useMilAppBadge(id: string, label: string | null): void {
  const setMilBadge = useApp((s) => s.setMilBadge);
  useEffect(() => {
    setMilBadge(id, label);
    return () => setMilBadge(id, null);
  }, [id, label, setMilBadge]);
}
