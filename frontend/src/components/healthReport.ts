// Link health as plain text for a bug report, without anything that names the
// person or the network: URLs, addresses, file paths and tokens are cut out.
import type { HealthItem, LinkHealth } from '../api/types';

const SECRETS: [RegExp, string][] = [
  [/\b[a-z][a-z0-9+.-]*:\/\/\S+/gi, '<url>'],
  // a path runs to the closing quote or the line end: folder names have spaces
  [/(?:\b[a-z]:|\\\\[^\\\s'"]+)[\\/][^'"\n]*/gi, '<path>'],
  [/(^|[\s'"(=:])(?:~|\/[\w.-]+)\/[^'"\n]*/gm, '$1<path>'],
  [/\b(?:\d{1,3}\.){3}\d{1,3}\b/g, '<ip>'],
  [/\b(?:[0-9a-f]{1,4}:){3,}[0-9a-f:]*|\b[0-9a-f]{1,4}::[0-9a-f:]*/gi, '<ip>'],
  [/\b(token|key|password|secret|authorization|bearer|user(?:name)?)(\s*[=:]\s*|\s+)(?:bearer\s+)?("[^"]*"|'[^']*'|\S+)/gi,
    '$1$2<removed>'],
  [/\b[A-Za-z0-9_-]{24,}\b/g, '<removed>'],
];

export function scrub(text: string): string {
  return SECRETS.reduce((out, [pattern, to]) => out.replace(pattern, to), text);
}

export function valueText(item: HealthItem): string {
  if (item.value === null) return 'not available';
  const value = typeof item.value === 'number' ? item.value.toLocaleString() : String(item.value);
  return item.unit ? `${value} ${item.unit}` : value;
}

export function reportText(health: LinkHealth, build: string): string {
  const lines = [
    `Link health: ${health.overall.text}`,
    `Build: ${build}`,
    health.note,
  ];
  for (const group of health.groups) {
    lines.push('', group.label);
    for (const item of group.items) {
      const mark = item.status === 'warning' || item.status === 'bad'
        ? ` [${item.status}: ${item.reason}]` : '';
      lines.push(`  ${item.label}: ${valueText(item)}${mark}`);
    }
  }
  return scrub(lines.join('\n'));
}
