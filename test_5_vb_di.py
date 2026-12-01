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
from urllib.parse import unquote, urljoiimport builtins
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

TARGET_DT = "DT12246"
TARGET_VB_DEN = "9972/UBND-PVHCC"
ALLOW_WRITE_SHEET = False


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


def tim_va_mo_phan_tu_chua_text(driver, target_text, timeout_sleep=5):
    """Duyệt đệ quy mọi frame/iframe để tìm liên kết hoặc phần tử chứa target_text và mở."""
    opened_url = ""

    def quet(drv, depth=0):
        nonlocal opened_url
        if depth > 8 or opened_url:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                txt = chuan_hoa(a.text)
                href = a.get_attribute("href") or ""
                if target_text.casefold() in txt.casefold() and href and "javascript:" not in href.casefold():
                    full_u = urljoin(drv.current_url, href)
                    print(f"  -> Mở link [{txt}] -> {full_u}")
                    drv.get(full_u)
                    time.sleep(timeout_sleep)
                    opened_url = full_u
                    return

            elems = drv.find_elements(By.XPATH, f"//*[contains(normalize-space(.), '{target_text}')]")
            for el in reversed(elems):
                tag = el.tag_name.lower()
                if tag in ("a", "tr", "td", "span", "div"):
                    try:
                        drv.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                        el.click()
                        time.sleep(timeout_sleep)
                        opened_url = drv.current_url
                        print(f"  -> Đã click <{tag}> chứa '{target_text}' -> URL: {opened_url}")
                        return
                    except Exception:
                        continue
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if opened_url:
                break
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                if not opened_url:
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)
    return opened_url


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def tim_va_doc_dongdau_moi_nhat(driver, referer_url):
    """Tìm mọi file PDF dongdau / signed.pdf trên trang hiện tại và các frame, chọn bản có thời gian sau cùng."""
    time.sleep(3)
    files = []
    seen_urls = set()

    def quet_pdf(drv, depth=0):
        if depth > 8:
            return
        try:
            # Quét các thẻ <a> có href trỏ tới file hoặc text có dongdau / .pdf
            for a in drv.find_elements(By.CSS_SELECTOR, "a"):
                href = a.get_attribute("href") or ""
                txt = chuan_hoa(a.text)
                decoded_href = unquote(href)
                fname_from_href = decoded_href.split("?")[0].rsplit("/", 1)[-1]
                candidate_name = fname_from_href if ".pdf" in fname_from_href.casefold() else txt

                is_pdf_or_dongdau = (
                    ".pdf" in decoded_href.casefold()
                    or ".pdf" in txt.casefold()
                    or "dongdau" in decoded_href.casefold()
                    or "dongdau" in txt.casefold()
                )
                if not is_pdf_or_dongdau:
                    continue

                full_u = urljoin(drv.current_url, href) if href and "javascript:" not in href.casefold() else ""
                key = f"{full_u}|{candidate_name}"
                if key not in seen_urls:
                    seen_urls.add(key)
                    files.append((full_u, candidate_name, a))
        except Exception as e:
            print(f"  [WARN] Lỗi quét PDF depth={depth}: {e}")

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
        print("  [WARN] Không tìm thấy file PDF dongdau nào trên trang VB đến.")
        return "", ""

    dongdau_items = [x for x in files if "dongdau" in x[1].casefold() or "dongdau" in x[0].casefold()]
    target_list = dongdau_items if dongdau_items else files
    target_list.sort(key=lambda x: lay_moc_thoi_gian_tu_ten_file(x[1]), reverse=True)

    print(f"  -> Tìm thấy {len(target_list)} file ứng viên:")
    for i, (_, fn, _) in enumerate(target_list, start=1):
        print(f"     {i}. {fn} | Mốc thời gian: {lay_moc_thoi_gian_tu_ten_file(fn)}")

    pdf_url, chosen_name, elem = target_list[0]
    print(f"  -> Chọn file dongdau sau cùng: {chosen_name}")

    if not pdf_url:
        try:
            elem.click()
            time.sleep(3)
            pdf_url = driver.current_url
        except Exception:
            pass

    if not pdf_url:
        return chosen_name, ""

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": referer_url or driver.current_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        resp = session.get(pdf_url, verify=False, timeout=35)
        if resp.status_code != 200:
            print(f"  [WARN] Tải file lỗi HTTP {resp.status_code} từ {pdf_url}")
            return chosen_name, ""

        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]

        reader = PdfReader(BytesIO(pdf_data), strict=False)
        all_pages_text = []
        for idx_p, page in enumerate(reader.pages, start=1):
            t = page.extract_text()
            if t:
                all_pages_text.append(f"--- Trang {idx_p} ---\n{t}")
        full_text = "\n".join(all_pages_text)
        return chosen_name, full_text


def trich_han_xu_ly_bang_ai(ma_dt, so_vb_den, ten_file_dongdau, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Hãy đọc nội dung file ký số {ten_file_dongdau} của văn bản đến {so_vb_den} (liên kết với mã dự thảo {ma_dt}) để trích xuất các mốc hạn xử lý / thời hạn gửi báo cáo, rà soát, tham mưu.

NỘI DUNG FILE DONGDAU:
{pdf_text[:8000]}

Trả về duy nhất JSON Object (không giải thích thêm):
{{
  "ma_dt": "{ma_dt}",
  "so_hieu_den": "{so_vb_den}",
  "ten_file_dongdau": "{ten_file_dongdau}",
  "han_xu_ly_chinh": "dd/mm/yyyy hoặc nêu rõ mốc hạn chính",
  "cac_moc_han_chi_tiet": ["Liệt kê từng mốc hạn và đối tượng/nội dung tương ứng"],
  "ghi_chu": "Tóm tắt ngắn gọn căn cứ thời hạn trong file"
}}
"""
    res = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    return json.loads(raw)


def main():
    if not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong GitHub Secrets.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        print(f"\n=== BƯỚC 1: MỞ TRANG HỒ SƠ CÔNG VIỆC & BẤM VÀO MÃ DỰ THẢO {TARGET_DT} ===")
        driver.get(URL_HOSOCV)
        time.sleep(6)
        tim_va_mo_phan_tu_chua_text(driver, TARGET_DT, timeout_sleep=5)

        print(f"\n=== BƯỚC 2: BẤM VÀO VĂN BẢN ĐẾN {TARGET_VB_DEN} ===")
        vb_den_url = tim_va_mo_phan_tu_chua_text(driver, TARGET_VB_DEN, timeout_sleep=5)

        print(f"\n=== BƯỚC 3: TÌM FILE DONGDAU CÓ THỜI GIAN KÝ SỐ SAU CÙNG & ĐỌC HẠN XỬ LÝ ===")
        fname_dd, pdf_text = tim_va_doc_dongdau_moi_nhat(driver, vb_den_url)

        if not pdf_text.strip():
            print("[WARN] Không trích xuất được nội dung chữ từ file dongdau.")
            return 0

        print("\n--- NỘI DUNG TRÍCH TỪ FILE DONGDAU (RÚT GỌN) ---")
        print(chuan_hoa(pdf_text)[:2000])

        ket_qua = trich_han_xu_ly_bang_ai(TARGET_DT, TARGET_VB_DEN, fname_dd, pdf_text)
        print("\n=== KẾT QUẢ TRÍCH HẠN TỪ FILE DONGDAU ===")
        print(json.dumps(ket_qua, ensure_ascii=False, indent=2))

        if ALLOW_WRITE_SHEET and GOOGLE_WEB_APP_URL:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": [ket_qua]},
                timeout=90,
                verify=False,
            )
            print("\n=== PHẢN HỒI GOOGLE SHEETS ===")
            print(post_res.text)
        else:
            print(f"\n[INFO] Đang giữ ALLOW_WRITE_SHEET={ALLOW_WRITE_SHEET} (không ghi/xóa sheet).")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())n, urlparse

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

TARGET_DT = "DT12246"
TARGET_VB_DEN = "9972/UBND-PVHCC"
ALLOW_WRITE_SHEET = False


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


def tim_va_mo_phan_tu_chua_text(driver, target_text, timeout_sleep=4):
    """Duyệt đệ quy mọi frame/iframe để tìm phần tử hoặc link chứa target_text và mở."""
    clicked_or_url = ""

    def quet(drv, depth=0):
        nonlocal clicked_or_url
        if depth > 8 or clicked_or_url:
            return
        try:
            # Ưu tiên thẻ <a> có chứa target_text
            links = drv.find_elements(By.CSS_SELECTOR, "a[href]")
            for a in links:
                txt = chuan_hoa(a.text)
                href = a.get_attribute("href") or ""
                if target_text.casefold() in txt.casefold() and href and "javascript:" not in href.casefold():
                    full_u = urljoin(drv.current_url, href)
                    print(f"  -> Tìm thấy link [{txt}] -> {full_u}")
                    drv.get(full_u)
                    time.sleep(timeout_sleep)
                    clicked_or_url = full_u
                    return

            # Nếu không có thẻ <a> trực tiếp, thử click phần tử chứa text (nếu có onclick / row)
            elems = drv.find_elements(By.XPATH, f"//*[contains(normalize-space(.), '{target_text}')]")
            for el in reversed(elems):
                tag = el.tag_name.lower()
                if tag in ("a", "tr", "td", "span", "div"):
                    try:
                        el.click()
                        time.sleep(timeout_sleep)
                        clicked_or_url = drv.current_url
                        print(f"  -> Đã click phần tử <{tag}> chứa '{target_text}' (URL hiện tại: {clicked_or_url})")
                        return
                    except Exception:
                        continue
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if clicked_or_url:
                break
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                if not clicked_or_url:
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)
    return clicked_or_url


def lay_moc_thoi_gian_tu_ten_file(filename):
    """Trích mốc thời gian ký số / đóng dấu sau cùng từ tên file."""
    cac_moc = []
    # Bắt các cụm ngày giờ dạng dd-mm-yyyy_HHhMMpSS hoặc dd.mm.yyyy_HHhMMpSS hoặc dd-mm-yyyy-HH-MM-SS
    patterns = [
        r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})",
    ]
    for pat in patterns:
        for m in re.finditer(pat, filename):
            try:
                d, mo, y, h, mi, s = map(int, m.groups())
                cac_moc.append(datetime(y, mo, d, h, mi, s))
            except ValueError:
                pass
    return max(cac_moc) if cac_moc else datetime.min


def tim_va_doc_dongdau_moi_nhat(driver, referer_url):
    """Tìm tất cả file PDF dongdau trên trang VB đến hiện tại, chọn bản có thời gian sau cùng và đọc text."""
    files = []

    def quet_pdf(drv, depth=0):
        if depth > 8:
            return
        try:
            for link in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                href = link.get_attribute("href") or ""
                parsed = urlparse(href)
                if parsed.scheme != "https" or parsed.hostname != HOST:
                    continue
                path = unquote(parsed.path)
                fname = path.rsplit("/", 1)[-1]
                if path.casefold().endswith(".pdf") and "dongdau" in fname.casefold():
                    full_u = urljoin(drv.current_url, href)
                    if not any(u == full_u for u, _ in files):
                        files.append((full_u, fname))
        except Exception:
            pass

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
        print("  [WARN] Không tìm thấy file PDF dongdau nào trên trang VB đến.")
        return "", ""

    files.sort(key=lambda x: lay_moc_thoi_gian_tu_ten_file(x[1]), reverse=True)
    print(f"  -> Tìm thấy {len(files)} file dongdau. Các file đã sắp xếp theo thời gian mới nhất:")
    for i, (_, fn) in enumerate(files, start=1):
        print(f"     {i}. {fn} (moc={lay_moc_thoi_gian_tu_ten_file(fn)})")

    pdf_url, chosen_name = files[0]
    print(f"  -> Chọn file dongdau sau cùng: {chosen_name}")

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": referer_url or driver.current_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        resp = session.get(pdf_url, verify=False, timeout=35)
        if resp.status_code != 200:
            print(f"  [WARN] Tải PDF lỗi HTTP {resp.status_code}")
            return chosen_name, ""

        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]

        reader = PdfReader(BytesIO(pdf_data), strict=False)
        all_pages_text = []
        for idx_p, page in enumerate(reader.pages, start=1):
            t = page.extract_text()
            if t:
                all_pages_text.append(f"--- Trang {idx_p} ---\n{t}")
        full_text = "\n".join(all_pages_text)
        return chosen_name, full_text


def trich_han_xu_ly_bang_ai(ma_dt, so_vb_den, ten_file_dongdau, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Hãy đọc kỹ nội dung văn bản đến (file ký số {ten_file_dongdau}) gắn với mã dự thảo {ma_dt} và văn bản đến {so_vb_den} để trích xuất các mốc hạn xử lý / thời hạn gửi báo cáo, rà soát, tham mưu.

NỘI DUNG FILE DONGDAU:
{pdf_text[:8000]}

Trả về duy nhất JSON Object (không giải thích thêm):
{{
  "ma_dt": "{ma_dt}",
  "so_hieu_den": "{so_vb_den}",
  "ten_file_dongdau": "{ten_file_dongdau}",
  "han_xu_ly_chinh": "dd/mm/yyyy hoặc nêu rõ mốc hạn chính",
  "cac_moc_han_chi_tiet": ["Liệt kê từng mốc hạn và đối tượng/nội dung tương ứng"],
  "ghi_chu": "Tóm tắt ngắn gọn căn cứ thời hạn trong file"
}}
"""
    res = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    return json.loads(raw)


def main():
    if not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong GitHub Secrets.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        print(f"\n=== BƯỚC 1: MỞ TRANG HỒ SƠ CÔNG VIỆC & BẤM VÀO MÃ DỰ THẢO {TARGET_DT} ===")
        driver.get(URL_HOSOCV)
        time.sleep(6)
        tim_va_mo_phan_tu_chua_text(driver, TARGET_DT, timeout_sleep=4)

        print(f"\n=== BƯỚC 2: BẤM VÀO VĂN BẢN ĐẾN {TARGET_VB_DEN} ===")
        vb_den_url = tim_va_mo_phan_tu_chua_text(driver, TARGET_VB_DEN, timeout_sleep=4)

        print(f"\n=== BƯỚC 3: TÌM FILE DONGDAU CÓ THỜI GIAN KÝ SỐ SAU CÙNG & ĐỌC HẠN XỬ LÝ ===")
        fname_dd, pdf_text = tim_va_doc_dongdau_moi_nhat(driver, vb_den_url)

        if not pdf_text.strip():
            print("[WARN] Không trích xuất được nội dung chữ từ file dongdau.")
            return 0

        print("\n--- NỘI DUNG TRÍCH TỪ FILE DONGDAU (RÚT GỌN) ---")
        print(chuan_hoa(pdf_text)[:2000])

        ket_qua = trich_han_xu_ly_bang_ai(TARGET_DT, TARGET_VB_DEN, fname_dd, pdf_text)
        print("\n=== KẾT QUẢ TRÍCH HẠN TỪ FILE DONGDAU ===")
        print(json.dumps(ket_qua, ensure_ascii=False, indent=2))

        if ALLOW_WRITE_SHEET and GOOGLE_WEB_APP_URL:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": [ket_qua]},
                timeout=90,
                verify=False,
            )
            print("\n=== PHẢN HỒI GOOGLE SHEETS ===")
            print(post_res.text)
        else:
            print(f"\n[INFO] Đang giữ ALLOW_WRITE_SHEET={ALLOW_WRITE_SHEET} (không ghi/xóa sheet).")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
