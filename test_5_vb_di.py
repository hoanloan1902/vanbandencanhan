import builtins
import json
import os
import re
import sys
import time
import unicodedata
import warnings
from urllib.parse import urljoin, urlparse

import requests
import urllib3
from google import genai
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def print(*args, **kwargs):
    kwargs.setdefault("flush", True)
    builtins.print(*args, **kwargs)


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

HOST = "hscvkhcn.dienbien.gov.vn"
URL_LOGIN = f"https://{HOST}/qlvb/index.nsf"
URL_VB_DEN_VIEW = f"https://{HOST}/qlvb/vbden.nsf/Default?OpenForm"
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

MAX_VB_DEN_CHECK = 15  # Số văn bản đến kiểm tra mục Kết quả xử lý / Văn bản dự thảo


def chuan_hoa(text):
    text = unicodedata.normalize("NFC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def tao_trinh_duyet():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1366,900")
    options.accept_insecure_certs = True
    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(60)
    return driver


def dang_nhap(driver):
    if not OFFICE_PASSWORD:
        raise RuntimeError("Thiếu biến môi trường OFFICE_PASSWORD.")

    wait = WebDriverWait(driver, 40)
    driver.get(URL_LOGIN)

    user_input = wait.until(EC.visibility_of_element_located((By.NAME, "Username")))
    pass_input = wait.until(EC.visibility_of_element_located((By.NAME, "Password")))

    user_input.clear()
    user_input.send_keys(USERNAME)
    pass_input.clear()
    pass_input.send_keys(OFFICE_PASSWORD)

    form = pass_input.find_element(By.XPATH, "./ancestor::form[1]")
    form.find_element(By.CSS_SELECTOR, "input[type='submit']").click()
    wait.until(EC.invisibility_of_element_located((By.NAME, "Password")))
    print("-> Đăng nhập thành công vào hệ thống HSCV!")


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=90, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def thu_thap_link_chi_tiet_vb_den(driver, max_items=15):
    """Lấy danh sách link chi tiết văn bản đến trên hệ thống."""
    driver.get(URL_VB_DEN_VIEW)
    time.sleep(5)

    links_found = []
    seen = set()

    def quet_khung(drv, depth=0):
        if depth > 5 or len(links_found) >= max_items:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                if len(links_found) >= max_items:
                    break
                href = a.get_attribute("href") or ""
                if not href or "javascript:" in href.casefold():
                    continue
                parsed = urlparse(href)
                path_low = parsed.path.casefold()
                if parsed.hostname == HOST and "vbden.nsf" in path_low and (
                    "opendocument" in path_low or "/0/" in path_low or "/str/" in path_low
                ):
                    base_u = href.split("?")[0]
                    if base_u not in seen:
                        seen.add(base_u)
                        row_txt = ""
                        try:
                            tr = a.find_element(By.XPATH, "./ancestor::tr[1]")
                            row_txt = chuan_hoa(tr.text)
                        except Exception:
                            row_txt = chuan_hoa(a.text)
                        links_found.append({
                            "url": href,
                            "row_text": row_txt[:400]
                        })
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(links_found) >= max_items:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_khung(driver)
    return links_found


def doc_du_thao_va_vb_di_tu_chi_tiet_vb_den(driver, detail_url):
    """Mở trang chi tiết VB đến, tìm liên kết 'Văn bản dự thảo: DT...' và mở tiếp để lấy số hiệu VB đi."""
    try:
        driver.get(detail_url)
        time.sleep(2.5)
    except Exception:
        return {}

    so_ky_hieu_den = ""
    ngay_xl_xong = ""
    du_thao_list = []
    body_dump = ""

    def quet_chi_tiet(drv, depth=0):
        nonlocal so_ky_hieu_den, ngay_xl_xong, body_dump
        if depth > 5:
            return
        try:
            txt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            if len(txt) > len(body_dump):
                body_dump = txt[:3500]

            m_so = re.search(r"Số\s*/\s*ký\s*hiệu\s*:?\s*([^\s|]+(?:\s+[^\s|]+)?)", txt, re.IGNORECASE)
            if m_so and not so_ky_hieu_den:
                so_ky_hieu_den = m_so.group(1).strip()

            m_ngay = re.search(r"Ngày\s+xử\s+lý\s+xong\s*:?\s*(\d{2}/\d{2}/\d{4})", txt, re.IGNORECASE)
            if m_ngay and not ngay_xl_xong:
                ngay_xl_xong = m_ngay.group(1).strip()

            # Tìm link hoặc text có "Văn bản dự thảo" / "DT"
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                a_txt = chuan_hoa(a.text)
                href = a.get_attribute("href") or ""
                if "dự thảo" in a_txt.casefold() or re.search(r"\bDT\d+\b", a_txt):
                    full_u = urljoin(drv.current_url, href) if href else ""
                    if not any(d["ma_du_thao"] == a_txt for d in du_thao_list):
                        du_thao_list.append({"ma_du_thao": a_txt, "url": full_u})
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_chi_tiet(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_chi_tiet(driver)

    # Nếu chưa bắt được link dự thảo qua thẻ <a>, tìm mã DT... trong text trang
    if not du_thao_list:
        for m_dt in re.finditer(r"(?:Văn\s+bản\s+dự\s+thảo\s*:?\s*)?\b(DT\d+)\b", body_dump, re.IGNORECASE):
            ma = m_dt.group(1).upper()
            if not any(d["ma_du_thao"] == ma for d in du_thao_list):
                du_thao_list.append({"ma_du_thao": ma, "url": ""})

    # Mở từng liên kết dự thảo (nếu có URL) để xem số hiệu VB đi chính thức
    chi_tiet_du_thao = []
    for dt in du_thao_list:
        so_hieu_di = ""
        ngay_ban_hanh_di = ngay_xl_xong
        if dt.get("url"):
            try:
                driver.get(dt["url"])
                time.sleep(2)
                driver.switch_to.default_content()
                dt_body = chuan_hoa(driver.find_element(By.TAG_NAME, "body").text)
                m_di = re.search(
                    r"(?:Số\s*/\s*ký\s*hiệu\s*(?:văn\s*bản\s*đi)?|Số\s*văn\s*bản\s*đi)\s*:?\s*(\d{1,6}/[A-Za-zÀ-ỹ0-9_.\-]+)",
                    dt_body,
                    re.IGNORECASE,
                )
                if m_di:
                    so_hieu_di = m_di.group(1).strip()
                m_nbh = re.search(r"Ngày\s+(?:ban\s+hành|ký)\s*:?\s*(\d{2}/\d{2}/\d{4})", dt_body, re.IGNORECASE)
                if m_nbh:
                    ngay_ban_hanh_di = m_nbh.group(1).strip()
            except Exception:
                pass

        chi_tiet_du_thao.append({
            "ma_du_thao": dt["ma_du_thao"],
            "so_hieu_di": so_hieu_di,
            "ngay_ban_hanh_di": ngay_ban_hanh_di,
        })

    return {
        "so_ky_hieu_den": so_ky_hieu_den,
        "ngay_xl_xong": ngay_xl_xong,
        "du_thao": chi_tiet_du_thao,
        "snippet": body_dump[:1500],
    }


def chuan_hoa_ket_qua_voi_ai(extracted_items, incoming_sheet_list):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Dưới đây là thông tin bóc từ mục "Kết quả xử lý / Văn bản dự thảo" của các văn bản đến trên hệ thống và danh sách văn bản đến trên sheet.
Chỉ đánh dấu "matched": true khi thực sự có mã văn bản dự thảo (như DT12092...) hoặc số hiệu văn bản đi tương ứng rõ ràng với văn bản đến. Nếu chưa có dự thảo/văn bản đi thì đặt "matched": false và "so_hieu_den": "".

DỮ LIỆU BÓC TỪ CHI TIẾT VĂN BẢN ĐẾN:
{json.dumps(extracted_items, ensure_ascii=False, indent=2)}

DANH SÁCH VĂN BẢN ĐẾN TRÊN SHEET:
{json.dumps(incoming_sheet_list, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi hoặc mã dự thảo DT...",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "matched": false,
    "so_hieu_den": "",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Ghi rõ mã dự thảo / số hiệu VB đi lấy được"
  }}
]
"""
    res = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    return json.loads(raw)


def main():
    if not GOOGLE_WEB_APP_URL or not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GOOGLE_WEB_APP_URL hoặc GEMINI_API_KEY trong GitHub Secrets.")

    incoming_sheet_list = fetch_vb_den_from_sheet()
    print(f"[INFO] Đã tải {len(incoming_sheet_list)} văn bản đến từ sheet.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        detail_links = thu_thap_link_chi_tiet_vb_den(driver, max_items=MAX_VB_DEN_CHECK)
        print(f"[INFO] Tìm thấy {len(detail_links)} link chi tiết văn bản đến để kiểm tra dự thảo.")

        extracted = []
        for idx, item in enumerate(detail_links, start=1):
            info = doc_du_thao_va_vb_di_tu_chi_tiet_vb_den(driver, item["url"])
            if info:
                info["row_text"] = item["row_text"]
                extracted.append(info)
                print(
                    f"  [{idx}] VB đến: {info.get('so_ky_hieu_den') or '?'} | "
                    f"Dự thảo: {[d['ma_du_thao'] for d in info.get('du_thao', [])]} | "
                    f"VB đi: {[d['so_hieu_di'] for d in info.get('du_thao', []) if d.get('so_hieu_di')]}"
                )

        if not extracted:
            print("[INFO] Không có dữ liệu chi tiết văn bản đến nào được trích xuất.")
            return 0

        results = chuan_hoa_ket_qua_voi_ai(extracted, incoming_sheet_list)
        print("\n=== KẾT QUẢ RÁP DỰ THẢO / VB ĐI CHO VB ĐẾN ===")
        print(json.dumps(results, ensure_ascii=False, indent=2))

        matched_only = [r for r in results if r.get("matched") and r.get("so_hieu_den")]
        if matched_only:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": matched_only},
                timeout=90,
                verify=False,
            )
            print("\n=== PHẢN HỒI TỪ GOOGLE SHEETS ===")
            print(post_res.text)
        else:
            print("\n[INFO] Chưa có bản ghi nào có mã dự thảo/VB đi khớp rõ ràng để cập nhật.")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
