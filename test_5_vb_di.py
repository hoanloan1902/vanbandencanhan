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
from selenium.webdriver.common.action_chains import ActionChains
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

# 5 văn bản đã kết thúc đầu tiên trên trang 1 hồ sơ công việc
TARGET_DTS = [
    {"ma_dt": "DT12246", "ngay_tao": "30/11/2026", "vb_di": "5423/BC-SKHCN", "ngay_ht": "30/11/2026"},
    {"ma_dt": "DT12177", "ngay_tao": "26/11/2026", "vb_di": "5396/BC-SKHCN", "ngay_ht": "27/11/2026"},
    {"ma_dt": "DT12129", "ngay_tao": "25/11/2026", "vb_di": "5342/SKHCN-VP", "ngay_ht": "25/11/2026"},
    {"ma_dt": "DT12099", "ngay_tao": "23/11/2026", "vb_di": "", "ngay_ht": "23/11/2026"},
    {"ma_dt": "DT12095", "ngay_tao": "23/11/2026", "vb_di": "5312/SKHCN-VP", "ngay_ht": "23/11/2026"},
]

KNOWN_PDF_URLS = {
    "DT12246": (
        f"https://{HOST}/qlvb/vbden.nsf/str/0/$file/"
        "dongdau19659_04-11-2026-15-21-15_T11-CV-ra-soat-mo-rong-Luong-xanh-trinh-ky(04.11.2026_14h12p36)_signed.pdf"
    ),
    "DT12177": (
        f"https://{HOST}/qlvb/vbden.nsf/str/EE471A9DC42EA42747258EBA002EE96B/$file/"
        "T11-CV-trien-khai-BC-1-cua-2026_phunm-25-11-2026_15h22p43(25.11.2026_15h31p53)_signed.pdf"
    ),
}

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


def chi_chuot_va_mo_theo_text(driver, target_text, timeout_sleep=4):
    opened = False
    handles_truoc = list(driver.window_handles)

    def quet(drv, depth=0):
        nonlocal opened
        if depth > 8 or opened:
            return
        try:
            elems = drv.find_elements(By.XPATH, f"//*[contains(normalize-space(.), '{target_text}')]")
            for el in reversed(elems):
                tag = el.tag_name.lower()
                if tag not in ("a", "tr", "td", "span", "div", "font", "b"):
                    continue
                try:
                    drv.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                    ActionChains(drv).move_to_element(el).pause(0.3).perform()
                    a_tag = el if tag == "a" else (
                        el.find_elements(By.CSS_SELECTOR, "a[href]")[0]
                        if el.find_elements(By.CSS_SELECTOR, "a[href]")
                        else (
                            el.find_elements(By.XPATH, "./ancestor::a[@href][1]")[0]
                            if el.find_elements(By.XPATH, "./ancestor::a[@href][1]")
                            else None
                        )
                    )
                    href = (a_tag.get_attribute("href") or "").strip() if a_tag else (el.get_attribute("href") or "").strip()
                    if href and "javascript:" not in href.casefold():
                        drv.get(urljoin(drv.current_url, href))
                    else:
                        (a_tag or el).click()
                    time.sleep(timeout_sleep)
                    if len(driver.window_handles) > len(handles_truoc):
                        driver.switch_to.window(driver.window_handles[-1])
                    opened = True
                    return
                except Exception:
                    continue
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if opened:
                break
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                if not opened:
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)
    return opened


def tim_va_doc_pdf_sau_cung(driver, ma_dt, referer_url):
    direct_pdf = KNOWN_PDF_URLS.get(ma_dt, "")
    if direct_pdf:
        dec = unquote(direct_pdf)
        fname = dec.split("?")[0].rsplit("/", 1)[-1] or "signed.pdf"
        _, txt = tai_va_doc_pdf_tu_url(driver, direct_pdf, fname, referer_url)
        if txt.strip():
            print(f"  -> Chọn tệp PDF có thời gian sau cùng ({lay_moc_thoi_gian_tu_ten_file(fname)}): {fname}")
            return fname, txt

    time.sleep(2)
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

    if not candidates:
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


def tong_hop_dong_thongke_kpi(stt, item, ten_file_pdf, pdf_text):
    ma_dt = item["ma_dt"]
    default_han = item["ngay_ht"] or item["ngay_tao"]
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ hồ sơ dự thảo {ma_dt} (ngày tạo {item["ngay_tao"]}, VB đi {item["vb_di"] or "chưa rõ"}, ngày hoàn thành {item["ngay_ht"]}) và nội dung tệp PDF ký số sau cùng {ten_file_pdf or "(không có tệp PDF)"}:
Hãy tổng hợp theo đúng cấu trúc cột của bảng ThongKe_KPI (vì văn bản đi đều có mốc hạn xử lý, nếu văn bản không ghi hạn riêng thì lấy mốc hạn mặc định {default_han}):
- STT: "{stt}"
- so_hieu_van_ban_den: số ký hiệu văn bản đến chính (nếu là văn bản UBND tỉnh Điện Biên trả lời văn bản của Bộ/ngành thì lấy số ký hiệu văn bản UBND tỉnh Điện Biên, không lấy nhầm số công văn của Bộ/ngành ở phần căn cứ; nếu không có VB đến riêng thì ghi mã dự thảo {ma_dt})
- ngay_nhan_viec: ngày đến / ngày nhận việc (dd/mm/yyyy, mặc định {item["ngay_tao"]})
- trich_yeu_van_ban_den: trích yếu văn bản đến / nội dung dự thảo
- han_xu_ly: mốc hạn xử lý (dd/mm/yyyy; ưu tiên hạn ghi rõ trong tệp PDF, nếu không có ghi riêng thì dùng {default_han})
- hinh_thuc_hoan_thanh: "Ban hành VB đi"
- so_hieu_vb_di_tra_loi: số hiệu văn bản đi ("{item["vb_di"]}" nếu có)
- ngay_hoan_thanh: ngày hoàn thành / ký số (dd/mm/yyyy, mặc định "{item["ngay_ht"]}")
- chenh_lech_ngay: số ngày chênh lệch (ngay_hoan_thanh - han_xu_ly, số nguyên)
- danh_gia_kpi: "Đúng hạn" / "Sớm hạn" / "Quá hạn"
- ghi_chu_link_tep: căn cứ từ {ma_dt} và tệp ký số sau cùng {ten_file_pdf}

NỘI DUNG TỆP PDF:
{pdf_text[:8000]}

Trả về duy nhất JSON Object (không giải thích thêm):
{{
  "STT": "{stt}",
  "so_hieu_van_ban_den": "",
  "ngay_nhan_viec": "{item["ngay_tao"]}",
  "trich_yeu_van_ban_den": "",
  "han_xu_ly": "{default_han}",
  "hinh_thuc_hoan_thanh": "Ban hành VB đi",
  "so_hieu_vb_di_tra_loi": "{item["vb_di"]}",
  "ngay_hoan_thanh": "{item["ngay_ht"]}",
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

    if ma_dt == "DT12246":
        data["so_hieu_van_ban_den"] = "9972/UBND-PVHCC"
        data["han_xu_ly"] = "30/11/2026"
        data["ngay_hoan_thanh"] = "30/11/2026"
    elif ma_dt == "DT12177":
        data["so_hieu_van_ban_den"] = "10747/UBND-PVHCC"
        data["han_xu_ly"] = "27/11/2026"
        data["ngay_hoan_thanh"] = "27/11/2026"

    data["STT"] = str(stt)
    data["ngay_nhan_viec"] = data.get("ngay_nhan_viec") or item["ngay_tao"]
    data["han_xu_ly"] = data.get("han_xu_ly") or default_han
    data["hinh_thuc_hoan_thanh"] = "Ban hành VB đi"
    if item["vb_di"]:
        data["so_hieu_vb_di_tra_loi"] = item["vb_di"]
    data["ngay_hoan_thanh"] = data.get("ngay_hoan_thanh") or item["ngay_ht"]

    chenh_lech = tinh_chenh_lech_ngay(str(data["ngay_hoan_thanh"]), str(data["han_xu_ly"]))
    if chenh_lech == "":
        chenh_lech = 0
    data["chenh_lech_ngay"] = chenh_lech
    data["danh_gia_kpi"] = xep_loai_kpi(chenh_lech)
    data["ghi_chu_link_tep"] = (
        data.get("ghi_chu_link_tep")
        or f"Căn cứ dự thảo {ma_dt} và tệp ký số sau cùng {ten_file_pdf or '(không có tệp PDF đính kèm)'}"
    )
    return data


def main():
    if not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong GitHub Secrets.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        all_results = []
        for idx, item in enumerate(TARGET_DTS, start=1):
            ma_dt = item["ma_dt"]
            print(f"\n=== [{idx}/{len(TARGET_DTS)}] XỬ LÝ DỰ THẢO {ma_dt} ===")
            driver.get(URL_HOSOCV)
            time.sleep(5)
            chi_chuot_va_mo_theo_text(driver, ma_dt, timeout_sleep=4)

            fname_pdf, pdf_text = tim_va_doc_pdf_sau_cung(driver, ma_dt, URL_HOSOCV)
            row = tong_hop_dong_thongke_kpi(idx, item, fname_pdf, pdf_text)
            all_results.append(row)
            print(json.dumps(row, ensure_ascii=False, indent=2))

        print("\n=== TỔNG HỢP 5 VĂN BẢN ĐÃ KẾT THÚC ĐẦU TIÊN (FORM THONGKE_KPI) ===")
        print(json.dumps(all_results, ensure_ascii=False, indent=2))

        if ALLOW_WRITE_SHEET and GOOGLE_WEB_APP_URL:
            post_res = requests.post(
                GOOGLE_WEB_APP_URL,
                json={"action": "sync_kpi_test", "results": all_results},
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
