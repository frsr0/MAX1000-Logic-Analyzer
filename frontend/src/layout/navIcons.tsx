// Small 20x20 stroke icons for the side nav. Decorative: the buttons carry the name.
import type { ReactNode } from 'react';

const Svg = ({ children }: { children: ReactNode }) => (
  <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor"
    strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    {children}
  </svg>
);

/** Digital waveform. */
export const CaptureIcon = () => (
  <Svg><path d="M2 14h3V6h4v8h3V6h3v8h3" /></Svg>
);

/** Stacked layers. */
export const SessionsIcon = () => (
  <Svg>
    <path d="M10 3 2.5 7 10 11l7.5-4z" />
    <path d="m2.5 10.5 7.5 4 7.5-4" />
    <path d="m2.5 14 7.5 4 7.5-4" />
  </Svg>
);

/** Chip with pins. */
export const HardwareIcon = () => (
  <Svg>
    <rect x="5" y="5" width="10" height="10" rx="1.5" />
    <path d="M8 2v3M12 2v3M8 15v3M12 15v3M2 8h3M2 12h3M15 8h3M15 12h3" />
  </Svg>
);

/** Sine wave with an output arrow. */
export const GeneratorIcon = () => (
  <Svg>
    <path d="M2 10c1.5-5 3-5 4.5 0s3 5 4.5 0" />
    <path d="M13 10h5m-2-2 2 2-2 2" />
  </Svg>
);

/** Flask. */
export const LabIcon = () => (
  <Svg>
    <path d="M8 2.5h4M8.5 2.5v5L3.8 15.2A1.5 1.5 0 0 0 5.1 17.5h9.8a1.5 1.5 0 0 0 1.3-2.3L11.5 7.5v-5" />
    <path d="M6 12.5h8" />
  </Svg>
);

/** Heartbeat line. */
export const DiagnosticsIcon = () => (
  <Svg><path d="M2 10h3.5l2-5 3 10 2-5H18" /></Svg>
);

/** Gear. */
export const SettingsIcon = () => (
  <Svg>
    <circle cx="10" cy="10" r="2.5" />
    <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M4.7 15.3l1.4-1.4M13.9 6.1l1.4-1.4" />
  </Svg>
);
