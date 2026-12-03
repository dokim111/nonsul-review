# 앱에서 내 API 키 쓰기와 GitHub 실험 설정

## 내 컴퓨터에서 앱을 쓸 때

**GitHub에 API 키를 등록하지 않아도 앱을 내려받고 실행할 수 있습니다.** 오프라인 예제, 텍스트 파일 열기, 고정 Markdown 배점표 적용, 강사 검수·저장에는 개발자 계정이 필요 없습니다.

첫 화면의 **계정 연결**에서 공급자별 API 키를 입력할 수 있습니다. 창이 작으면 상단에서 같은 메뉴를 여세요. 시험지의 문항 확인과 단건 검수 화면에서도 키를 설정할 수 있습니다.

1. 공급자 대시보드에서 발급해 둔 키의 **값**을 준비합니다. Google AI Studio의 표시 이름이 ‘Default Gemini API Key’여도 그대로 쓸 수 있습니다. 표시 이름은 본인이 구분하는 이름입니다.
2. 시험지 화면의 **문항 확인**에서 **판단**을 Jev 또는 Gemini Decisions로 선택합니다. **API 키 등록 → 판단 행의 키 입력**을 누릅니다. 단건 화면에서는 **채점과 검수 → 판단 API 키**를 사용합니다. 선택한 서비스의 키 값을 붙여 넣습니다. OpenAI Decisions도 같은 방식입니다.
3. 시험지 화면의 **생성** 선택란과 **API 키 등록 → 생성 행의 키 입력**은 배점표가 없는 문항의 루브릭 생성에 씁니다. 단건 화면에는 **채점 기준 → 생성 API 키**와 학생 피드백 기능이 있습니다. 생성과 판단에 같은 공급자를 쓰면 앱은 같은 키를 재사용합니다. 예를 들어 Gemini Decisions와 Gemini 생성 모델은 하나의 Gemini 키로 두 작업을 수행할 수 있습니다. Jev로 채점하고 Claude로 루브릭을 생성하려면 각각 하나가 필요합니다.
4. 첫 실험은 공개 예제 한 답안으로 하세요. 공급자 개발자 계정에 사용할 모델 권한과 잔액·한도가 있어야 합니다. 앱이 키를 요청하면 입력창에 붙여 넣습니다. 직접 입력한 값은 실행 중 메모리에 보관해 앱을 종료하면 사라집니다. 환경변수로 이미 등록한 경우에는 그 값을 사용할 수 있습니다.
5. 한 반이나 시험지 전체를 보낼 때는 화면에서 문항 수, 전사할 쪽, 대상 답안을 확인하세요. 스캔 이미지를 외부 생성 모델에 보내는 작업과, 정리한 문항·답안을 판단 모델에 보내는 작업에는 각각 해당 개발자 계정의 사용량이 반영됩니다.

| 앱의 모델 또는 작업 | 해당 공급자 | 환경변수 또는 GitHub Secret 이름 |
|---|---|---|
| Jev 판단 | TypeSafe | `TYPESAFE_API_KEY` |
| Gemini Decisions 판단, Gemini 생성 | Google | `GEMINI_API_KEY` |
| OpenAI Decisions 판단, OpenAI 생성 | OpenAI | `OPENAI_API_KEY` |
| Claude 생성 | Anthropic | `ANTHROPIC_API_KEY` |

## GitHub 서버에서 공개 15답안 벤치마크를 돌릴 때만

이 설정은 저장소 관리자용입니다. 자신의 키를 GitHub에 등록해도 내려받은 앱 사용자에게 전달되지 않습니다. 공개 앱을 배포하고 시험 빌드를 만드는 작업에는 위 네 키가 모두 필요 없습니다.

1. 저장소의 **Settings → Secrets and variables → Actions → Secrets**로 갑니다. Settings가 보이지 않으면 메뉴 오른쪽의 **…**를 확인하세요. [이 저장소의 Actions Secrets](https://github.com/dokim111/nonsul-review/settings/secrets/actions)
2. **New repository secret**을 누릅니다. **Name**에는 위 표의 대문자 이름을 정확히 적고, **Secret**에는 공급자가 발급한 실제 키 값을 붙여 넣은 뒤 **Add secret**을 누릅니다. 예를 들어 표시 이름이 ‘Default Gemini API Key’이면 Name은 `GEMINI_API_KEY`이고 Secret은 실제 키 문자열입니다.
3. 사용하려는 판단 모델에 대해서만 하나씩 반복합니다. Jev와 Gemini만 비교하려면 두 개만 등록하면 됩니다. 기존 **Primary decision benchmark**는 위 표의 처음 세 키를 각 공급자 작업에만 전달합니다. Claude 키는 이 세 모델 비교에서 읽지 않습니다. **Variables**는 모델명 같은 일반 설정에 사용하세요.
4. 저장소 **Actions → Primary decision benchmark → Run workflow → main → Run workflow**를 누릅니다. 이 단계부터 등록된 판단 모델의 실제 호출이 발생합니다. [공개 15답안 워크플로](https://github.com/dokim111/nonsul-review/actions/workflows/primary-grading.yml)
5. 끝난 실행을 열어 **Summary**에서 공급자별 결과를 확인하고 **Artifacts**의 `primary-…` 결과를 받습니다. 키가 비어 있는 공급자는 `not_run / no_credentials`로 기록됩니다. 초록색 완료 표시만으로 실측 성공 여부를 판단하기보다 응답 수·채점한 항목 수를 확인하세요.
6. 이미 완료한 비교를 재현하려는 목적이 없다면 해당 워크플로를 실행할 필요가 없습니다. 키 교체 시 같은 이름의 secret을 갱신하세요. 공개 저장소의 코드·README·이슈·PR·화면 캡처·앱 배포 파일에는 실제 키 값을 넣지 마세요.

참고 문서: [GitHub Actions의 secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets) · [수동 워크플로 실행](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
