# 2026-12-08 기존 프로그램의 이미지 판정과 엑셀 출력

## 요청과 적용

marketAutomation에서 새 이미지의 합성 문구 판정만 GPT Terra로 전환하고 기존 JSON과 엑셀 작업 순서를 유지해 달라는 요청을 반영했다. 사전에 있던 URL은 그 판정을 재사용한다. 새 이미지에 확실한 합성 문구가 있으면 순환에서 제외하며, 실제 제품·소품의 인쇄와 모호한 경우에는 원본 링크를 사용한다. 적용 범위는 marketAutomation이다.

엑셀 검사 중 메뉴 1이 빈 문자열을 세 번째 인자로 넘겨 단독 저장을 건너뛰는 문제를 확인했다. 메뉴가 처리 함수의 기본값인 단독 모드를 사용하게 수정했다. 메뉴 4는 마켓에 설정된 이미지 검사 단계를 그대로 사용한다.

## 영향 파일

- `main.py`, `imageFilter/excel/image_processing_xlsx.py`, `imageFilter/gpt_filter.py`에 단독 메뉴 저장과 이미지 판정을 연결했다.
- `imageFilter/imageFilterDictionary/dictionary_handler.py`, `imageFilter/ocr_google/checkpoint.py`, `.gitignore`에 기존 JSON 추가 저장과 GPT 판정의 장별 재개를 반영했다.
- `utils/progress/calculate_progress.py`는 이미지 검사의 새 URL 수를 표시한다. `README.MD`, `imageFilter/RESUME_AND_DOWNLOAD.md`, `imageFilter/IMAGE_ERROR_SKIP.md`에 판정·실패 처리와 실행 방법을 기록했다.
- `tests/test_gpt_filter.py`, `tests/test_gpt_image_dictionary.py`, `tests/test_image_error_skip.py`, `tests/test_truncated_image_skip.py`, `tests/test_image_filter_workbooks.py`에서 API 응답, 기존 사전 호환, 오류·재개, 엑셀 출력을 검증한다.

## 검증과 범위

- 운영 사전은 읽기 전용으로 형식을 확인했다. URL 195,869개 중 문자있음 37,529개, 문자없음 158,340개였다.
- 기존 API 키로 합성 머그컵 이미지 2장을 실제 판정했다. 하단에 상품 홍보 문구를 넣은 사진은 문자있음, 배너가 없는 사진은 문자없음이었다. 시험용 사전에 기존 판정 2개를 두고 새 사진과 중복 URL을 섞어 5행짜리 `.xls`를 처리했다. 단독 출력은 5행 중 2행을 빨간색으로 표시했다. 같은 입력을 다시 순환용으로 처리한 출력은 3행이었으며 추가 호출은 0회였다. 저장된 두 `.xlsx`를 다시 열어 판매자 코드, 이미지 링크, 가격, 안내 시트를 대조했다.
- 별도 회귀 검사에서는 실제 메뉴 1과 메뉴 4를 선택하여 두 파일의 생성과 재열기를 검증했다. 배너·통과·모호 판정은 고정하고 상품명 가공·마켓별 별도 처리·로그는 격리했다. 참조 시트, 추가 이미지 열, 정렬과 행 강조가 유지됐다. 기존 가상환경에서 전체 자동 검사 30개가 통과했다.
- 실호출과 엑셀 검증에는 시험용 이미지·상품·사전·SQLite를 사용했다. 운영 엑셀과 판정 사전의 갱신, 실제 판매처 업로드, 전체 상품 일괄 실행은 검증 범위에서 제외했다.

현재 작업이 끝난 뒤 `F:\marketAutomation`에서 `.\myenv\Scripts\python.exe .\main.py`로 다음 실행을 시작하면 적용된다.
