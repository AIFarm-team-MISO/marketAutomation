from utils.global_logger import logger

import pandas as pd
from PIL import UnidentifiedImageError
from requests.exceptions import RequestException
from imageFilter.gpt_filter import classify_image, ImageClassificationError, ImageDecodeError
from imageFilter.image_identity import previous_batch_result

from imageFilter.imageFilterDictionary.dictionary_handler import load_dictionary, save_image_filter_dictionary
from utils.progress.calculate_progress import run_filtering_item_process

IMAGE_ERROR_STATUS = "이미지오류-건너뜀"
RESUMED_DECISIONS = {"재개-문자있음": "문자있음", "재개-문자없음": "문자없음", "재개-모호·통과": "모호·통과"}


'''
{
  "https://example.com/image1.jpg": {
    "product_code": "ZEN_14",
    "filtered_status": "문자있음",
    "filtered_text": ["filtered Text 1", "filtered Text 2"]
  },
  "https://example.com/image2.jpg": {
    "product_code": "판매자코드1",
    "filtered_status": "문자없음"
  },

'''

def process_image_urls_xlsx(sheet, image_column_name, seller_code_column_name, task_type="single"):
    """
    이미지 URL을 처리하여 문자 여부에 따라 필터링된 URL과 관련 데이터를 분류하는 함수.

    Parameters:
        sheet (pd.DataFrame): 엑셀 시트 데이터프레임.
        image_column_index (int): 이미지 URL이 위치한 열 인덱스.
        seller_code_column_index (int): 판매자 관리 코드가 위치한 열 인덱스.
        filtered_url_file (str): 기존 필터링된 URL 목록 파일 경로.

    Returns:
        dict: 필터링 결과, 문자 있음/없음 URL 목록, 새로운 URL 통계 정보.
    """
    logger.log_separator()
    logger.log("🖼️   이미지 URL 처리 시작 🖼️", level="INFO")
    logger.log(f"이미지필터링 작업타입: {task_type}", level="INFO", also_to_report=True, separator="none")

    try:
        image_positions = _image_row_positions(sheet, image_column_name)
        url_list = sheet[image_column_name].iloc[image_positions].tolist()
        seller_codes = sheet[seller_code_column_name].iloc[image_positions].tolist() if image_positions else []

        logger.log(f"이미지 갯수 : {len(url_list)} ", level="INFO", also_to_report=True, separator="none")
        # logger.log_list("이미지 URL ", url_list, level="INFO")

        filtered_result = load_dictionary(url_list, seller_codes)
        logger.log_list("filtered_result ", filtered_result, level="INFO")


        # 상태별 개수 초기화
        count_text_present = 0  # "문자있음" 개수
        count_text_absent = 0   # "문자없음" 개수
        count_ambiguous = 0
        count_new_image = 0     # "새로운이미지" 개수
        logger.log("📌 URL 사전대조 결과", level="INFO", also_to_report=True, separator="dash-1line")
        
        for status, image_url in filtered_result:
            # logger.log(f"상태: {status}, URL: {image_url}")
            if status in RESUMED_DECISIONS:
                status = "중복-" + RESUMED_DECISIONS[status]
            status = status.strip().lower()  # 공백 제거 및 소문자 변환

            # 상태별 카운트
            if status == "중복-문자있음":
                count_text_present += 1
            elif status == "중복-문자없음":
                count_text_absent += 1
            elif status == "중복-모호·통과":
                count_ambiguous += 1
            elif status == "새로운이미지":
                count_new_image += 1
            else:
                logger.log(f"⚠️ 예상치 못한 상태: {status}", level="WARNING")

        # 상태별 개수 로그 출력
        logger.log(f"총 '문자있음' 개수: {count_text_present}", level="INFO", also_to_report=True, separator="none")
        logger.log(f"총 '문자없음' 개수: {count_text_absent}", level="INFO", also_to_report=True, separator="none")
        logger.log(f"총 '모호·통과' 개수: {count_ambiguous}", level="INFO", also_to_report=True, separator="none")
        logger.log(f"사전에서 판정을 찾지 못한 상품 행: {count_new_image}개", level="INFO", also_to_report=True, separator="none")

        sheet = image_filtering_process(
            filtered_result, sheet, seller_code_column_name, image_column_name, task_type,
            image_row_positions=image_positions,
        )

        
        return sheet


    except Exception as e:
        logger.log(f"이미지 URL 처리(process_image_urls_xlsx) 중 오류 발생: {e}", level="ERROR")
        raise


def image_filtering_process(filtered_result, sheet, seller_code_column_name, image_column_name, task_type="single",
                            *, image_row_positions=None):
    """
    이미지 필터링 프로세스 실행.

    Parameters:
        filtered_result (list): 필터링된 결과 (상태, URL).
        sheet (pd.DataFrame): 엑셀 시트 데이터프레임.
        seller_code_column_name (str): 판매자 관리 코드 열 이름.

    Returns:
        pd.DataFrame: 필터링 결과가 반영된 데이터프레임.
    """

    process_type = "이미지필터링"

    logger.log_separator()
    logger.log("🔄 이미지 필터링 프로세스 시작", level="INFO")

    try:
        # URL 필터링 결과 분류
        # URL을 추출할 때 빠진 빈 셀 때문에 판매자 코드와 결과 행이 밀리지 않게 한다.
        if image_row_positions is None:
            image_row_positions = _image_row_positions(sheet, image_column_name)
        if len(image_row_positions) != len(filtered_result):
            raise ValueError("이미지 URL과 처리 대상 행의 개수가 일치하지 않습니다.")
        image_rows = sheet.iloc[image_row_positions]
        seller_codes = image_rows[seller_code_column_name].tolist() if image_row_positions else []
        run_filtering_item_process(filtered_result, process_type, task_type, seller_codes=seller_codes)
        data, filtered_urls, no_text_urls, ambiguous_urls, skipped_image_errors = filter_and_classify_urls(
            filtered_result, image_rows, seller_code_column_name
        )

        # 필터링 결과 저장
        if filtered_urls or no_text_urls or ambiguous_urls:
            resumed_urls = {url for status, url in filtered_result if status in RESUMED_DECISIONS}
            if resumed_urls:
                save_image_filter_dictionary(filtered_urls, no_text_urls, ambiguous_urls, resumed_urls=resumed_urls)
            else:
                save_image_filter_dictionary(filtered_urls, no_text_urls, ambiguous_urls)

        if "필터링결과" not in sheet.columns:
            sheet["필터링결과"] = ""


        # # 데이터프레임의 인덱스 확인
        # logger.log(f"현재 데이터프레임 인덱스: {sheet.index}", level="DEBUG")
        # # 인덱스를 0부터 시작하도록 재설정
        # sheet.reset_index(drop=True, inplace=True)
        logger.log(f"변경된 데이터프레임 인덱스: {sheet.index}", level="DEBUG")


        '''
            - 데이터 무결성 체크 -
            data 에는 필터링의 결과 (예: 중복-문자있음) 가 들어있고 
            이데이터가 기존의 데이터의 위치에 정확히 들어가야 하기 때문에
            sheet의 각행에 있는 url과 data의 url을 비교 

            : 결론적으로 각행에서 이미지url만 가져가서 비교후 다시 결과와 함께 
            동일한 행에 넣어주어야 되기 때문에 이작업이 필요.
        
        '''
        # 필터링 결과를 데이터프레임에 기록
        for idx, (status, image_url) in enumerate(data):
            try:
                row_position = image_row_positions[idx]

                        # 🔍 디버그 로그
                logger.log(f"🔍 [디버그] {idx + 1}번째 행 처리 중 - 상태: {status}, 이미지 URL: {image_url}", level="DEBUG")

                # ✅ 안전한 접근 (iloc 사용)
                if row_position >= len(sheet):
                    logger.log(f"⚠️ [경고] 유효하지 않은 인덱스 접근: {idx} (총 {len(sheet)}개 행)", level="WARNING")
                    continue

                # 📸 이미지 URL 가져오기
                cell_url = sheet.iloc[row_position][image_column_name] if pd.notna(sheet.iloc[row_position][image_column_name]) else ""

                # 🔄 URL 비교
                normalized_image_url = str(image_url).strip().lower()
                normalized_cell_url = str(cell_url).strip().lower()

                # ✅ 무결성 검사 및 필터링 결과 기록
                if normalized_image_url == normalized_cell_url:
                    sheet.iloc[row_position, sheet.columns.get_loc("필터링결과")] = status
                    logger.log(f"✅ [성공] 행 {idx + 1}: '{status}' 기록 완료.", level="INFO")
                else:
                    logger.log(f"⚠️ [불일치] 행 {idx + 1}: 기대값과 실제값 불일치", level="WARNING")


            except KeyError as ke:
                logger.log(f"❌ [키에러] 행 {idx  + 1} - {ke}", level="ERROR")
                raise
            except IndexError as ie:
                logger.log(f"❌ [인덱스에러] 행 {idx  + 1} - {ie}", level="ERROR")
                raise
            except Exception as e:
                logger.log(f"❌ [예외 발생] 행 {idx  + 1} - {type(e).__name__}: {e}", level="ERROR")
                raise



        logger.log("✅ 모든 필터링 결과가 성공적으로 기록되었습니다.", level="INFO")

        # 순회 중 행을 제거하면 뒤 상품의 위치가 달라지므로 기록을 마친 뒤 제외한다.
        if skipped_image_errors:
            sheet = sheet.loc[sheet["필터링결과"] != IMAGE_ERROR_STATUS].copy()
            logger.log(
                f"이미지 오류 상품 {skipped_image_errors}개를 출력 대상에서 제외했습니다.",
                level="WARNING", also_to_report=True, separator="none"
            )

        return sheet


    except Exception as e:
        logger.log(f"❌ 에러 발생: {e}", level="ERROR")
        raise



def _image_row_positions(sheet, image_column_name):
    if image_column_name not in sheet.columns:
        raise ValueError(f"열 '{image_column_name}'이(가) 데이터프레임에 존재하지 않습니다.")
    return [
        position for position, value in enumerate(sheet[image_column_name])
        if pd.notna(value) and str(value).startswith("http")
    ]


def extract_urls_from_column(sheet, image_column_name, task_type="single"):
    positions = _image_row_positions(sheet, image_column_name)
    return sheet[image_column_name].iloc[positions].tolist()


def filter_and_classify_urls(filtered_result, sheet, seller_code_column_name):
    """Return row statuses and newly classified URLs, keeping uncertain decisions in the sheet."""
    data, filtered_urls, no_text_urls, ambiguous_urls = [], [], [], []
    skipped_image_errors = 0
    new_decisions = {}
    cached_statuses = {"중복-문자있음", "중복-문자없음", "중복-모호·통과"}

    for i, (status, image_url) in enumerate(filtered_result):
        logger.log(f"▶️ {i+1} : {status}, {image_url} 처리 시작", level="INFO")
        if i >= len(sheet) or seller_code_column_name not in sheet.columns:
            raise ValueError(f"{i+1}번째 이미지에 대응하는 판매자 코드 열을 찾지 못했습니다.")
        seller_code = sheet.iloc[i][seller_code_column_name]
        if pd.isna(seller_code):
            raise ValueError(f"행 {i+1}에서 '{seller_code_column_name}' 열의 값이 없습니다.")

        if status in cached_statuses:
            data.append((status, image_url))
            continue
        if status in RESUMED_DECISIONS:
            decision = RESUMED_DECISIONS[status]
            if image_url in new_decisions:
                data.append(("중복-" + decision, image_url))
                continue
        elif status == "새로운이미지":
            previous = previous_batch_result(new_decisions, image_url, seller_code)
            if previous is not None:
                data.append((previous, image_url))
                continue
            try:
                decision = classify_image(image_url, seller_code=seller_code)
            except ImageClassificationError:
                raise
            except (RequestException, UnidentifiedImageError, ImageDecodeError) as error:
                data.append((IMAGE_ERROR_STATUS, image_url))
                skipped_image_errors += 1
                logger.log(
                    f"이미지 오류로 상품을 건너뜁니다. 판매자 코드: {seller_code}, "
                    f"URL: {image_url}, 오류: {error}",
                    level="WARNING", also_to_report=True, separator="none",
                )
                continue
        else:
            raise ValueError(f"알 수 없는 이미지 사전 상태: {status}")

        if decision == "문자있음":
            filtered_urls.append((seller_code, image_url, ""))
        elif decision == "문자없음":
            no_text_urls.append((seller_code, image_url))
        elif decision == "모호·통과":
            ambiguous_urls.append((seller_code, image_url))
        else:
            raise ImageClassificationError("이미지 판정 결과를 확인할 수 없습니다.")

        status = "중복-" + decision
        new_decisions[image_url] = (seller_code, status)
        data.append((status, image_url))

    logger.log(
        f"사전에 반영할 URL {len(new_decisions)}개 · 문자있음 {len(filtered_urls)}개 · "
        f"문자없음 {len(no_text_urls)}개 · 모호·통과 {len(ambiguous_urls)}개",
        level="INFO", also_to_report=True, separator="none",
    )
    return data, filtered_urls, no_text_urls, ambiguous_urls, skipped_image_errors
