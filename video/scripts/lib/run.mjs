// Runs a local CLI without a shell, so paths with spaces or shell characters
// are passed as single arguments. On Windows the npx shim is npx.cmd, which
// Node can only start through cmd.exe: there each argument is quoted for cmd.

import { spawnSync } from 'node:child_process';

const WIN = process.platform === 'win32';

/** Quotes one argument for cmd.exe (double quotes, inner quotes doubled). */
function quoteForCmd(arg) {
  if (arg === '') return '""';
  if (!/[\s"&|<>^%(),;=!]/.test(arg)) return arg;
  return `"${arg.replace(/"/g, '""')}"`;
}

/** `npx <args>` from `cwd`; throws with the command line when it fails. */
export function npx(args, cwd) {
  const r = WIN
    ? spawnSync('cmd.exe', ['/d', '/s', '/c', ['npx.cmd', ...args.map(quoteForCmd)].join(' ')], {
        cwd,
        stdio: 'inherit',
        windowsVerbatimArguments: true,
      })
    : spawnSync('npx', args, { cwd, stdio: 'inherit', shell: false });
  if (r.error) throw r.error;
  if (r.status !== 0) throw new Error(`npx ${args.join(' ')} failed (${r.status})`);
}
