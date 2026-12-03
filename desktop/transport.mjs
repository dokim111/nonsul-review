const services = {
  openai: {origin:'https://api.openai.com', paths:['/v1/decisions','/v1/responses']},
  gemini: {origin:'https://generativelanguage.googleapis.com',
    paths:['/v1beta/decisions','/v1beta/models/gemini-4-neon:generateContent']},
  anthropic: {origin:'https://api.anthropic.com', paths:['/v1/messages']},
  jev: {origin:'https://api.typesafe.ai', paths:['/v1/systemone']},
  laya: {origin:'http://127.0.0.1:8000', paths:['/v1/systemone']}
};

export async function callProvider(packet, connection, accounts, fetchImpl = fetch) {
  const {provider,route,body} = packet;
  const service = services[provider];
  if (!service?.paths.includes(route)) throw Error('지원하지 않는 공급자 경로입니다.');
  if (connection === 'plan') {
    if (provider !== 'openai' || route !== '/v1/responses') throw Error('ChatGPT 로그인은 텍스트 생성에 사용합니다.');
    const client = accounts.chatgpt;
    if (!client || !(await client.getSession()).sharing) throw Error('ChatGPT에 연결하고 플랜 사용을 허용하세요.');
    if (!(await client.listModels()).some(m => m.slug === body.model)) {
      throw Error('이 계정에서 선택한 Sol 모델을 사용할 수 없습니다. 생성 모델을 다시 선택하세요.');
    }
    const input = body.input[0].content;
    if (input.length !== 1 || input[0].type !== 'input_text') throw Error('ChatGPT 연결은 텍스트만 지원합니다.');
    const result = await client.streamResponse({model:body.model, instructions:body.instructions, input:input[0].text});
    return {output:[{content:[{type:'output_text',text:result.text}]}]};
  }
  const headers = {'Content-Type':'application/json'};
  if (provider === 'anthropic') headers['anthropic-version'] = '2023-06-01';
  if (connection === 'google' && provider === 'gemini') {
    if (!accounts.google) throw Error('Google Cloud 계정을 먼저 연결하세요.');
    const {token} = await accounts.google.client.getAccessToken();
    if (!token) throw Error('Google 액세스를 다시 승인하세요.');
    headers.Authorization = 'Bearer ' + token;
    headers['x-goog-user-project'] = accounts.google.project;
  } else if (connection === 'console' && provider === 'anthropic') {
    headers.Authorization = 'Bearer ' + await accounts.claudeToken();
  } else if (connection === 'key' || (connection === 'local' && provider === 'laya')) {
    const key = accounts.key(provider);
    if (!key && provider !== 'laya') throw Error(provider + ' API 키를 연결 설정에 입력하세요.');
    if (key) {
      if (provider === 'gemini') headers['x-goog-api-key'] = key;
      else if (provider === 'anthropic') headers['x-api-key'] = key;
      else headers.Authorization = 'Bearer ' + key;
    }
  } else throw Error('선택한 계정 방식을 확인하세요.');
  const res = await fetchImpl(service.origin + route, {method:'POST',headers,body:JSON.stringify(body),
    redirect:'error',signal:AbortSignal.timeout(150000)});
  if (!res.ok) throw Error(provider + ' HTTP ' + res.status + ' · 계정 권한, 잔액, 모델 접근 권한을 확인하세요.');
  return res.json();
}
