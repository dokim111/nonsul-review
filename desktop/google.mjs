import {createServer} from 'node:http';
import {randomBytes} from 'node:crypto';
import {OAuth2Client, CodeChallengeMethod} from 'google-auth-library';

// Only the ID, secret and project are read from the Desktop OAuth client file.
// The browser and token exchange always use Google's official origins.
export async function googleLogin(config, openBrowser, timeoutMs = 180000) {
  const entry = config.installed;
  if (!entry || !entry.client_id?.endsWith('.apps.googleusercontent.com') ||
      !entry.client_secret || !/^[a-z][a-z\d-]{4,28}[a-z\d]$/.test(entry.project_id)) {
    throw Error('Google Cloud에서 받은 Desktop app 유형의 OAuth 클라이언트 JSON을 선택하세요.');
  }
  const state = randomBytes(32).toString('hex');
  let resolve, reject, timer;
  const codePromise = new Promise((ok, fail) => {resolve = ok; reject = fail;});
  const server = createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (req.method !== 'GET' || url.pathname !== '/callback' || url.searchParams.get('state') !== state) {
      res.writeHead(400).end(); return;
    }
    const code = url.searchParams.get('code');
    res.writeHead(200, {'Content-Type':'text/plain; charset=utf-8','Cache-Control':'no-store'})
      .end(code ? '승인을 받았습니다. 채점 앱으로 돌아가세요.' : '로그인을 취소했습니다.');
    if (code) resolve(code); else reject(Error('Google 로그인을 취소했습니다.'));
  });
  try {
    await new Promise((ok, fail) => {server.once('error', fail); server.listen(0,'127.0.0.1', ok);});
    const redirect = 'http://127.0.0.1:' + server.address().port + '/callback';
    const client = new OAuth2Client({clientId:entry.client_id, clientSecret:entry.client_secret,redirectUri:redirect});
    const {codeVerifier, codeChallenge} = await client.generateCodeVerifierAsync();
    const url = client.generateAuthUrl({scope:['https://www.googleapis.com/auth/cloud-platform',
      'https://www.googleapis.com/auth/generative-language.retriever'], state, code_challenge:codeChallenge,
      code_challenge_method:CodeChallengeMethod.S256, access_type:'offline', prompt:'select_account'});
    timer = setTimeout(() => reject(Error('Google 로그인 시간이 만료되었습니다.')), timeoutMs);
    const [, code] = await Promise.all([openBrowser(url), codePromise]);
    const {tokens} = await client.getToken({code,codeVerifier});
    client.setCredentials(tokens);
    return {client, project:entry.project_id};
  } finally { clearTimeout(timer); server.close(); server.closeAllConnections(); }
}
