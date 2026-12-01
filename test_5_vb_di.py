import builtins
import json
import os
import re
import sys
import time
import unicodedata
import warnings
from datetime import datetime
from io import BytesIO
from urllib.parse import unquote, urlparse

import requests
import urllib3
from google import genai
from pypdf import PdfReader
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
URL_VB_DI = f"https://{HOST}/qlvb/vbdi.nsf/Default?OpenForm"
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

OUTGOING_LIMIT = 5  # Số lượng văn bản đi lấy để mở file ký số và quét căn cứ


def chuan_hoa(text):
    text = unicodedata.normalize("NFC", text or "")
    return re.sub(r"[ \t]+", " ", text)


def chuan_hoa_dong(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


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


def lay_danh_sach_vb_di_va_link(driver, limit=5):
    """Mở sổ văn bản đi và liệt kê tối đa limit văn bản đi (quét cả link tài liệu lẫn dòng có số hiệu)."""
    driver.get(URL_VB_DI)
    time.sleep(6)

    items = []
    seen = set()
    so_hieu_regex = re.compile(r"\b\d{1,6}/[A-Za-zÀ-ỹ][A-Za-zÀ-ỹ0-9_.\-]*(?:/[A-Za-zÀ-ỹ0-9_.\-]+)*\b")
    date_regex = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")

    def quet_khung(drv, depth=0):
        if depth > 6 or len(items) >= limit:
            return
        try:
            # 1. Tìm các link mở tài liệu / văn bản
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                if len(items) >= limit:
                    break
                href = a.get_attribute("href") or ""
                if not href or "javascript:" in href.casefold():
                    continue
                parsed = urlparse(href)
                path_low = parsed.path.casefold()
                if parsed.hostname == HOST and ".nsf" in path_low and "vbden.nsf" not in path_low:
                    if any(k in path_low for k in ("opendocument", "/0/", "/str/", "openform")):
                        if "default?openform" in path_low and depth == 0:
                            continue
                        base_u = href.split("?")[0]
                        row_txt = ""
                        try:
                            tr = a.find_element(By.XPATH, "./ancestor::tr[1]")
                            row_txt = chuan_hoa_dong(tr.text)
                        except Exception:
                            row_txt = chuan_hoa_dong(a.text)

                        m_so = so_hieu_regex.search(row_txt)
                        so_hieu = m_so.group(0) if m_so else chuan_hoa_dong(a.text)
                        m_ngay = date_regex.search(row_txt)
                        ngay = m_ngay.group(0) if m_ngay else ""

                        key = f"{base_u}|{so_hieu}"
                        if so_hieu and key not in seen:
                            seen.add(key)
                            items.append({
                                "so_hieu_di": so_hieu,
                                "ngay_ban_hanh": ngay,
                                "trich_yeu_di": row_txt[:300],
                                "url": href,
                            })
        except Exception as e:
            print(f"  [WARN] Lỗi quét link depth={depth}: {e}")

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(items) >= limit:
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
    return items[:limit]


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def mo_va_doc_pdf_ky_so(driver, detail_url):
    """Mở trang chi tiết văn bản đi, tìm file PDF ký số (ưu tiên dongdau) và trích xuất toàn văn."""
    if not detail_url:
        return "", ""
    try:
        driver.get(detail_url)
        time.sleep(2)
    except Exception:
        return "", ""

    files = []

    def quet_pdf(drv, depth=0):
        if depth > 6:
            return
        for link in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = link.get_attribute("href") or ""
            parsed = urlparse(href)
            if parsed.scheme != "https" or parsed.hostname != HOST:
                continue
            path = unquote(parsed.path)
            if "/$file/" in path.casefold() and path.casefold().endswith(".pdf"):
                filename = path.rsplit("/", 1)[-1]
                if not any(u == href for u, _ in files):
                    files.append((href, filename))

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_pdf(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_pdf(driver)
    if not files:
        return "", ""

    dongdau = [(u, f) for u, f in files if "dongdau" in f.casefold()]
    target_list = dongdau if dongdau else files
    target_list.sort(key=lambda x: lay_moc_thoi_gian_tu_ten_file(x[1]), reverse=True)
    pdf_url, fname = target_list[0]
    print(f"  -> Đã mở file ký số PDF: {fname}")

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": detail_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        resp = session.get(pdf_url, verify=False, timeout=30)
        if resp.status_code != 200:
            return fname, ""
        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]
        reader = PdfReader(BytesIO(pdf_data), strict=False)
        full_text = ""
        for page in reader.pages:
            t = page.extract_text()
            if t:
                full_text += t + "\n"
        return fname, full_text


def tach_phan_can_cu_trong_pdf(pdf_text):
    """Tách riêng phần 'Căn cứ...' trong file PDF ký số để quét tên/số hiệu văn bản căn cứ."""
    if not pdf_text:
        return ""
    clean = chuan_hoa(pdf_text)
    m_start = re.search(r"(?i)\bcăn\s+cứ\b", clean)
    if not m_start:
        return clean[:2500]

    sub = clean[m_start.start():]
    # Cắt tới trước phần Kính gửi / Quyết định / Nội dung điều hành chính nếu có
    m_end = re.search(r"(?i)\b(?:kính\s+gửi|quyết\s+định|điều\s+1|thực\s+hiện\s+công\s+văn|nội\s+dung)\b", sub[15:])
    if m_end:
        sub = sub[: 15 + m_end.start()]
    return sub[:3000].strip()


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=90, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def quet_can_cu_va_doi_chieu_vb_den(outgoing_docs, incoming_list):
    """Quét phần căn cứ trong file ký số của từng VB đi và đối chiếu tìm VB đến tương ứng."""
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Quy trình đối chiếu:
1. Với từng VĂN BẢN ĐI trong danh sách dưới đây, hãy đọc phần CĂN CỨ trong file PDF ký số (và trích yếu), liệt kê các văn bản được nêu trong căn cứ (số hiệu, tên văn bản).
2. Đối chiếu các văn bản trong căn cứ đó với DANH SÁCH VĂN BẢN ĐẾN để xem văn bản đi này thực hiện / trả lời / tham mưu cho VĂN BẢN ĐẾN nào.
3. CHỈ đặt "matched": true khi có căn cứ rõ ràng và chắc chắn (trùng số hiệu văn bản đến hoặc tên/nội dung văn bản căn cứ khớp trực tiếp với văn bản đến). Nếu không có căn cứ khớp rõ ràng thì đặt "matched": false và để "so_hieu_den": "".

DANH SÁCH VĂN BẢN ĐI (KÈM PHẦN CĂN CỨ TỪ FILE KÝ SỐ):
{json.dumps(outgoing_docs, ensure_ascii=False, indent=2)}

DANH SÁCH VĂN BẢN ĐẾN:
{json.dumps(incoming_list, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "van_ban_trong_can_cu": ["Tên hoặc số hiệu văn bản trích từ căn cứ"],
    "matched": false,
    "so_hieu_den": "",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Nêu căn cứ đối chiếu với VB đến hoặc lý do chưa khớp"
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

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        raw_items = lay_danh_sach_vb_di_va_link(driver, limit=OUTGOING_LIMIT)
        print(f"\n=== BƯỚC 1: LẤY {len(raw_items)} VĂN BẢN ĐI & MỞ FILE KÝ SỐ ===")

        outgoing_docs = []
        for idx, item in enumerate(raw_items, start=1):
            print(f"\n--- VB đi #{idx}: {item['so_hieu_di']} ---")
            fname, pdf_text = mo_va_doc_pdf_ky_so(driver, item.get("url", ""))
            phan_can_cu = tach_phan_can_cu_trong_pdf(pdf_text)

            m_sign = re.search(r"Giờ ký:\s*(\d{4})-(\d{2})-(\d{2})", pdf_text)
            ngay_ky_so = f"{m_sign.group(3)}/{m_sign.group(2)}/{m_sign.group(1)}" if m_sign else ""
            ngay_chot = ngay_ky_so or item.get("ngay_ban_hanh", "")

            print(f"  -> Ngày: {ngay_chot} | Phần căn cứ trích được: {chuan_hoa_dong(phan_can_cu)[:140]}")

            outgoing_docs.append({
                "stt": idx,
                "so_hieu_di": item["so_hieu_di"],
                "ngay_ban_hanh": ngay_chot,
                "trich_yeu_di": item["trich_yeu_di"],
                "ten_file_ky_so": fname,
                "phan_can_cu": phan_can_cu,
            })

        incoming_list = fetch_vb_den_from_sheet()
        print(f"\n=== BƯỚC 2: QUÉT CĂN CỨ & ĐỐI CHIẾU VỚI {len(incoming_list)} VĂN BẢN ĐẾN ===")

        if not outgoing_docs:
            print("[WARN] Không lấy được văn bản đi nào.")
            return 0

        results = quet_can_cu_va_doi_chieu_vb_den(outgoing_docs, incoming_list)
        print("\n=== KẾT QUẢ ĐỐI CHIẾU TỪ CĂN CỨ VĂN BẢN ĐI ===")
        print(json.dumps(results, ensure_ascii=False, indent=2))

        matched_only = [r for r in results if r.get("matched") and r.get("so_hieu_den")]
        if matched_only:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": matched_only},
                timeout=90,
                verify=False
            )
            print("\n=== PHẢN HỒI TỪ GOOGLE SHEETS ===")
            print(post_res.text)
        else:
            print("\n[INFO] Không có văn bản đi nào có căn cứ khớp rõ ràng với văn bản đến.")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
