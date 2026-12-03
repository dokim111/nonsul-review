// Launch the real window and IPC without accessing any external account.
import {app,BrowserWindow,dialog} from 'electron';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import assert from 'node:assert/strict';
async function checkWindow() {
  const temp=await mkdtemp(join(tmpdir(),'nonsul-desktop-test-'));
  let exitCode=0;
  try {
    app.setPath('appData',temp);
    delete process.env.TYPESAFE_API_KEY;
    const {windowReady}=await import('../main.mjs');
    await windowReady;
    const wc=BrowserWindow.getAllWindows()[0].webContents;
    const run=js=>wc.executeJavaScript(js);
    async function waitFor(js){
      for(let i=0;i<100;i++){if(await run(js))return;await new Promise(r=>setTimeout(r,100));}
      throw Error('Timed out: '+js+' ('+await run("document.querySelector('#status').textContent")+')');
    }
    await waitFor("document.querySelectorAll('#keys input').length === 4");
    await run("document.querySelector('#demo').click()");
    await waitFor("document.querySelector('#sum').textContent === '6 / 10점'");
    await run("document.querySelector('#reviewer').value='강사';document.querySelector('#finalize').click()");
    await waitFor("document.querySelector('#scoreSource').textContent.includes('검수 확정')");
    dialog.showSaveDialog=async()=>({canceled:false,filePath:join(temp,'result.json')});
    await run("document.querySelector('#save').click()");
    await waitFor("document.querySelector('#status').textContent.includes('저장했습니다')");
    const saved=JSON.parse(await readFile(join(temp,'result.json'),'utf8'));
    assert.equal(saved.score.status,'expert_final');
    await run("document.querySelector('#accountsTab').click()");
    assert.equal(await run("document.querySelectorAll('#logins .account').length"),3);
    await run("document.querySelector('#deskTab').click();document.querySelector('#grade').click()");
    await waitFor("document.querySelector('#status').textContent.includes('API 키')");
    console.log('Native example, review, JSON export, account panel and missing-key routing passed.');
  } catch(err) { console.error(err);exitCode=1; }
  finally {await rm(temp,{recursive:true,force:true}).catch(()=>{});app.exit(exitCode);}
}
void checkWindow().catch(error => { console.error(error); app.exit(1); });
