import {app,BrowserWindow,dialog,ipcMain,safeStorage,shell,session} from 'electron';
import {access, readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';

import {googleLogin} from './google.mjs';
import {callProvider} from './transport.mjs';
import {runWorker} from './bridge.mjs';

const exec = promisify(execFile);
const page = new URL('./index.html', import.meta.url);
const envNames = {openai:'OPENAI_API_KEY',gemini:'GEMINI_API_KEY',anthropic:'ANTHROPIC_API_KEY',
  jev:'TYPESAFE_API_KEY', laya:'LAYA_API_KEY'};
const keys = new Map();
let window, google, chatgpt, busy = false, claudeReady = false;

const encryption = {
  id:'grading-desk-v1',
  isAvailable:() => safeStorage.isEncryptionAvailable() &&
    (process.platform !== 'linux' || ['gnome_libsecret','kwallet','kwallet5','kwallet6'].includes(safeStorage.getSelectedStorageBackend())),
  encrypt(value) {if (!this.isAvailable()) throw Error('운영체제 키 저장소를 사용할 수 없습니다.'); return safeStorage.encryptString(value);},
  decrypt(value) {if (!this.isAvailable()) throw Error('운영체제 키 저장소를 사용할 수 없습니다.'); return safeStorage.decryptString(Buffer.from(value));}
};
async function browser(url) {
  if (!['https://auth.openai.com','https://accounts.google.com'].includes(new URL(url).origin)) throw Error('로그인 주소를 확인하세요.');
  await shell.openExternal(url);
}
async function ant(args) {
  try {
    const env = {...process.env};
    for (const name of Object.keys(env)) if (name.startsWith('ANTHROPIC_')) delete env[name];
    const {stdout} = await exec('ant', [...args,'--profile','nonsul-grader'], {env,timeout:180000, maxBuffer:512000});
    return stdout.trim();
  } catch (err) {
    throw Error(err.code === 'ENOENT' ? 'Claude 공식 ant CLI를 먼저 설치하세요. 설치 방법은 사용 안내에 있습니다.' :
      'Claude Console 인증을 완료하지 못했습니다. 계정과 워크스페이스를 다시 선택하세요.');
  }
}
async function state() {
  const cg = chatgpt ? await chatgpt.getSession() : {status:'disconnected',sharing:false};
  return {chatgpt:cg.sharing ? '플랜 사용 승인됨' : cg.status === 'connected' ? '플랜 사용 동의 필요' : '미연결',
    google:google?.project || '미연결', claude:claudeReady ? '워크스페이스 연결됨' : '미확인',
    keys:Object.fromEntries(Object.entries(envNames).map(([k,v]) => [k, Boolean(keys.get(k) ?? process.env[v])]))};
}
function handle(name, fn) {
  ipcMain.handle(name, async (event, arg) => {
    if (event.sender !== window?.webContents || event.senderFrame !== window.webContents.mainFrame ||
        event.senderFrame.url !== page.href) throw Error('로컬 창에서 다시 실행하세요.');
    if (busy) throw Error('진행 중인 작업이 끝난 뒤 다시 시도하세요.');
    busy = true;
    try { return await fn(arg); } finally { busy = false; }
  });
}
function endpoints(gen, judge) {
  const generators = {chatgpt:['openai','plan'], openai:['openai','key'], google:['gemini','google'],
    gemini:['gemini','key'], console:['anthropic','console'], anthropic:['anthropic','key']};
  const judges = {openai:['openai','key'],google:['gemini','google'],gemini:['gemini','key'],jev:['jev','key'],laya:['laya','local']};
  if (!Object.hasOwn(generators,gen) || !Object.hasOwn(judges,judge)) throw Error('모델을 선택하세요.');
  return [generators[gen],judges[judge]];
}
app.setName('Nonsul Grading Desk');
app.setPath('userData', join(app.getPath('appData'),'Nonsul Grading Desk'));
async function loadPlanSDK() {
  const {createChatGPT} = await import('./.runtime/chatgpt.mjs');
  chatgpt = createChatGPT({appName:'Nonsul Grading Desk',appId:'nonsul-grading-desk',storageDir:join(app.getPath('userData'),'chatgpt'),
  redirectPort:0, sendHostId:true, credentialEncryption:encryption, openBrowser:browser});
}
const localSDK = new URL('./.runtime/chatgpt.mjs', import.meta.url);
async function enableResearchConnection() {
  if (chatgpt) return;
  const reply = await dialog.showMessageBox(window, {type:'question', title:'ChatGPT 개인 연구용 연결',
    message:'개인 비상업 연구용 ChatGPT DevKit을 설치할까요?',
    detail:'Git과 인터넷 연결이 필요합니다. 상용 서비스 개발·운영에는 OpenAI API 키 경로를 사용하세요. 계정 연결 정보는 이 컴퓨터에 암호화되어 저장됩니다.',
    buttons:['취소','연구용 연결 설치'], defaultId:0, cancelId:0});
  if(reply.response!==1) throw Error('연구용 연결 설치를 취소했습니다.');
  try { await exec('node',[fileURLToPath(new URL('./setup.mjs',import.meta.url))],
      {cwd:fileURLToPath(new URL('.',import.meta.url)),timeout:180000}); }
  catch { throw Error('DevKit을 설치하지 못했습니다. Git 및 네트워크를 확인하고 desktop 폴더에서 npm run setup을 실행하세요.'); }
  await loadPlanSDK();
}
handle('state', state);
handle('save', async value => {
  const output = await dialog.showSaveDialog(window, {defaultPath:'채점결과.json',filters:[{name:'JSON',extensions:['json']}]});
  if(output.canceled) return false;
  const text = await runWorker({...value, action:'export'}, () => {throw Error('로컬 저장 실패');});
  await writeFile(output.filePath,text,{mode:0o600});
  return true;
});
handle('login', async service => {
  if (service === 'chatgpt') { await enableResearchConnection(); await chatgpt.signIn({reconsent:true}); }
  else if (service === 'google') {
    const picked = await dialog.showOpenDialog(window,{title:'Google Desktop OAuth 클라이언트 선택',properties:['openFile'],filters:[{name:'OAuth client',extensions:['json']}]});
    if (!picked.canceled) google = await googleLogin(JSON.parse(await readFile(picked.filePaths[0],'utf8')),browser);
  } else if (service === 'claude') {await ant(['auth','login']); claudeReady = true;}
  else throw Error('지원하지 않는 계정입니다.');
  return state();
});
handle('logout', async service => {
  if (service === 'chatgpt') await chatgpt.disconnect();
  else if (service === 'google' && google) {const old=google; google=undefined; await old.client.revokeCredentials();}
  else if (service === 'claude') {await ant(['auth','logout']); claudeReady=false;}
  return state();
});
handle('key', async ({name,value}) => {
  if (!Object.hasOwn(envNames,name) || typeof value!=='string' || value.length>4096 || /[\r\n]/.test(value)) throw Error('키 형식을 확인하세요.');
  keys.set(name,value.trim()); return state();
});
handle('run', async job => {
  if (typeof job!=='object' || JSON.stringify(job).length > 7_000_000) throw Error('입력 크기를 줄여 주세요.');
  const [gen,judge] = endpoints(job.gen,job.judge);
  const side = job.action === 'grade' ? judge : gen;
  return runWorker({...job,gen:gen[0],judge:judge[0]}, packet => {
    if (packet.provider !== side[0]) throw Error('선택한 공급자와 요청이 다릅니다.');
    return callProvider(packet,side[1],{chatgpt,google,claudeToken:()=>ant(['auth','print-credentials','--access-token']),
      key:k=>keys.get(k) ?? process.env[envNames[k]]});
  });
});
// Let the ESM entry point finish loading before Electron emits its ready event.
export const windowReady = app.whenReady().then(async () => {
  if (await access(localSDK).then(()=>true,()=>false)) await loadPlanSDK();
  session.defaultSession.setPermissionRequestHandler((_wc,_p,cb) => cb(false));
  window = new BrowserWindow({width:1150,height:860,minWidth:680,minHeight:550,backgroundColor:'#f6f5ee',
    webPreferences:{preload:fileURLToPath(new URL('./preload.cjs',import.meta.url)),sandbox:true,contextIsolation:true,nodeIntegration:false}});
  window.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  window.webContents.on('will-navigate',e=>e.preventDefault());
  window.removeMenu();
  await window.loadURL(page.href);
});
windowReady.catch(error => {console.error(error); app.exit(1);});
app.on('window-all-closed',()=>app.quit());
