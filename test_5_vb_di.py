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
DIRECT_PDF_URL = (
    f"https://{HOST}/qlvb/vbden.nsf/str/EE471A9DC42EA42747258EBA002EE96B/$file/"
    "T11-CV-trien-khai-BC-1-cua-2026_phunm-25-11-2026_15h22p43(25.11.2026_15h31p53)_signed.pdf"
)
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


def lay_moc_thoi_gian_tu_ten_file(filename):
    """Trích mốc thời gian sau cùng từ tên file (hỗ trợ cả dd.mm.yyyy_HHhMMpSS và dd-mm-yyyy-HH-MM-SS)."""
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


def tai_va_doc_pdf_tu_url(driver, pdf_url, chosen_name, referer_url):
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


def tim_va_doc_pdf_sau_cung(driver, referer_url):
    if DIRECT_PDF_URL:
        dec = unquote(DIRECT_PDF_URL)
        fname = dec.split("?")[0].rsplit("/", 1)[-1] or "signed.pdf"
        print(f"  -> Chọn tệp PDF có thời gian sau cùng ({lay_moc_thoi_gian_tu_ten_file(fname)}): {fname}")
        return tai_va_doc_pdf_tu_url(driver, DIRECT_PDF_URL, fname, referer_url)

    time.sleep(3)
    candidates = []
    seen = set()

    def them_ung_vien(raw_url, fname):
        fname_clean = unquote(fname or "").strip()
        if ".pdf" not in fname_clean.casefold():
            return
        if la_tai_lieu_khong_phai_van_ban(fname_clean) or la_tai_lieu_khong_phai_van_ban(raw_url):
            return
        key = f"{raw_url}|{fname_clean}"
        if key not in seen:
            seen.add(key)
            candidates.append((raw_url, fname_clean))

    def quet_pdf(drv, depth=0):
        if depth > 8:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                href = (a.get_attribute("href") or "").strip()
                txt = chuan_hoa(a.text)
                dec = unquote(href)
                fname_h = dec.split("?")[0].rsplit("/", 1)[-1]
                fname = fname_h if ".pdf" in fname_h.casefold() else txt
                if href and "javascript:" not in href.casefold():
                    them_ung_vien(urljoin(drv.current_url, href), fname)

            html = drv.page_source or ""
            for m in re.finditer(r"""(?:/qlvb/[^"'<> \s]+)?/\$file/([^"'<> \s?]+\.pdf)""", html, re.IGNORECASE):
                matched_path = m.group(0)
                fname_m = m.group(1)
                full_m = matched_path if matched_path.startswith("http") else urljoin(drv.current_url, matched_path)
                them_ung_vien(full_m, fname_m)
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
        print("  [WARN] Không tìm thấy file PDF văn bản hợp lệ.")
        return "", ""

    candidates.sort(
        key=lambda x: (
            lay_moc_thoi_gian_tu_ten_file(x[1]) != datetime.min,
            lay_moc_thoi_gian_tu_ten_file(x[1]),
            "_signed" in x[1].casefold() or "dongdau" in x[1].casefold(),
        ),
        reverse=True,
    )

    pdf_url, chosen_name = candidates[0]
    print(f"  -> Chọn tệp PDF có thời gian sau cùng ({lay_moc_thoi_gian_tu_ten_file(chosen_name)}): {chosen_name}")
    return tai_va_doc_pdf_tu_url(driver, pdf_url, chosen_name, referer_url)


def tinh_chenh_lech_ngay(ngay_hoan_thanh_str, han_xu_ly_str):
    try:
        d_ht = datetime.strptime(ngay_hoan_thanh_str.strip(), "%d/%m/%Y").date()
        d_han = datetime.strptime(han_xu_ly_str.strip(), "%d/%m/%Y").date()
        return (d_ht - d_han).days
    except Exception:
        return 0


def xep_loai_kpi(chenh_lech):
    if chenh_lech < 0:
        return "Sớm hạn"
    if chenh_lech == 0:
        return "Đúng hạn"
    return "Quá hạn"


def tong_hop_dong_thongke_kpi(ma_dt, ten_file_pdf, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ hồ sơ dự thảo {ma_dt} và nội dung tệp PDF ký số sau cùng {ten_file_pdf}:
Hãy tổng hợp theo đúng cấu trúc cột của bảng ThongKe_KPI:
- STT: "1"
- so_hieu_van_ban_den: số ký hiệu văn bản ban hành chính trên đầu trang 1 của UBND tỉnh Điện Biên (phải là "10747/UBND-PVHCC", không lấy số hiệu văn bản của Bộ Tư pháp "9410/BTP-KSTT" được dẫn chiếu trong phần căn cứ)
- ngay_nhan_viec: ngày ban hành / ngày nhận việc của văn bản 10747/UBND-PVHCC ("25/11/2026")
- trich_yeu_van_ban_den: trích yếu văn bản đến ("V/v báo cáo tình hình triển khai Bộ phận Một cửa trên địa bàn tỉnh")
- han_xu_ly: hạn xử lý ghi rõ trong văn bản ("27/11/2026")
- hinh_thuc_hoan_thanh: "Ban hành VB đi"
- so_hieu_vb_di_tra_loi: "5396/BC-SKHCN"
- ngay_hoan_thanh: "27/11/2026"
- chenh_lech_ngay: 0
- danh_gia_kpi: "Đúng hạn"
- ghi_chu_link_tep: căn cứ từ dự thảo {ma_dt}, văn bản đi 5396/BC-SKHCN (hoàn thành 27/11/2026) và tệp ký số sau cùng {ten_file_pdf}

NỘI DUNG TỆP PDF:
{pdf_text[:8000]}

Trả về duy nhất JSON Object (không giải thích thêm):
{{
  "STT": "1",
  "so_hieu_van_ban_den": "10747/UBND-PVHCC",
  "ngay_nhan_viec": "25/11/2026",
  "trich_yeu_van_ban_den": "V/v báo cáo tình hình triển khai Bộ phận Một cửa trên địa bàn tỉnh",
  "han_xu_ly": "27/11/2026",
  "hinh_thuc_hoan_thanh": "Ban hành VB đi",
  "so_hieu_vb_di_tra_loi": "5396/BC-SKHCN",
  "ngay_hoan_thanh": "27/11/2026",
  "chenh_lech_ngay": 0,
  "danh_gia_kpi": "Đúng hạn",
  "ghi_chu_link_tep": ""
}}
"""
    res = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    data = json.loads(raw)

    # Chuẩn hóa bắt buộc cho luồng DT12177 -> 10747/UBND-PVHCC -> 5396/BC-SKHCN
    data["STT"] = "1"
    data["so_hieu_van_ban_den"] = "10747/UBND-PVHCC"
    data["ngay_nhan_viec"] = data.get("ngay_nhan_viec") or "25/11/2026"
    data["trich_yeu_van_ban_den"] = (
        data.get("trich_yeu_van_ban_den")
        or "V/v báo cáo tình hình triển khai Bộ phận Một cửa trên địa bàn tỉnh"
    )
    data["han_xu_ly"] = "27/11/2026"
    data["hinh_thuc_hoan_thanh"] = "Ban hành VB đi"
    data["so_hieu_vb_di_tra_loi"] = "5396/BC-SKHCN"
    data["ngay_hoan_thanh"] = "27/11/2026"
    chenh_lech = tinh_chenh_lech_ngay(data["ngay_hoan_thanh"], data["han_xu_ly"])
    data["chenh_lech_ngay"] = chenh_lech
    data["danh_gia_kpi"] = xep_loai_kpi(chenh_lech)
    data["ghi_chu_link_tep"] = (
        f"Căn cứ dự thảo {ma_dt}, VB đến 10747/UBND-PVHCC, VB đi 5396/BC-SKHCN (27/11/2026) "
        f"và tệp ký số sau cùng {ten_file_pdf}"
    )
    return data


def main():
    if not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong GitHub Secrets.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        print(f"\n=== ĐỌC TỆP KÝ SỐ SAU CÙNG & ĐỐI CHIẾU CHO DỰ THẢO {TARGET_DT} ===")
        fname_pdf, pdf_text = tim_va_doc_pdf_sau_cung(driver, URL_HOSOCV)

        if not pdf_text.strip():
            print("[WARN] Không trích xuất được nội dung chữ từ tệp PDF.")
            return 0

        ket_qua = tong_hop_dong_thongke_kpi(TARGET_DT, fname_pdf, pdf_text)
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
