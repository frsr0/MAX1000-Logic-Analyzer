import { FormEvent, useEffect, useState } from 'react';
import { pairingHref, UNPAIRED_EVENT } from '../api/pairing';

/** True once any API call has been refused for want of the access token. */
export function useUnpaired(): boolean {
  const [unpaired, setUnpaired] = useState(false);
  useEffect(() => {
    const on = () => setUnpaired(true);
    window.addEventListener(UNPAIRED_EVENT, on);
    return () => window.removeEventListener(UNPAIRED_EVENT, on);
  }, []);
  return unpaired;
}

export function PairingRequired() {
  const [token, setToken] = useState('');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const href = pairingHref(token);
    if (href) window.location.assign(href);
  };
  return (
    <div className="pairing-overlay" role="dialog" aria-modal="true"
         aria-labelledby="pairing-title">
      <div className="pairing-card">
        <h2 id="pairing-title">Pair this browser</h2>
        <p>
          This backend only answers browsers that have its access token.
          Open the pairing link printed in the backend console, scan the QR
          code from the Diagnostics page of a browser that is already paired,
          or paste the token from <code>data/access_token</code> below.
        </p>
        <form onSubmit={submit}>
          <input aria-label="Access token" type="password" autoComplete="off"
                 value={token} onChange={(e) => setToken(e.target.value)} />
          <button type="submit" disabled={!token.trim()}>Pair</button>
        </form>
      </div>
    </div>
  );
}
