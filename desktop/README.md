# 서술형 채점실

Mac에서 실행하는 강사용 로컬 데스크톱 앱이다. v0.2.0의 루브릭 처리·점수 합산·검수·피드백 코드가 창 뒤에서 그대로 동작한다.

## 처음 실행

1. [Node.js LTS](https://nodejs.org/) 22.12 이상과 [Python](https://www.python.org/downloads/macos/) 3.10 이상을 준비한다.
2. 저장소 ZIP을 내려받아 압축을 풀고 최상위의 `Start-Mac.command`를 실행한다. 터미널에서 실행할 경우 저장소 폴더에서 `bash Start-Mac.command`를 입력한다. 첫 실행에는 인터넷으로 화면 실행에 필요한 패키지를 설치한다.
3. **예제 불러오기**를 누르면 공개 손익분기 답안의 모의 판정 6/10점과 근거가 열린다. 예제에는 실제 API 요청이 없다.
4. **계정 연결**에서 필요한 공급자를 연결한다. GitHub Actions secrets와 로컬 앱은 독립된 실행 환경이라 각각 등록한다.

## 계정별 사용 방법

| 선택 | 연결 순서 | 사용 범위 |
|---|---|---|
| ChatGPT 플랜 | 개인 비상업 연구에서 **ChatGPT로 계속하기**를 선택한다. 처음 한 번 Git을 사용해 고정 버전의 공식 DevKit을 별도 설치한다. 브라우저에서 계정과 플랜 사용을 승인한다. | 계정 목록에 GPT-6.2 Sol이 있을 때 텍스트 루브릭·피드백을 생성한다. ChatGPT 사용량을 적용한다. OpenAI Decisions와 이미지 전사는 OpenAI 프로젝트 키를 선택한다. |
| Google 로그인 | [Cloud](https://console.cloud.google.com/flows/enableapi?apiid=generativelanguage.googleapis.com)에서 Generative Language API를 켠다. Google Auth Platform에서 동의 화면·테스트 사용자를 설정하고 **Clients → Create client → Desktop app**의 JSON을 받는다. 앱의 **Google 연결**에서 이 JSON을 열고 브라우저에서 승인한다. | JSON의 프로젝트를 결제 프로젝트로 사용한다. 이 프로젝트를 Ultra 개발자 크레딧이 적용된 결제 계정에 연결한다. Gemini Decisions와 Gemini 4 Neon을 선택할 수 있다. |
| Claude Console | Mac에 공식 CLI를 설치한다. Homebrew 사용자는 `brew install anthropics/tap/ant`. 앱의 **Claude Console 연결**에서 로그인하고 Ultra API 크레딧을 받은 Console 조직과 워크스페이스를 선택한다. | 전용 CLI 프로필 `nonsul-grader`로 Opus 5.5의 루브릭·전사·피드백을 생성한다. Console의 API 사용량으로 기록된다. |
| API 키 | **계정 연결 → API 키로 연결**에서 공급자를 선택해 키를 입력한다. 또는 앱을 시작하는 터미널에 `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `TYPESAFE_API_KEY`를 설정한다. | Google·OpenAI는 판단과 생성, Claude는 생성, Jev는 판단에 쓴다. |
| Jev · TypeSafe | [TypeSafe Billing](https://console.typesafe.ai/settings/billing)에서 조직 잔액을 확인하고 [키](https://console.typesafe.ai/keys)를 만든다. 앱에 Jev 키를 입력하고 **판단 모델 → Jev**를 선택한다. | 답안과 루브릭을 받아 항목 등급과 선택 확률을 반환한다. 별칭 `jev-latest`와 응답의 모델 ID를 기록한다. 생성 모델은 따로 선택한다. |
| Laya | 기존 [로컬 Laya 실행 안내](../docs/general-grading.md)에 따라 서버를 127.0.0.1:8000에서 시작한다. | 로컬 참고 판정. 인증이 설정된 서버는 `LAYA_API_KEY` 환경변수를 쓴다. |

ChatGPT DevKit의 [비상업용 라이선스](https://github.com/openai/sign-in-with-chatgpt-devkit/blob/0a36fefeb913055c8c7a1a29b63d82b96b2e841a/LICENSE)는 개인 비상업 연구에 적용된다. 강사용 유료 상품 개발·운영에는 기본 설치의 OpenAI API 키 경로를 사용한다. DevKit은 기본 설치에 포함되지 않는다. [OpenAI 계정 연결](https://developers.openai.com/siwc) · [Google OAuth](https://ai.google.dev/gemini-api/docs/oauth) · [Claude Console 로그인](https://platform.claude.com/docs/en/manage-claude/authentication)

## 채점 순서

- 문제와 만점을 입력하고 필요하면 강의자료 본문·채점 지침·교사 기준을 넣는다. **루브릭 생성**은 선택한 생성 모델에 학생 답안 없이 문제·기준 자료만 보낸다. 교사가 직접 작성한 배점표를 쓸 때는 열을 `id | criterion | level | points | descriptor`로 구성한 [Markdown 표](../examples/grading/teacher-table.md)를 붙이고 **Markdown 배점표 적용**을 누른다.
- 항목을 펼쳐 등급별 배점을 읽는다. 답안 텍스트를 넣거나 MD·TXT를 불러온다. 이미지와 PDF는 **이미지 · PDF 전사**로 읽고 원문과 대조한다. PDF에는 앱의 Python 환경에 PyMuPDF 설치가 필요하다. 예를 들어 해당 환경에서 `python3 -m pip install PyMuPDF`를 실행한다. 다른 Python을 선택하려면 `NONSUL_PYTHON`에 실행 파일 경로를 지정한다.
- 판단 모델을 선택하고 **답안 채점**을 누른다. 미보정 선택 확률과 답안 인용을 보고 등급을 수정할 수 있다. 보류된 항목에는 등급과 변경 이유를 입력한 뒤 검수자를 적고 **검수 확정**을 누른다.
- **학생 피드백 생성**은 선택한 생성 모델에게 루브릭·답안·채점 결과를 보낸다. **결과 JSON 저장**으로 답안, 루브릭, 원본 해시, 점수, 선택 확률, 검수·피드백 및 전사 기록을 내보낸다. 다른 학생의 답안을 열면 같은 루브릭을 계속 사용할 수 있다. 여러 학생을 일괄 비교할 때는 기존 CLI나 GitHub 실험 워크플로를 사용한다.

## 저장 및 확인

키 입력란의 값과 Google 로그인 자격 증명은 실행 중 메모리에 보관한다. GitHub나 외부 서버에 키를 보관하는 기능은 없다. ChatGPT의 재로그인 정보는 OS 키 저장소로 보호한다. Claude는 공식 CLI가 관리하는 전용 프로필을 사용한다. 계정 연결 화면에서 연결을 해제할 수 있다. 작업 내용은 직접 저장한 JSON에 남고 앱을 종료하면 화면이 초기화된다.

기능 검증은 desktop에서 `npm ci`, `npm test`로 실행한다. 디스플레이가 있는 컴퓨터에서는 `npm run test:ui`로 실제 Electron 창의 예제·검수·저장 경로를 확인한다. 외부 계정 결과는 사용자가 로그인하거나 API 키를 등록한 뒤 각 공급자에서 별도로 확인한다.
