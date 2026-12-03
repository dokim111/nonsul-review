import test from 'node:test';
import assert from 'node:assert/strict';
import {runWorker} from '../bridge.mjs';
import {callProvider} from '../transport.mjs';

const never = () => {throw Error('unexpected network request');};

test('offline replay and review use the installed scoring rules', async()=>{
  const {rubric,score}=await runWorker({action:'example'},never);
  assert.equal(score.is_demo,true); assert.equal(score.total,6); assert.equal(score.maximum,10);
  const final=await runWorker({action:'finalize',rubric,score,reviewer:'강사',edits:{}},never);
  assert.equal(final.status,'expert_final'); assert.equal(final.total,6);
  const saved=await runWorker({action:'export',rubric,score:final},never);
  assert.ok(saved.includes('10.0'));assert.ok(!saved.includes('_core_json'));
});
test('markdown import and an actual provider-shaped grading request',async()=>{
  const rubric=await runWorker({action:'import',problem:'상품 출시 여부',maximum:2,policy:'',
    teacher:'| R1 | 판단 | none | 0 | 오류 |\n| R1 | 판단 | full | 2 | 정확 |'},never);
  let calls=0;
  const score=await runWorker({action:'grade',rubric,answer:'보류한다.',judge:'jev',threshold:0},async packet=>{
    calls++; assert.equal(packet.body.model,'jev-latest');assert.equal(packet.route,'/v1/systemone');
    const answers={};
    for(const [id,q] of Object.entries(packet.body.questions)){
      const value=id==='grade_0'?'full':'b001';
      answers[id]={choice:value,probabilities:Object.fromEntries(Object.keys(q.criteria).map(k=>[k,Number(k===value)]))};
    }
    return {model:'test',answers};
  });
  assert.equal(calls,1);assert.equal(score.total,2);assert.equal(score.response_model,'test');
});
test('feedback verifies answer provenance and exact source quote',async()=>{
  const {rubric,answer,score}=await runWorker({action:'example'},never);
  const item=score.items.find(x=>x.evidence_text);
  const comment={criterion_id:item.id,block_id:item.evidence,quote:item.evidence_text,text:'계산을 확인해 보세요.'};
  const out=await runWorker({action:'feedback',rubric,answer,score,gen:'openai'},async p=>{
    assert.equal(p.route,'/v1/responses');
    return {output:[{content:[{type:'output_text',text:JSON.stringify({comments:[comment]})}]}]};
  });
  assert.equal(out.fixed_total,6);
  await assert.rejects(runWorker({action:'feedback',rubric,answer:'바꾼 답안',score,gen:'gemini'},never),/answer changed/);
});
test('rubric generation omits student answer and validates quote',async()=>{
  const input={action:'compile',problem:'근거를 쓰시오.',maximum:1,lecture:'사료 원문',gen:'anthropic',answer:'HIDDEN_STUDENT'};
  const result=await runWorker(input,async p=>{
    assert.equal(p.route,'/v1/messages');assert.ok(!JSON.stringify(p.body).includes(input.answer));
    return {content:[{type:'tool_use',name:'submit_result',input:{maximum:1,reference:'근거',
      items:[{id:'R1',criterion:'근거',levels:{none:{points:0,description:'없음'},full:{points:1,description:'제시'}},
        citations:[{source:'P',quote:'근거를',locator:'문제'}]}],conflicts:[]}}]};
  });
  assert.equal(result.maximum,1);
});
test('authenticated modes isolate the selected credential and billing project',async()=>{
  const cases=[['jev','/v1/systemone','key','Authorization','Bearer api-key'],
    ['openai','/v1/decisions','key','Authorization','Bearer api-key'],
    ['gemini','/v1beta/decisions','google','x-goog-user-project','my-project'],
    ['anthropic','/v1/messages','console','Authorization','Bearer workspace-token']];
  for(const [provider,route,mode,header,expected] of cases){
    const accounts={key:()=> 'api-key',claudeToken:async()=> 'workspace-token',
      google:{client:{getAccessToken:async()=>({token:'google-token'})},project:'my-project'}};
    await callProvider({provider,route,body:{}},mode,accounts,async (_url,options)=>{
      assert.equal(options.headers[header],expected);
      if(mode==='google'){assert.equal(options.headers.Authorization,'Bearer google-token');assert.ok(!('x-goog-api-key' in options.headers));}
      assert.equal(options.redirect,'error');return Response.json({answers:{}});
    });
  }
});
test('ChatGPT plan uses only consented text generation on a discovered model',async()=>{
  const packet={provider:'openai',route:'/v1/responses',body:{model:'gpt-6.2-sol',instructions:'json',
    input:[{content:[{type:'input_text',text:'문제'}]}]}};
  const client={getSession:async()=>({sharing:true}),listModels:async()=>[{slug:'gpt-6.2-sol'}],
    streamResponse:async options=>{assert.equal(options.input,'문제');return {text:'{}'};}};
  assert.equal((await callProvider(packet,'plan',{chatgpt:client},never)).output[0].content[0].text,'{}');
  for(const variant of [null,{getSession:async()=>({sharing:false})},{...client,listModels:async()=>[]}]){
    await assert.rejects(callProvider(packet,'plan',{chatgpt:variant},never));
  }
  await assert.rejects(callProvider({...packet,route:'/v1/decisions'},'plan',{chatgpt:client},never));
  await assert.rejects(callProvider({...packet,route:'https://other.invalid/api'},'key',{key:()=> 'secret'},never));
});
