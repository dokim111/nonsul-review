import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const script = fileURLToPath(new URL('./worker.py', import.meta.url));
export async function runWorker(job, remote) {
  const worker = spawn(process.env.NONSUL_PYTHON || 'python3', ['-I', '-X', 'utf8', script], {
    stdio: ['pipe','pipe','ignore'], env: {PATH: process.env.PATH, SYSTEMROOT: process.env.SYSTEMROOT}
  });
  let failure, result, received = false;
  const finished = new Promise(resolve => {
    worker.once('error', () => {failure = Error('Python 3.10 이상을 설치하고 다시 여세요.'); resolve();});
    worker.once('close', resolve);
  });
  worker.stdin.on('error', () => {});
  const send = data => worker.stdin.write(JSON.stringify(data) + '\n');
  try {
    send(job);
    for await (const line of createInterface({input: worker.stdout})) {
      const packet = JSON.parse(line);
      if (packet.type === 'remote') {
        const start = performance.now();
        try {
          const data = await remote(packet);
          send({data, seconds: (performance.now()-start)/1000});
        } catch (err) { send({error: err.message}); }
      } else {
        if (packet.type === 'error') throw Error(packet.message);
        if (packet.type !== 'result' || received) throw Error('채점기 응답 형식을 확인하세요.');
        result = packet.value; received = true;
      }
    }
    await finished;
    if (failure) throw failure;
    if (!received) throw Error('채점기를 실행할 수 없습니다. Python 3.10 이상인지 확인하세요.');
    return result;
  } finally { worker.stdin.end(); if (worker.exitCode === null) worker.kill(); }
}
