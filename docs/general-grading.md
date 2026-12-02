# 서술형 범용 채점기

문제와 학생 답안을 넣으면 한 시험에 공통으로 적용할 루브릭을 한 번 만들고, 선택형 판단 모델이 각 답안의 기준별 등급과 근거 단락을 고른다. Python이 강사의 배점표대로 합산한다. 수리논술뿐 아니라 경영학의 계산·의사결정 문제를 바로 실험할 수 있도록 한국어 예제 두 건을 포함했다. 파일마다 익명 답안 하나, 한 실행에는 문제 하나를 사용한다.

## 1. 지금 실행하기

Python 3.10 이상. 저장소 루트에서 다음 명령을 실행한다. PDF 입력에는 documents 옵션이 필요하다.
```bash
python -m pip install -e '.[documents,dev]'
nonsul-grade demo --out results/demo
nonsul-grade import-md --problem examples/grading/problem.md --teacher-rubric examples/grading/teacher-table.md --maximum 10 --out results/teacher.json
python -m pytest -q
```
고정 응답 예제는 6/10점이다. 신규 채점 경로는 기존 nonsul-review 배포판의 일부이며, 원래 nonsul-review 명령도 사용할 수 있다. 이후 예제는 동일한 저장소 루트에서 실행한다.

## 2. 루브릭 없이 문제와 답안만 넣기

셸에서 사용할 공급자 키를 설정한 뒤 실행한다. 예제의 발문에 명시된 10점을 따른다. 총점이 발문과 기준에 모두 없으면 생성 모델이 100점으로 작성하도록 요청한다. 특정 총점이 필요하면 `--maximum`으로 고정한다.

```bash
python3 -m nonsul_review.grading run --problem examples/grading/problem.md --answers examples/grading/A01.md examples/grading/A02.md --gen openai --judge openai --out results/auto
```

`rubric.json`과 학생별 `A01.score.json`, `A02.score.json`이 생긴다. 루브릭을 만드는 호출에는 학생 답안이 전달되지 않는다. 비교실험이나 정규 평가에서는 다음 절차로 한 번 만든 루브릭을 읽고 확정한 다음, 여러 판단 모델에 같은 파일을 제공한다.

## 3. 교사 기준, 강의자료, 채점 지침

| 가지고 있는 자료 | 선택할 명령 | 적용 방식 |
|---|---|---|
| 배점과 등급을 정한 Markdown 표 | `import-md` | `examples/grading/teacher-table.md`의 5개 열 사용. 표의 배점을 직접 취한다. |
| 서술형으로 작성한 교사 기준 | `rubric --teacher-rubric 파일.md` | 생성 모델이 표준 등급표로 변환한다. 교사 원문의 점수·예외·별해와 대조한다. |
| 강의자료 | `rubric --lecture 파일` | 여러 번 지정 가능. 텍스트, Markdown, PPTX, 텍스트층 PDF를 읽고 원문 인용을 검증한다. |
| 시험 특성·부분점수 지침 | `rubric --policy 파일.md` | 계산 결과, 논리 연결, 연습시험 방법점 중 원하는 기준을 시험 단위로 지정한다. |
| 기존 nonsul-review 문제 YAML | `legacy --input 파일.yaml --partial 배점.json` | 원본 기준의 step, criteria, partial, points를 불러온다. 부분점이 정의된 항목별 수치는 교사가 JSON에 지정한다. |

```bash
python3 -m nonsul_review.grading rubric --problem examples/grading/problem.md --lecture examples/grading/lecture.md --policy examples/grading/policies/results.md --gen gemini --out results/result-policy.json
python3 -m nonsul_review.grading grade --rubric results/teacher.json --answers examples/grading/A01.md examples/grading/A02.md --judge openai --out results/class
```

`examples/grading/policies/`에는 세 가지 독립 파일이 있다. 계산 중심 시험은 판매량에 6/10점, 논증 중심 시험은 예상 이익에서 출시 결론을 이끌어내는 데 4/10점을 준다. 연습시험은 앞선 계산 실수가 일관되게 이어져도 유효한 후속 방법점을 인정한다. 격려하는 문체는 피드백의 `--tone encouraging`으로 별도 설정한다. `examples/grading/guidelines.md`는 이 선택지들을 비교하는 설명서다. 서로 다른 배점 지침을 한 시험에 동시에 넣지 않는다. 직접 가져온 표의 점수를 바꾸려면 표 사본을 수정하고 새 시험 버전으로 저장한다.

교사 서술문이나 강의자료에서 만드는 경우 모델이 작성한 기준마다 원문 인용이 있어야 한다. 프로그램은 인용 구절의 존재와 배점 합을 확인한다. 인용이 해당 배점을 학술적으로 지지하는지는 강사가 확인한다. 그림 위주의 강의자료는 PDF로 내보낸 후 전사해 읽을 수 있다. 텍스트층과 이미지가 섞인 슬라이드의 추출 결과는 원본 수식·그림과 함께 확인한다.

## 4. 판단 모델과 생성 모델 선택

| 역할 | 옵션 | 기본 모델 또는 선택 방법 | 환경 변수 |
|---|---|---|---|
| OpenAI 선택형 | `--judge openai` | `gpt-6-luna`, Decisions API | `OPENAI_API_KEY` |
| Google 선택형 | `--judge gemini` | `gemini-decision-1`, Decisions API | `GEMINI_API_KEY` |
| Jev 선택형 | `--judge jev --model 모델ID` | `python3 -m nonsul_review.grading models`로 계정의 현재 모델을 확인 | `TYPESAFE_API_KEY` |
| 참고용 Laya | `--judge laya` | Jev 호환 로컬 서버, 한국어 기본 `multilingual` | `LAYA_BASE_URL`, 인증을 켰으면 `LAYA_API_KEY` |
| GPT-6.2 Sol | `--gen openai` | `gpt-6.2-sol` | `OPENAI_API_KEY` |
| Gemini 4 Neon | `--gen gemini` | `gemini-4-neon` | `GEMINI_API_KEY` |
| Claude Opus 5.5 | `--gen anthropic` | `claude-opus-5-5` | `ANTHROPIC_API_KEY` |

키는 셸·비밀 저장소로 주입한다. 클라우드 모델을 선택한 단계에서는 해당 입력이 해당 제공사에 전송된다. 학생 이름과 수험번호는 반입 전에 제거한다. 실제 답안·응답 JSON·키는 공개 연구 저장소에 올리지 않는다. 로컬 판단만으로 운영할 경우 교사 표와 익명 텍스트 답안을 사용하고 생성 단계를 호출하지 않아도 된다.

Laya를 사용할 때는 별도 터미널에서 서버를 시작한다. 최초 가중치 다운로드, 추론 장치 메모리와 디스크 공간이 필요하다. 이 패키지는 가중치를 포함하지 않는다.

```bash
python -m pip install 'laya[serve]'
LAYA_HOST=127.0.0.1 laya-serve
```

기본 접속 주소는 `http://127.0.0.1:8000`이다. 한국어 체크포인트에는 `max_len=8192`를 요청한다. 입력 절단 정보를 알 수 있도록 서버의 `LAYA_JEV_STRICT`를 끈 기본 설정을 사용한다. 절단이 보고되면 관련 항목은 검수로 보낸다. 비용과 모델 결과를 비교하려면 루브릭·답안·보류 설정을 고정하고 공급자별 출력 디렉터리를 다르게 둔다. 토큰 사용량·응답 모델명·경과 시간은 공급자가 반환한 범위에서 기록한다. `actual_cost: null`은 비용 미확인이다.

## 5. 손글씨·수식·사진을 Markdown으로

```bash
python3 -m nonsul_review.grading transcribe --input photos/A03.pdf --gen anthropic --out results/transcripts/A03
python3 -m nonsul_review.grading grade --rubric results/teacher.json --answers results/transcripts/A03/answer.md --judge gemini --out results/scans
```

PNG·JPEG·WebP는 이미지를, PDF는 각 페이지의 렌더링을 선택한 생성 모델에 보낸다. 결과 폴더의 `answer.md`에는 학생이 실제로 적은 풀이와 LaTeX 수식이 들어간다. 교정·풀이 보충을 금지하는 전사 지침을 적용한다. `answer.map.json`은 각 인식 영역의 페이지(1부터), 왼쪽 위 기준 0~1 사각형, Markdown 줄 범위, 원본·전사본 해시를 담는다. 원문 이미지와 대응시켜 마이너스 부호, 부등호, 지수, 취소선, 그림을 확인한다. 일반 MD/TXT는 API 호출 없이 입력된다. 자동 전사에서 놓친 부호는 표식이 남지 않을 수 있어 사람의 원문 검수가 필요하다.

판독 불가 영역은 `[[판독불가]]`로 기록한다. 기본값으로 해당 답안 전체를 보류한다. 강사가 영향을 받는 부분을 확인하면 JSON `{"A03-answer":{"b004":["R3"]}}`을 `--impact-map`으로 넘겨 R3만 보류할 수 있다. `b004`는 앞의 메타데이터를 제외하고 빈 줄로 구분한 네 번째 답안 단락이다. `r001` 등의 원본 이미지 영역 ID와 구분한다. 원본 검수로 전사본을 고치면 새 폴더에서 다시 채점한다. `answer.map.json`의 해시는 최초 전사본에 대응한다.

## 6. 시험 기준일의 최신 정보 고정

시사·제도 문제에는 출제자가 정한 공개 출처에서 인용할 문장과 발행일을 지정한다. `examples/grading/source-template.json`을 복사해 실제 URL, 게시일, 인용문으로 바꾼 뒤 실행한다. 채점 시점에 학생별로 서로 다른 검색 결과가 들어가는 일을 피하기 위해 같은 시험은 동일한 근거 묶음을 쓴다.

```bash
python3 -m nonsul_review.grading snapshot --sources my-sources.json --as-of 2026-12-02 --out results/evidence.json
python3 -m nonsul_review.grading rubric --problem my-problem.md --evidence results/evidence.json --as-of 2026-12-02 --gen openai --out results/current-rubric.json
```

`snapshot`이 HTTPS 공개 HTML·텍스트·PDF를 실제 내려받아 인용 일치 여부를 확인하고 출처·게시일·취득일·문서 해시를 고정한다. 게시일은 강사가 입력하고 기준일 이후 자료는 거부한다. 강사가 먼저 확인한 발췌 JSON도 `--evidence`로 직접 넣을 수 있다. 이 경로에서는 온라인 진위 대조를 생략한다. 역사적 시험에는 해당 시점의 보관본 URL을 선택한다. 이 기능에서 학생 답안은 외부 출처로 전송되지 않는다.

## 7. 점수, 확실도, 강사 확정

| 결과 필드 | 해석 |
|---|---|
| `items[].level / points / maximum` | 판단 모델이 택한 등급과 교사가 정의한 배점. 모델은 임의 숫자를 적지 않는다. |
| `raw_probability / distribution` | 선택한 등급에 모델이 준 확률 및 모든 등급의 분포. 공급자 자체 `provider_confidence`는 별도 보관한다. |
| `evidence / evidence_text` | 선택된 답안 단락과 원문. 여러 단락은 whole, 해당 근거 없음은 absent로 기록한다. |
| `total / possible_range / review_reasons` | 모든 항목이 판정되면 제안 총점. 하나라도 보류되면 총점은 null이고 확정 가능한 범위와 사유를 돌려준다. |
| `calibrated_agreement / calibrated_total_agreement` | 독립적인 전문가 정답으로 보정한 경험적 일치율. 보정 표본이 없거나 해당 확률 구간 표본이 부족하면 null이다. |

`--threshold 0.75`는 선택 등급의 원확률이 0.75 미만인 항목을 보류하는 실험 예시다. 기본값 0은 원확률 임계 보류를 끄지만 미응답·거절·잘린 입력·판독 불가·양의 점수에 근거 부재 등의 보류 조건은 작동한다. 전체가 판정되면 가장 약한 항목의 원확률도 `lowest_item_probability`에 남긴다. 총점의 경험적 일치율은 별도의 독립 표본으로 그 신호를 보정해야 얻을 수 있다. 항목의 최소 구간 표본수는 항목 수, 총점의 최소 구간 표본수는 답안 수로 센다.

```bash
python3 -m nonsul_review.grading review-template --score results/class/A01.score.json --out results/A01.edits.json
# 생성된 JSON의 items에 변경할 항목을 입력한 뒤 확정한다.
python3 -m nonsul_review.grading finalize --rubric results/teacher.json --score results/class/A01.score.json --edits results/A01.edits.json --reviewer instructor-01 --out results/A01.final.json
python3 -m nonsul_review.grading feedback --rubric results/teacher.json --answer examples/grading/A01.md --score results/A01.final.json --gen anthropic --tone encouraging --out results/A01.feedback.json
```

예컨대 `items` 자리에 `{"R3":{"level":"none","reason":"원본에서도 10개로 기재됨"}}`을 넣을 수 있다. 자동 판정을 승인하면 그 항목은 비워 둔다. 보류 항목은 모두 해소해야 확정된다. 변경 사유와 원판정의 해시가 남는다. 피드백은 이미 정해진 점수로부터 별도 결과 파일에 작성한다. 프로그램이 피드백의 기준 ID와 인용문을 원문에서 대조한다. 문장 속 조언의 타당성과 표현은 강사가 확인해서 학생에게 전달한다.

## 8. 보고서 실험과 기존 프로젝트 연결

1. 수리논술과 경영학 문항을 나누고, 기준의 경계에 걸린 답안·정답·별해·계산 실수·판독 불가를 포함한다. 교사가 판단 모델 출력을 보기 전에 기준별 등급과 총점을 독립적으로 기록한다.
2. 세 주 모델(Jev, Gemini Decisions, OpenAI Decisions)에 동일한 문제와 확정 루브릭을 제공한다. Laya는 독립된 참고 채점기로 같은 자료를 실행한다. `examples/grading/labels-template.json`은 제공한 경영학 합성 답안의 수작업 예시다. `score_file` 경로는 manifest 기준이며 실행 실패도 행을 남겨 null로 적는다.
3. 완전히 판정된 답안에서 만점 대비 총점 절대오차를 계산한다. 항목 단위로는 전체 대비 판정 비율, 판정된 항목 중 교사 일치율, 전체 중 일치한 비율을 함께 쓴다. 보류가 많은 모델에 유리한 비교를 피할 수 있다.
4. 별도의 교사 판정 표본으로 0.2 폭 구간별 경험적 일치율을 학습한다. 총점은 교사 점수와 만점의 지정 비율 이내인 비율로 보정한다. `--tolerance 0.1`은 10점 만점에서 ±1점이다. 표본이 충분한 구간에서만 수치를 낸다. 같은 답안 해시의 보정·적용 중복은 거부한다. 새 시험에 대한 일반화를 보려면 문항 단위로 데이터 분할도 별도 설계한다. 단 두 건인 제공 예제로 신뢰도를 보고할 수는 없다.
5. 피드백은 동일 점수에 생성 모델만 바꿔 비교한다. 근거 정확성, 재작성 가능성, 강사 수정 여부, 강사의 직접 작업시간과 모델 대기시간을 따로 기록한다.

```bash
python3 -m nonsul_review.grading evaluate --manifest examples/grading/labels-template.json --out results/metrics.json
python3 -m nonsul_review.grading calibrate --manifest independent-calibration.json --tolerance 0.1 --min-support 20 --out results/calibration.json
python3 -m nonsul_review.grading apply-calibration --calibration results/calibration.json --score held-out/A03.score.json --out results/A03.calibrated.json
```

기존 프로젝트 파일을 적용할 때는 `nonsul-review/examples/ex-003` 등의 문제 YAML과 해당 문제의 익명 MD 답안을 사용한다. `--partial`에는 부분점 기준이 있는 원본 항목 ID만 쓴다. 예를 들어 기준이 r1 하나이면 `{"r1":1}`이다. 임의로 원래 배점의 절반을 부여하지 않는다. 원본 points가 없는 항목은 별도 JSON으로 만점을 제공한다. 공개 ex-003 예시는 원본의 등급을 보존하고 실험 배점을 0/1/2로 고정했다. 기존 답안의 YAML front matter는 판단 모델에 전달하지 않는다. 배점이 없는 기존 첨삭 과제는 이 절차를 통해 배점을 정한 뒤 비교할 수 있다.

## 9. 파일과 실행 기록

| 파일 | 담당 기능 |
|---|---|
| `nonsul_review.grading/providers.py` | 4개 판단 경로·3개 생성 경로, API 인증, 요청 및 응답 변환 |
| `documents.py`, `common.py`, `snapshots.py` | 자료 읽기, MD 전사와 위치 기록, 기준 생성·검증, 출처 고정 |
| `scoring.py` | 기준별 선택, 근거, 보류, 합산, 강사 최종 수정 |
| `calibration.py`, `evaluation.py` | 확실도 보정, 커버리지, 사람 판정과의 일치 및 오차 |
| `cli.py`, `tests/test_general_grading.py` | 명령 전체와 로컬 HTTP·오류·검수의 회귀 시험 |

배치 처리 중 일부 요청이 실패하면 성공한 결과는 유지하고 실패 파일명을 남긴다. 동일 명령을 같은 폴더에서 실행하면 완료한 답안을 재사용한다. 문제·답안·임계값·모델을 바꾼 실험은 새 출력 디렉터리를 사용한다. 실행 중 강제 종료로 `.grading.lock`이 남으면 해당 폴더에 동시에 쓰는 프로세스가 종료되었는지 확인한 뒤 잠금 파일만 제거한다. 요청 시간 초과 시 실제 서버의 처리·과금 여부는 공급자 로그에서 확인한다.

클라우드 경로는 요청·응답 형식과 오류 처리를 검증했다. 로컬 Laya는 별도 고정 체크포인트로 15개 답안을 실제 추론했다. PDF를 240 dpi로 렌더링한다. 전사·루브릭·피드백은 JSON 문자열의 제어문자를 검사한다. Claude는 전용 도구 호출로 JSON 객체를 반환한다. 원문 인용의 공백·줄바꿈 차이를 허용하며 인용 검증 실패 시 루브릭·피드백을 최대 한 번 재생성한다.

### 주 모델 비교와 공통 예제 재현

공개 합성 답안 15개(5문항)가 주 비교 자료다. 같은 시험 자료와 원확률 임계값 0을 사용한다. 세 공급자의 키 설정 후 아래 첫 명령은 공급자별 폴더와 비교 상태표를 쓴다. Jev의 예시 별칭은 `jev-latest`이며 실제 응답의 모델도 보존한다. 계정에서 사용할 수 있는 다른 ID는 `nonsul-grade models`로 확인해 `--jev-model`로 고정한다. 인증이 없는 경로는 `not_run`이며 표본이나 모델 보류에 포함하지 않는다.

```bash
python scripts/grading_benchmark.py --judge primary --jev-model jev-latest --out results/primary
```

GitHub Actions의 **Primary decision benchmark**를 수동 실행할 수 있다. 저장소 Actions secrets의 이름은 `TYPESAFE_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`이다. `JEV_MODEL`은 필요할 때 설정하는 저장소 변수다. 0.2.0 검토 브랜치에서 실험 워크플로를 도입한 커밋도 같은 비교를 한 번 실행한다. 한 공급자당 최대 15회의 채점 요청이며 일반 CI에는 외부 모델 호출이 없다. 각 공급자의 실행 요약, 채점 파일과 평가 지표는 별개의 artifact에 남는다.

`--suite math-extra`는 공개 ex-001(원래 만점 3·3·4), ex-002(기준당 시험 배점 2점)의 추가 답안 6개를 실행한다. 예시 등급은 각 문제의 공개 README에서 고정했다. 두 묶음의 분모를 구분한다. Laya의 기본 15답안 중 점수가 붙은 48항목의 일치는 27개, 같은 표본의 전부 충족 기준선은 38개다. 수리논술 보충 21항목에서는 Laya 7개, 전부 충족 17개였다. 집계와 오류 방향은 `ordinal_diagnostics`에 기록한다.


```bash
nonsul-grade legacy --input examples/ex-003/problem.yaml --maxima examples/grading/ex003-full-points.json --partial examples/grading/ex003-partial-points.json --out results/ex003-rubric.json
python scripts/grading_benchmark.py --judge openai --out results/comparison-openai
python scripts/grading_benchmark.py --judge gemini --out results/comparison-google
python scripts/grading_benchmark.py --judge jev --model YOUR_AVAILABLE_MODEL --out results/comparison-jev
python scripts/grading_benchmark.py --judge laya --out results/comparison-laya
```

정확한 12월 실행을 재현하려면 `convaiinnovations/laya-multilingual`의 리비전 `2ff4decc16921d75e8c311e69d088c68a660a17e`를 로컬 디렉터리에 내려받고 `LAYA_EXTRA_MODELS`에 이름 `research-ko`로 등록한다. 서버 환경은 CPU, 두 스레드, laya 0.5.10, torch 2.8.0+cpu, transformers 5.25.0이다. 클라이언트에서 `LAYA_REQUEST_MAX_LEN=8192`를 설정한 뒤 마지막 명령에 `--model research-ko`를 추가한다. 새 폴더에서 실행하면 설정, 평가 manifest, 요청별 점수·raw 응답, 입력 토큰과 상태 절단, 실패, 통계를 저장한다. `usage.state_tokens`는 답안과 기준을 넣은 공유 문맥 토큰 수이고 `input_tokens`는 여러 질문을 포함한 요청량이다. 체크포인트별 자르기와 서버 버전 차이를 고려해 결과를 읽는다. 포함된 자료는 기존 수리논술 기준 및 미리 작성한 합성 예시 기준이다. 독립 강사 두 명의 정답으로 해석하지 않는다.

### 공급자 및 기존 연구 원문

- [OpenAI Decisions](https://developers.openai.com/api/docs/guides/decisions) · [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
- [Google Decisions](https://codelabs.developers.google.com/getting-started-with-gemini-decisions-api) · [Gemini 4 Neon](https://aistudio.google.com/models/neon)
- [TypeSafe Jev API](https://api.typesafe.ai/openapi.json) · [Laya HTTP 서버·모델 카드](https://github.com/NandhaKishorM/laya)
- [Claude Opus 5.5](https://platform.claude.com/docs/en/models/opus-5-5/overview) · [기존 nonsul-review 실험 기준 버전](https://github.com/dokim111/nonsul-review/tree/df524940ba7eda5629ce50f7e011e663586b52b4)
