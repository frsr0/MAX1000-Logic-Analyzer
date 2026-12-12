// One-press connect, wherever the user already is. No page change.
import { useState } from 'react';
import { api, clientId } from '../api/client';
import { useApp } from '../state/appStore';

export function ConnectBoard({ label = 'Connect MAX1000', demo = false }: {
  label?: string;
  /** Also offer the mock device. Only ever an explicit press. */
  demo?: boolean;
}) {
  const [busy, setBusy] = useState(false);

  const connect = async (id: 'hardware' | 'mock') => {
    const { refreshStatus, refreshCapabilities, toast } = useApp.getState();
    setBusy(true);
    try {
      await api.connect(id);
      await Promise.all([refreshStatus(), refreshCapabilities()]);
    } catch (error: any) {
      // 502 is the driver failing to open the board; its text is for developers.
      if (error.status === 502) {
        console.warn(error.message);
        toast('error', 'No MAX1000 found. Plug in its USB cable and close other programs using it.');
      } else {
        toast('error', `Could not connect: ${error.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button className="primary slim" disabled={busy} onClick={() => void connect('hardware')}>
        {busy ? 'Connecting…' : label}
      </button>
      {demo && (
        <button className="slim" disabled={busy} onClick={() => void connect('mock')}>
          Try without a board
        </button>
      )}
    </>
  );
}

/** True while another browser, phone or agent holds the control lock. */
export function useHeldElsewhere(): string | null {
  const control = useApp((s) => s.status?.control);
  return control?.held && control.holder !== clientId() ? control.holder_name : null;
}

/** One user, several screens: move control to the screen in your hand. */
export function ControlHere() {
  const [busy, setBusy] = useState(false);

  const take = async () => {
    const { refreshStatus, toast } = useApp.getState();
    setBusy(true);
    try {
      const result = await api.acquireControl('me', true);
      if (!result.acquired) toast('warning', 'Another client is using the device');
      await refreshStatus();
    } catch (error: any) {
      toast('error', error.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <button className="primary slim" disabled={busy} onClick={() => void take()}>
      Control from here
    </button>
  );
}
