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
from urllib.parse import unquote, urljoin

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

TARGET_DT = "DT12177"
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


def mo_phan_tu_theo_text(driver, target_text, timeout_sleep=5):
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


def tim_va_mo_vb_den_lien_ket(driver):
    """Tìm số ký hiệu văn bản đến có chữ cái (vd: 10747/UBND-PVHCC), tránh nhầm ngày dd/mm như 18/11."""
    so_den = ""
    link_den = ""
    pattern_so = re.compile(r"\b\d{1,6}/[A-Za-zÀ-ỹĐđ][A-Za-zÀ-ỹĐđ0-9_.-]*(?:[&/-][A-Za-zÀ-ỹĐđ0-9_.-]+)*\b")

    def quet(drv, depth=0):
        nonlocal so_den, link_den
        if depth > 8 or link_den:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                href = a.get_attribute("href") or ""
                txt = chuan_hoa(a.text)
                h_low = href.casefold()
                if "vbden.nsf" in h_low and ("opendocument" in h_low or "/str/" in h_low or "/0/" in h_low):
                    link_den = urljoin(drv.current_url, href)
                    m_so = pattern_so.search(txt)
                    so_den = m_so.group(0) if m_so else txt
                    return

            body_txt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            for m_lbl in re.finditer(r"Văn\s*bản\s*đến\s*:?\s*", body_txt, re.IGNORECASE):
                sub = body_txt[m_lbl.end(): m_lbl.end() + 140]
                m_so = pattern_so.search(sub)
                if m_so:
                    so_den = m_so.group(0).strip()
                    return
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if link_den or so_den:
                break
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                if not (link_den or so_den):
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)

    if link_den:
        print(f"  -> Mở trực tiếp link VB đến [{so_den or 'chi tiết'}] -> {link_den}")
        driver.get(link_den)
        time.sleep(5)
        return so_den, link_den

    if so_den:
        print(f"  -> Tìm thấy số hiệu VB đến liên kết: {so_den}")
        opened = mo_phan_tu_theo_text(driver, so_den, timeout_sleep=5)
        return so_den, opened

    return "", ""


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def la_tai_lieu_khong_phai_van_ban(name):
    low = (name or "").casefold()
    return any(
        k in low
        for k in (
            "huong dan",
            "huong_dan",
            "tai lieu",
            "tai_lieu",
            "bteadapter",
            "chuyen vien",
            "lanh dao",
            "van thu",
        )
    )


def tim_va_doc_pdf_ky_so_moi_nhat(driver, referer_url):
    """Chỉ chọn file PDF văn bản ký số/đính kèm (không bắt buộc tiền tố dongdau), ưu tiên mốc thời gian sau cùng."""
    time.sleep(3)
    candidates = []
    seen = set()

    def quet_pdf(drv, depth=0):
        if depth > 8:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a"):
                href = a.get_attribute("href") or ""
                txt = chuan_hoa(a.text)
                decoded_href = unquote(href)
                fname_from_href = decoded_href.split("?")[0].rsplit("/", 1)[-1]
                candidate_name = fname_from_href if ".pdf" in fname_from_href.casefold() else txt

                if ".pdf" not in candidate_name.casefold() and ".pdf" not in decoded_href.casefold():
                    continue
                if la_tai_lieu_khong_phai_van_ban(candidate_name) or la_tai_lieu_khong_phai_van_ban(decoded_href):
                    continue

                full_u = urljoin(drv.current_url, href) if href and "javascript:" not in href.casefold() else ""
                key = f"{full_u}|{candidate_name}"
                if key not in seen:
                    seen.add(key)
                    candidates.append((full_u, candidate_name, a))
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

    if not candidates:
        print("  [WARN] Không tìm thấy file PDF văn bản hợp lệ trên trang hiện tại.")
        return "", ""

    candidates.sort(
        key=lambda x: (
            lay_moc_thoi_gian_tu_ten_file(x[1]) != datetime.min,
            lay_moc_thoi_gian_tu_ten_file(x[1]),
            "_signed" in x[1].casefold() or "dongdau" in x[1].casefold(),
        ),
        reverse=True,
    )

    print(f"  -> Tìm thấy {len(candidates)} file PDF văn bản:")
    for i, (_, fn, _) in enumerate(candidates, start=1):
        print(f"     {i}. {fn} | Mốc thời gian: {lay_moc_thoi_gian_tu_ten_file(fn)}")

    pdf_url, chosen_name, elem = candidates[0]
    print(f"  -> Chọn file PDF sau cùng: {chosen_name}")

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
        return chosen_name, "\n".join(all_pages_text)


def tong_hop_dong_thongke_kpi(ma_dt, so_vb_den, ten_file_pdf, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ hồ sơ dự thảo {ma_dt}, văn bản đến liên kết {so_vb_den or "(nếu có)"} và nội dung tệp PDF ký số mới nhất {ten_file_pdf}:
Hãy tổng hợp theo đúng cấu trúc cột của bảng ThongKe_KPI:
- STT: "1"
- so_hieu_van_ban_den: số hiệu văn bản đến
- ngay_nhan_viec: ngày đến / ngày nhận việc (dd/mm/yyyy)
- trich_yeu_van_ban_den: trích yếu văn bản đến
- han_xu_ly: mốc hạn xử lý quét được trong file (dd/mm/yyyy hoặc nêu rõ hạn; nếu không có hạn ghi "Không có hạn")
- hinh_thuc_hoan_thanh: "Ban hành VB đi"
- so_hieu_vb_di_tra_loi: số hiệu văn bản đi tương ứng nếu có hoặc để trống nếu chưa rõ
- ngay_hoan_thanh: ngày ký số / hoàn thành (dd/mm/yyyy)
- chenh_lech_ngay: số ngày chênh lệch so với hạn xử lý (số nguyên hoặc "")
- danh_gia_kpi: "Đúng hạn" / "Sớm hạn" / "Quá hạn" / "Đang xử lý" / "Không có hạn"
- ghi_chu_link_tep: ghi rõ căn cứ từ {ma_dt} và tên tệp {ten_file_pdf}

NỘI DUNG TỆP PDF:
{pdf_text[:8000]}

Trả về duy nhất JSON Object (không giải thích thêm):
{{
  "STT": "1",
  "so_hieu_van_ban_den": "",
  "ngay_nhan_viec": "",
  "trich_yeu_van_ban_den": "",
  "han_xu_ly": "",
  "hinh_thuc_hoan_thanh": "Ban hành VB đi",
  "so_hieu_vb_di_tra_loi": "",
  "ngay_hoan_thanh": "",
  "chenh_lech_ngay": "",
  "danh_gia_kpi": "",
  "ghi_chu_link_tep": ""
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

        print(f"\n=== BƯỚC 1: MỞ HỒ SƠ CÔNG VIỆC & BẤM VÀO MÃ DỰ THẢO {TARGET_DT} ===")
        driver.get(URL_HOSOCV)
        time.sleep(6)
        mo_phan_tu_theo_text(driver, TARGET_DT, timeout_sleep=5)

        print(f"\n=== BƯỚC 2: TÌM & MỞ VĂN BẢN ĐẾN LIÊN KẾT CỦA {TARGET_DT} ===")
        so_vb_den, vb_den_url = tim_va_mo_vb_den_lien_ket(driver)
        if not so_vb_den and not vb_den_url:
            print("  [WARN] Không tìm thấy văn bản đến liên kết của dự thảo; dừng để tránh bắt nhầm tài liệu.")
            return 0

        print("\n=== BƯỚC 3: LẤY TỆP PDF CÓ THỜI GIAN KÝ SỐ SAU CÙNG & ĐỌC HẠN XỬ LÝ ===")
        fname_pdf, pdf_text = tim_va_doc_pdf_ky_so_moi_nhat(driver, vb_den_url)

        if not pdf_text.strip():
            print("[WARN] Không trích xuất được nội dung chữ từ tệp PDF.")
            return 0

        ket_qua = tong_hop_dong_thongke_kpi(TARGET_DT, so_vb_den, fname_pdf, pdf_text)
        print("\n=== KẾT QUẢ THEO FORM THONGKE_KPI (DỰ THẢO DT12177) ===")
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
            print(f"\n[INFO] Đang giữ ALLOW_WRITE_SHEET={ALLOW_WRITE_SHEET} (không tự động ghi/xóa sheet).")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
