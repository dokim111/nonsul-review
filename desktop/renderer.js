'use strict';
const $ = id => document.getElementById(id);
const api = window.grader;
const data = {rubric:null, score:null, feedback:null, transcription:null};
const card = (tag, text, cls) => {
  const el = document.createElement(tag); el.textContent = text; if (cls) el.className = cls; return el;
};
let busy=false;
function status(message, error=false) {
  $('status').textContent=message; $('status').dataset.error=String(error);
}
async function task(label, fn) {
  if (busy) return;
  busy=true; $('work').disabled=true; $('accounts').inert=true; $('demo').disabled=true;
  status(label);
  try { await fn(); }
  catch (err) { status(String(err.message).replace(/^Error invoking remote method '[^']+': (Error: )?/,''),true); }
  finally { busy=false; $('work').disabled=false; $('accounts').inert=false; $('demo').disabled=false; }
}
function tab(accounts) {
  $('desk').hidden=accounts; $('accounts').hidden=!accounts;
  for (const [id,on] of [['accountsTab',accounts],['deskTab',!accounts]]) {
    if(on) $(id).setAttribute('aria-current','page'); else $(id).removeAttribute('aria-current');
  }
}
$('accountsTab').onclick=()=>tab(true); $('deskTab').onclick=()=>tab(false);
function job(action,extra={}) {return api.run({action,gen:$('gen').value,judge:$('judge').value,...extra});}
function inputs() {return {problem:$('problem').value,teacher:$('teacher').value,policy:$('policy').value,
  lecture:$('lecture').value,maximum:Number($('maximum').value)};}
function clearScore(){ data.score=null;data.feedback=null;draw(); }
for (const id of ['problem','teacher','lecture','policy','maximum']) $(id).oninput=()=>{
  data.rubric=null; clearScore(); status('문항 설정이 바뀌었습니다. 루브릭을 다시 적용하세요.');
};
$('answer').oninput=()=>{data.transcription=null;clearScore();};
function draw(){
  const r=data.rubric, s=data.score, rv=$('rubricView');
  rv.hidden=!r; rv.replaceChildren();
  if(r){
    rv.append(card('strong','적용된 루브릭 · '+r.maximum+'점'));
    for(const item of r.items){
      const detail=card('details',''); detail.append(card('summary',item.id+' · '+item.criterion));
      for(const [key,v] of Object.entries(item.levels)) detail.append(card('p',key+' ('+v.points+'점) '+v.description));
      rv.append(detail);
    }
  }
  $('results').hidden=!s; $('items').replaceChildren(); $('comments').replaceChildren();
  if(!s) return;
  $('sum').textContent=(s.total===null ? '검수 필요 · '+s.possible_range.join('–') : s.total)+' / '+s.maximum+'점';
  $('scoreSource').textContent=(s.is_demo ? '오프라인 예제 · 설명용 모의 판정' : s.provider+' · '+(s.response_model||s.requested_model))+
    (s.status==='expert_final' ? ' · '+s.reviewer+' 검수 확정' : ' · 강사 검수 전');
  for(const [i,item] of s.items.entries()){
    const d=card('div','','item'), spec=r.items.find(x=>x.id===item.id);
    d.append(card('strong',spec.criterion+'　'+(item.points===null?'보류':item.points+'점')+' / '+item.maximum+'점'));
    const p=item.raw_probability;
    d.append(card('p',(item.level||'미판정')+' · 모델 선택 확률 '+(p==null?'—':(100*p).toFixed(1)+'%')+' (미보정)'));
    if(item.evidence_text) d.append(card('blockquote',item.evidence_text));
    if(item.review_reasons.length) d.append(card('p','검토 사유 · '+item.review_reasons.join(', ')));
    if(s.status!=='expert_final'){
      const details=card('details',''), select=card('select',''); select.id='edit-'+i;
      select.setAttribute('aria-label',spec.criterion+' 검수 등급');
      select.append(new Option('현재 판정 유지',''));
      for(const [k,l] of Object.entries(spec.levels)) select.append(new Option(k+' · '+l.points+'점',k));
      const reason=card('input',''); reason.id='reason-'+i; reason.placeholder='변경 이유'; reason.setAttribute('aria-label','변경 이유');
      details.append(card('summary','등급 수정'),select,reason);d.append(details);
    }
    $('items').append(d);
  }
  $('finalize').disabled=s.status==='expert_final';
  $('feedback').disabled=s.status==='review_required';
  if(data.feedback){
    $('comments').append(card('h3','학생 피드백 초안'));
    for(const c of data.feedback.comments) $('comments').append(card('p',c.criterion_id+' · '+c.text),card('blockquote',c.quote));
  }
}
$('demo').onclick=()=>task('예제를 불러오는 중…',async()=>{
  const v=await job('example'); $('problem').value=v.rubric.problem; $('maximum').value=v.rubric.maximum;
  for(const id of ['teacher','lecture','policy','reviewer']) $(id).value='';
  $('answer').value=v.answer; Object.assign(data,{rubric:v.rubric,score:v.score,feedback:null,transcription:null});draw();
  status('예제를 불러왔습니다. 아래에서 6/10점 판정과 근거를 확인하세요.');
});
for(const [id,action] of [['compile','compile'],['importTable','import']]) $(id).onclick=()=>task('루브릭을 적용하는 중…',async()=>{
  const input=inputs();
  if(!input.problem.trim()||!(input.maximum>0)) throw Error('문제와 양수인 만점을 입력하세요.');
  data.rubric=await job(action,input);clearScore();status('등급별 배점을 확인한 뒤 답안을 채점하세요.');
});
$('textfile').onchange=()=>task('답안을 읽는 중…',async()=>{
  const f=$('textfile').files[0]; if(!f)return;
  try{if(f.size>2000000)throw Error('2 MB 이하의 텍스트를 선택하세요.');$('answer').value=await f.text();$('answer').oninput();status('답안을 불러왔습니다.');}finally{$('textfile').value='';}
});
$('scan').onchange=()=>task('답안을 전사하는 중…',async()=>{
  const f=$('scan').files[0];if(!f)return;
  try{
    if($('gen').value==='chatgpt')throw Error('이미지 전사에는 API 키, Google 로그인 또는 Claude Console을 선택하세요.');
    if(f.size>4500000)throw Error('4.5 MB 이하의 파일을 선택하세요.');
    const suffix='.'+f.name.split('.').pop().toLowerCase();
    const bytes=await new Promise((ok,fail)=>{const fr=new FileReader();fr.onload=()=>ok(fr.result.split(',')[1]);fr.onerror=fail;fr.readAsDataURL(f);});
    const v=await job('transcribe',{suffix,bytes});$('answer').value=v.text;data.transcription=v.mapping;clearScore();
    status('전사한 내용을 원본과 대조하고 채점하세요.');
  }finally{$('scan').value='';}
});
$('grade').onclick=()=>task('선택한 판단 모델로 채점하는 중…',async()=>{
  if(!data.rubric||!$('answer').value.trim())throw Error('적용된 루브릭과 답안이 필요합니다.');
  const s=await job('grade',{rubric:data.rubric,answer:$('answer').value,threshold:Number($('threshold').value)});
  data.score=s;data.feedback=null;draw();status('항목별 점수와 근거를 확인하세요.');
});
$('finalize').onclick=()=>task('검수를 확정하는 중…',async()=>{
  const edits={};for(const [i,item] of data.score.items.entries()){
    const level=$('edit-'+i).value;if(level)edits[item.id]={level,reason:$('reason-'+i).value};
  }
  if(!$('reviewer').value.trim()) throw Error('검수자 이름을 입력하세요.');
  data.score=await job('finalize',{rubric:data.rubric,score:data.score,edits,reviewer:$('reviewer').value});
  data.feedback=null;draw();status('강사 검수를 확정했습니다.');
});
$('feedback').onclick=()=>task('선택한 생성 모델로 학생 피드백을 작성하는 중…',async()=>{
  data.feedback=await job('feedback',{rubric:data.rubric,answer:$('answer').value,score:data.score}); draw();status('원문 인용을 확인한 피드백 초안입니다.');
});
$('save').onclick=()=>task('저장 위치를 선택하세요.',async()=>{
  const saved=await api.save({rubric:data.rubric,answer:$('answer').value,score:data.score,feedback:data.feedback,transcription:data.transcription});
  status(saved?'결과 파일을 저장했습니다.':'저장을 취소했습니다.');
});
function accountUI(s){
  $('logins').replaceChildren();$('keys').replaceChildren();
  for(const [type,title,description] of [['chatgpt','ChatGPT','개인 비상업 연구용 · Sol 텍스트 생성 · ChatGPT 플랜 사용 동의'],
      ['google','Google','Neon 및 Decisions · 실험용 Cloud 프로젝트의 Desktop OAuth JSON 선택'],
      ['claude','Claude Console','Opus 생성 · ant CLI로 워크스페이스 로그인']]){
    const row=card('div','','account'), info=card('div',''), btn=card('button',type==='chatgpt'?'ChatGPT로 계속하기':'연결'), disconnect=card('button','연결 해제');
    info.append(card('strong',title+' · '+s[type]),card('p',description));row.append(info,btn);
    btn.onclick=()=>task(title+' 로그인을 기다리는 중…',async()=>{accountUI(await api.login(type));status('연결 상태를 확인하세요.');});
    if(!['미확인','미연결'].includes(s[type])){
      row.append(disconnect);disconnect.onclick=()=>task('연결 해제 중…',async()=>{accountUI(await api.logout(type));status('연결을 해제했습니다.');});
    }
    $('logins').append(row);
  }
  for(const [name,title] of [['jev','Jev · TypeSafe'],['openai','OpenAI'],['gemini','Gemini'],['anthropic','Claude']]){
    const row=card('div','','account'), label=card('label',title+' · '+(s.keys[name]?'키 설정됨':'키 없음')),
      input=card('input',''),btn=card('button','적용');
    input.type='password';input.autocomplete='off';input.placeholder='API 키';label.append(input);row.append(label,btn);
    btn.onclick=()=>task('키 적용 중…',async()=>{if(!input.value.trim())throw Error('API 키를 입력하세요.');
      accountUI(await api.key({name,value:input.value}));status('이 실행 세션에 키를 설정했습니다.');});
    if(s.keys[name]){const off=card('button','해제');row.append(off);
      off.onclick=()=>task('키 해제 중…',async()=>{accountUI(await api.key({name,value:''}));status('이 세션에서 키를 해제했습니다.');});}
    $('keys').append(row);
  }
}
api.state().then(accountUI).catch(e=>status(e.message,true));
