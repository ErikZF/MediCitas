import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const olap = fileURLToPath(new URL('../olap', import.meta.url));
const spark = fileURLToPath(new URL('../olap/spark', import.meta.url));
const args = process.argv.slice(2);
let result;

if (args[0] === '--docker') {
  const requirements = readFileSync(new URL('../olap/spark/requirements-dev.txt', import.meta.url), 'utf8');
  const sparkVersion = /^pyspark==([\d.]+)$/m.exec(requirements)?.[1];
  if (!sparkVersion) {
    throw new Error('Expected a pinned pyspark version in olap/spark/requirements-dev.txt');
  }

  const command = [
    'set -eu',
    'sed "/^pyspark==/d" /olap/spark/requirements-dev.txt > /tmp/requirements-dev.txt',
    'python3 -m pip install --quiet --target /tmp/test-deps -r /tmp/requirements-dev.txt',
    'export PYTHONDONTWRITEBYTECODE=1',
    'export PYTHONPATH=/tmp/test-deps',
    'for archive in "$SPARK_HOME"/python/lib/*.zip; do export PYTHONPATH="$PYTHONPATH:$archive"; done',
    'exec python3 -m pytest -p no:cacheprovider /olap/spark/tests "$@"',
  ].join('\n');
  result = spawnSync('docker', [
    'run', '--rm', '--user', '0', '--workdir', '/tmp',
    '--mount', `type=bind,source=${olap},target=/olap,readonly`,
    `apache/spark:${sparkVersion}-python3`, 'sh', '-c', command, 'test-etapa2',
    ...args.slice(1),
  ], { stdio: 'inherit' });
} else {
  const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  result = spawnSync(python, ['-m', 'pytest', ...args], { cwd: spark, stdio: 'inherit' });
}

if (result.error) {
  console.error(result.error.message);
}
process.exitCode = result.status ?? 1;
