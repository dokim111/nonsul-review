# 서술형 채점실 · Nonsul Review

강사가 수리논술과 서술형 답안을 채점하고 검수하는 Python 도구입니다. 문제와 답안을 입력하면 기준별 점수와 그 근거를 검토할 수 있습니다. 데스크톱 화면에서는 첨삭 초안을 편집하고 학생용 PDF로 반환할 수 있습니다.

## 설치와 오프라인 예제

Python 3.10 이상에서 다음 명령을 실행하세요.

```shell
python -m pip install nonsul-review
nonsul-review --version
nonsul-grade demo --out grading-demo
```

예제는 패키지에 포함된 답안과 모의 응답을 사용합니다. API 키 없이 실행할 수 있으며 결과는 `grading-demo/example.score.json`에 저장됩니다. 새 답안의 AI 채점에는 사용자가 선택한 모델 연결이 필요합니다.

Tk가 설치된 Python 환경에서는 `nonsul-grade-app`으로 데스크톱 화면을 열 수 있습니다. Python 환경을 직접 구성하지 않는 강사는 [Mac·Windows용 앱](https://github.com/dokim111/nonsul-review/releases/tag/desktop-v0.1.10)을 내려받을 수 있습니다.

[명령줄 사용법](https://github.com/dokim111/nonsul-review/blob/v0.2.1/docs/general-grading.md) · [앱 사용법](https://github.com/dokim111/nonsul-review/blob/v0.2.1/docs/desktop-app.md) · [MIT 라이선스](https://github.com/dokim111/nonsul-review/blob/v0.2.1/LICENSE)
