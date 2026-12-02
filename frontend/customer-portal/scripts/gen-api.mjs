// Regenerates TypeScript types from the OpenAPI contracts (contract drift then fails `npm run typecheck`).
import { execFileSync } from 'node:child_process';
const contracts = ['auth', 'catalog', 'quote', 'policy', 'payment', 'notification', 'claims'];
for (const c of contracts) {
  execFileSync(process.execPath, ['node_modules/openapi-typescript/bin/cli.js',
    `../../specs/contracts/openapi/${c}.yaml`, '-o', `src/api/types/${c}.ts`], { stdio: 'inherit' });
}
