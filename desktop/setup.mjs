// Compile the unmodified upstream SDK from its pinned revision for personal research.
import {execFileSync} from 'node:child_process';
import {mkdtempSync, mkdirSync, cpSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {build} from 'esbuild';
const revision = '0a36fefeb913055c8c7a1a29b63d82b96b2e841a';
const temp = mkdtempSync(join(tmpdir(), 'nonsul-siwc-'));
try {
  const git = (...args) => execFileSync('git', ['-C', temp, ...args], {stdio: 'inherit'});
  git('init', '-q');
  git('fetch', '--quiet', '--depth', '1', 'https://github.com/openai/sign-in-with-chatgpt-devkit.git', revision);
  git('checkout', '-q', '--detach', revision);
  mkdirSync('.runtime', {recursive: true});
  for (const file of ['LICENSE', 'THIRD_PARTY_NOTICES.md']) cpSync(join(temp, file), join('.runtime', file));
  await build({entryPoints: [join(temp, 'packages/local/src/index.ts')], bundle: true,
    platform: 'node', target: 'node22', packages: 'external', format: 'esm', outfile: '.runtime/chatgpt.mjs'});
} finally {
  rmSync(temp, {recursive:true, force:true});
}
