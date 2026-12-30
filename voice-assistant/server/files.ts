/**
 * Gives the browser the files of the web page.
 *
 * The page is written in TypeScript, which browsers do not understand. Node can remove the types and leave plain
 * JavaScript, so the project needs no build step: edit a file, reload the page, and the change is there.
 */
import { readFile } from 'node:fs/promises';
import { stripTypeScriptTypes } from 'node:module';
import { extname, join, normalize, sep } from 'node:path';

import { PROJECT_FOLDER } from './settings.ts';
import { WebError } from './web-errors.ts';

const WEB_FOLDER = join(PROJECT_FOLDER, 'web');

/** The kinds of files the page is made of. Nothing else is given out. */
const KINDS: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.ts': 'text/javascript; charset=utf-8',
  '.svg': 'image/svg+xml',
};

/** The file at this address, ready to send. */
export async function webFile(address: string): Promise<{ kind: string; content: string }> {
  const file = normalize(join(WEB_FOLDER, address === '/' ? 'index.html' : decode(address)));
  const kind = KINDS[extname(file)];
  // "normalize" has resolved every "..", so this check keeps all requests inside the web folder.
  if (!kind || !file.startsWith(WEB_FOLDER + sep)) throw new WebError(404, 'There is no such page.');

  const content = await readFile(file, 'utf8').catch(() => {
    throw new WebError(404, 'There is no such page.');
  });
  return { kind, content: extname(file) === '.ts' ? stripTypeScriptTypes(content) : content };
}

/** Turns "%20" and the like back into letters. A broken address leads nowhere, like any wrong one. */
function decode(address: string): string {
  try {
    return decodeURIComponent(address);
  } catch {
    throw new WebError(404, 'There is no such page.');
  }
}
