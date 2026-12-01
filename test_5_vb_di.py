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
from urllib.parse import unquote, urljoin, urlparse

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
URL_HOSOCV = f"https://{HOST}/qlvb/hosocv.nsf/Default?openframeset&rand=0,917219806210422"
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

MAX_DT_CHECK = 10  # Số mã dự thảo (DT...) lấy từ danh sách đã ký duyệt để đi ngược
ALLOW_WRITE_SHEET = False  # Giữ False khi kiểm tra log để tránh ghi đè ngoài ý muốn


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


def lay_danh_sach_ma_dt(driver, limit=10):
    """Mở hosocv.nsf và thu thập các dòng có mã dự thảo DT... kèm link mở chi tiết."""
    driver.get(URL_HOSOCV)
    time.sleep(6)

    dt_items = []
    seen = set()
    dt_pattern = re.compile(r"\bDT\d+\b", re.IGNORECASE)

    def quet_khung(drv, depth=0):
        if depth > 6 or len(dt_items) >= limit:
            return
        try:
            for tr in drv.find_elements(By.TAG_NAME, "tr"):
                if len(dt_items) >= limit:
                    break
                row_txt = chuan_hoa(tr.text)
                m = dt_pattern.search(row_txt)
                if not m:
                    continue
                ma_dt = m.group(0).upper()
                if ma_dt in seen:
                    continue

                detail_url = ""
                for a in tr.find_elements(By.CSS_SELECTOR, "a[href]"):
                    href = a.get_attribute("href") or ""
                    if href and "javascript:" not in href.casefold():
                        detail_url = urljoin(drv.current_url, href)
                        break

                seen.add(ma_dt)
                dt_items.append({
                    "ma_dt": ma_dt,
                    "row_text": row_txt[:350],
                    "url": detail_url,
                })
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(dt_items) >= limit:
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
    return dt_items[:limit]


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def doc_pdf_dongdau_gan_nhat(driver, referer_url):
    """Tìm file PDF dongdau có thời gian mới nhất trên trang hiện tại và trích xuất nội dung."""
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
                fname = path.rsplit("/", 1)[-1]
                if not any(u == href for u, _ in files):
                    files.append((href, fname))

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
    pdf_url, chosen_name = target_list[0]

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": referer_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        resp = session.get(pdf_url, verify=False, timeout=30)
        if resp.status_code != 200:
            return chosen_name, ""
        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]
        reader = PdfReader(BytesIO(pdf_data), strict=False)
        text = ""
        for page in reader.pages:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return chosen_name, text


def di_nguoc_tu_dt_den_vb_den_va_han(driver, dt_item):
    """Từ mã DT -> mở chi tiết dự thảo lấy link VB đến -> mở VB đến -> đọc file dongdau mới nhất để quét hạn."""
    ma_dt = dt_item["ma_dt"]
    vb_den_url = ""
    so_hieu_den = ""
    ngay_xl_xong = ""
    body_vb_den = ""

    if dt_item.get("url"):
        try:
            driver.get(dt_item["url"])
            time.sleep(2.5)
        except Exception:
            pass

    def quet_link_vb_den(drv, depth=0):
        nonlocal vb_den_url, so_hieu_den
        if depth > 6 or vb_den_url:
            return
        for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = a.get_attribute("href") or ""
            txt = chuan_hoa(a.text)
            parsed = urlparse(href)
            path_low = parsed.path.casefold()
            if "vbden.nsf" in path_low or re.search(r"\d{1,6}/[A-Za-zÀ-ỹ0-9_.\-]+", txt):
                if "vbden.nsf" in path_low and href and "javascript:" not in href.casefold():
                    vb_den_url = urljoin(drv.current_url, href)
                    if "/" in txt:
                        so_hieu_den = txt
                    return
        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if vb_den_url:
                break
            try:
                drv.switch_to.frame(f)
                quet_link_vb_den(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_link_vb_den(driver)

    if not vb_den_url:
        return {
            "ma_dt": ma_dt,
            "so_hieu_den": "",
            "ngay_xl_xong": "",
            "file_dongdau": "",
            "pdf_snippet": "",
        }

    try:
        driver.get(vb_den_url)
        time.sleep(2.5)
    except Exception:
        pass

    def doc_trang_vb_den(drv, depth=0):
        nonlocal so_hieu_den, ngay_xl_xong, body_vb_den
        if depth > 6:
            return
        try:
            txt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            if len(txt) > len(body_vb_den):
                body_vb_den = txt[:3000]
            if not so_hieu_den:
                m_so = re.search(r"Số\s*/\s*ký\s*hiệu\s*:?\s*([^\s|]+(?:\s+[^\s|]+)?)", txt, re.IGNORECASE)
                if m_so:
                    so_hieu_den = m_so.group(1).strip()
            if not ngay_xl_xong:
                m_ngay = re.search(r"Ngày\s+xử\s+lý\s+xong\s*:?\s*(\d{2}/\d{2}/\d{4})", txt, re.IGNORECASE)
                if m_ngay:
                    ngay_xl_xong = m_ngay.group(1).strip()
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                doc_trang_vb_den(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    doc_trang_vb_den(driver)

    fname_dd, pdf_text = doc_pdf_dongdau_gan_nhat(driver, vb_den_url)
    return {
        "ma_dt": ma_dt,
        "so_hieu_den": so_hieu_den,
        "ngay_xl_xong": ngay_xl_xong,
        "file_dongdau": fname_dd,
        "vb_den_snippet": body_vb_den[:1200],
        "pdf_snippet": chuan_hoa(pdf_text)[:2500],
    }


def tong_hop_voi_ai(trace_items, incoming_sheet_list):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ dữ liệu đi ngược từ mã dự thảo (DT...) sang văn bản đến và nội dung file PDF ký số (dongdau) mới nhất:
1. Xác định số hiệu văn bản đến, ngày hoàn thành/ký số, và mốc hạn xử lý quét được trong văn bản đến / file PDF dongdau.
2. Đối chiếu với DANH SÁCH VĂN BẢN ĐẾN TRÊN SHEET. Chỉ đặt "matched": true khi có số hiệu văn bản đến hoặc căn cứ khớp rõ ràng; nếu không đủ căn cứ thì đặt "matched": false và "so_hieu_den": "".

DỮ LIỆU ĐI NGƯỢC TỪ MÃ DT:
{json.dumps(trace_items, ensure_ascii=False, indent=2)}

DANH SÁCH VĂN BẢN ĐẾN TRÊN SHEET:
{json.dumps(incoming_sheet_list, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "ma_dt": "DT...",
    "so_hieu_di": "",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "han_xu_ly_quet_duoc": "dd/mm/yyyy hoặc Không có hạn",
    "matched": false,
    "so_hieu_den": "",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Ghi rõ VB đến, hạn xử lý quét từ file dongdau và căn cứ đối chiếu"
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

        dt_list = lay_danh_sach_ma_dt(driver, limit=MAX_DT_CHECK)
        print(f"[INFO] Lấy được {len(dt_list)} mã dự thảo từ hosocv.nsf.")

        traces = []
        for idx, item in enumerate(dt_list, start=1):
            tr = di_nguoc_tu_dt_den_vb_den_va_han(driver, item)
            traces.append(tr)
            print(
                f"  [{idx}] {tr['ma_dt']} -> VB đến: {tr.get('so_hieu_den') or '?'} | "
                f"File dongdau: {tr.get('file_dongdau') or '-'}"
            )

        if not traces:
            print("[INFO] Không có dữ liệu mã DT nào để đối chiếu.")
            return 0

        results = tong_hop_voi_ai(traces, incoming_sheet_list)
        print("\n=== KẾT QUẢ ĐI NGƯỢC (DT -> VB ĐẾN -> HẠN TỪ FILE DONGDAU) ===")
        print(json.dumps(results, ensure_ascii=False, indent=2))

        matched_only = [r for r in results if r.get("matched") and r.get("so_hieu_den")]
        if ALLOW_WRITE_SHEET and matched_only:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": matched_only},
                timeout=90,
                verify=False,
            )
            print("\n=== PHẢN HỒI TỪ GOOGLE SHEETS ===")
            print(post_res.text)
        else:
            print(f"\n[INFO] Đang khóa ghi sheet (ALLOW_WRITE_SHEET={ALLOW_WRITE_SHEET}). Số dòng khớp: {len(matched_only)}.")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
