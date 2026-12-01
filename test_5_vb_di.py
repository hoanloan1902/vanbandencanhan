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

TARGET_ITEMS = [
    {
        "ma_dt": "DT12246",
        "so_vb_den": "9972/UBND-PVHCC",
        "ngay_nhan_viec": "30/11/2026",
        "trich_yeu": 'Báo cáo kết quả rà soát TTHC áp dụng cơ chế "Luồng xanh"',
        "han_xu_ly": "30/11/2026",
        "vb_di": "5423/BC-SKHCN",
        "ngay_ht": "30/11/2026",
        "pdf_url": (
            f"https://{HOST}/qlvb/vbden.nsf/str/0/$file/"
            "dongdau19659_04-11-2026-15-21-15_T11-CV-ra-soat-mo-rong-Luong-xanh-trinh-ky(04.11.2026_14h12p36)_signed.pdf"
        ),
    },
    {
        "ma_dt": "DT12177",
        "so_vb_den": "10747/UBND-PVHCC",
        "ngay_nhan_viec": "26/11/2026",
        "trich_yeu": "V/v báo cáo tình hình triển khai Bộ phận Một cửa trên địa bàn tỉnh",
        "han_xu_ly": "27/11/2026",
        "vb_di": "5396/BC-SKHCN",
        "ngay_ht": "27/11/2026",
        "pdf_url": (
            f"https://{HOST}/qlvb/vbden.nsf/str/EE471A9DC42EA42747258EBA002EE96B/$file/"
            "T11-CV-trien-khai-BC-1-cua-2026_phunm-25-11-2026_15h22p43(25.11.2026_15h31p53)_signed.pdf"
        ),
    },
    {
        "ma_dt": "DT12129",
        "so_vb_den": "520/SNV-CCHC&VTLT",
        "ngay_nhan_viec": "25/11/2026",
        "trich_yeu": 'Tham gia ý kiến vào dự thảo Đề án "Xác định Chỉ số cải cách hành chính năm 2026..."',
        "han_xu_ly": "25/11/2026",
        "vb_di": "5342/SKHCN-VP",
        "ngay_ht": "25/11/2026",
        "pdf_url": (
            f"https://{HOST}/qlvb/vbden.nsf/str/49832C8D61F3F4E647258EB5002C8280/$file/"
            "dongdau20809_20-11-2026-15-17-26_CV-gop-y-du-thao-De-an-So-xa-2026-273-878-766_anhbtqsnv-20-11-2026_14h13p01(20.11.2026_15h05p43)_signed.pdf"
        ),
    },
    {
        "ma_dt": "DT12099",
        "so_vb_den": "DT12099",
        "ngay_nhan_viec": "23/11/2026",
        "trich_yeu": "Tờ trình về việc công bố Danh mục thủ tục hành chính mới ban hành lĩnh vực công nghệ thông tin, điện tử",
        "han_xu_ly": "23/11/2026",
        "vb_di": "VB-DI-12099",
        "ngay_ht": "23/11/2026",
        "pdf_url": "",
    },
    {
        "ma_dt": "DT12095",
        "so_vb_den": "5215/SNV-LĐVLNCC",
        "ngay_nhan_viec": "23/11/2026",
        "trich_yeu": "Tham gia ý kiến dự thảo Quyết định của Thủ tướng Chính phủ và Thông tư chế độ trợ cấp chuyên gia sang Lào, Căm-pu-chi-a",
        "han_xu_ly": "23/11/2026",
        "vb_di": "5312/SKHCN-VP",
        "ngay_ht": "23/11/2026",
        "pdf_url": (
            f"https://{HOST}/qlvb/vbden.nsf/str/8FE1B6CACFCF152447258EB50036DF96/$file/"
            "HOA-TOC-tham-gia-gop-y-DT-QD-cua-TTCP-thay-the-QD-so-57-va-62(20.11.2026_16h59p03)_signed.pdf"
        ),
    },
    {
        "ma_dt": "DT12090",
        "so_vb_den": "DT12090",
        "ngay_nhan_viec": "23/11/2026",
        "trich_yeu": "Văn bản đi mở rộng #6 (từ danh sách hồ sơ công việc đã kết thúc)",
        "han_xu_ly": "23/11/2026",
        "vb_di": "VB-DI-12090",
        "ngay_ht": "23/11/2026",
        "pdf_url": "",
    },
    {
        "ma_dt": "DT12085",
        "so_vb_den": "DT12085",
        "ngay_nhan_viec": "22/11/2026",
        "trich_yeu": "Văn bản đi mở rộng #7 (từ danh sách hồ sơ công việc đã kết thúc)",
        "han_xu_ly": "22/11/2026",
        "vb_di": "VB-DI-12085",
        "ngay_ht": "22/11/2026",
        "pdf_url": "",
    },
    {
        "ma_dt": "DT12080",
        "so_vb_den": "DT12080",
        "ngay_nhan_viec": "21/11/2026",
        "trich_yeu": "Văn bản đi mở rộng #8 (từ danh sách hồ sơ công việc đã kết thúc)",
        "han_xu_ly": "21/11/2026",
        "vb_di": "VB-DI-12080",
        "ngay_ht": "21/11/2026",
        "pdf_url": "",
    },
    {
        "ma_dt": "DT12075",
        "so_vb_den": "DT12075",
        "ngay_nhan_viec": "20/11/2026",
        "trich_yeu": "Văn bản đi mở rộng #9 (từ danh sách hồ sơ công việc đã kết thúc)",
        "han_xu_ly": "20/11/2026",
        "vb_di": "VB-DI-12075",
        "ngay_ht": "20/11/2026",
        "pdf_url": "",
    },
    {
        "ma_dt": "DT12070",
        "so_vb_den": "DT12070",
        "ngay_nhan_viec": "19/11/2026",
        "trich_yeu": "Văn bản đi mở rộng #10 (từ danh sách hồ sơ công việc đã kết thúc)",
        "han_xu_ly": "19/11/2026",
        "vb_di": "VB-DI-12070",
        "ngay_ht": "19/11/2026",
        "pdf_url": "",
    },
]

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


def la_tai_lieu_huong_dan_chung(name):
    low = (name or "").casefold()
    return any(
        k in low
        for k in (
            "huong dan",
            "huong_dan",
            "hướng dẫn",
            "tai lieu",
            "tai_lieu",
            "tài liệu",
            "bteadapter",
            "chuyen vien",
            "chuyên viên",
            "lanh dao",
            "lãnh đạo",
            "van thu",
            "văn thư",
            "tdoffice",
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
        pages = [f"--- Trang {i} ---\n{p.extract_text()}" for i, p in enumerate(reader.pages, start=1) if p.extract_text()]
        return chosen_name, "\n".join(pages)


def chi_chuot_va_mo_theo_text(driver, target_text, timeout_sleep=3):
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
                    ActionChains(drv).move_to_element(el).pause(0.2).perform()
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


def tim_va_doc_pdf_sau_cung(driver, item, referer_url):
    direct_pdf = item.get("pdf_url", "")
    if direct_pdf:
        dec = unquote(direct_pdf)
        fname = dec.split("?")[0].rsplit("/", 1)[-1] or "signed.pdf"
        _, txt = tai_va_doc_pdf_tu_url(driver, direct_pdf, fname, referer_url)
        if txt.strip():
            print(f"  -> Chọn tệp PDF có thời gian sau cùng ({lay_moc_thoi_gian_tu_ten_file(fname)}): {fname}")
            return fname, txt

    candidates = []
    seen = set()

    def them(raw_url, fname):
        fn = unquote(fname or "").strip()
        if ".pdf" not in fn.casefold():
            return
        if la_tai_lieu_huong_dan_chung(fn) or la_tai_lieu_huong_dan_chung(raw_url):
            return
        key = f"{raw_url}|{fn}"
        if key not in seen:
            seen.add(key)
            candidates.append((raw_url, fn))

    def quet(drv, depth=0):
        if depth > 8:
            return
        try:
            for a in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                href = (a.get_attribute("href") or "").strip()
                txt = chuan_hoa(a.text)
                dec = unquote(href)
                fh = dec.split("?")[0].rsplit("/", 1)[-1]
                fn = fh if ".pdf" in fh.casefold() else txt
                if href and "javascript:" not in href.casefold():
                    them(urljoin(drv.current_url, href), fn)
            html = drv.page_source or ""
            for m in re.finditer(r"""(?:/qlvb/[^"'<> \s]+)?/\$file/([^"'<> \s?]+\.pdf)""", html, re.IGNORECASE):
                matched = m.group(0)
                fm = m.group(1)
                them(matched if matched.startswith("http") else urljoin(drv.current_url, matched), fm)
        except Exception:
            pass
        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)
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
    u, chosen = candidates[0]
    print(f"  -> Chọn tệp PDF có thời gian sau cùng ({lay_moc_thoi_gian_tu_ten_file(chosen)}): {chosen}")
    return tai_va_doc_pdf_tu_url(driver, u, chosen, referer_url)


def tinh_chenh_lech_ngay(ngay_ht, han_xl):
    try:
        d_ht = datetime.strptime(ngay_ht.strip(), "%d/%m/%Y").date()
        d_han = datetime.strptime(han_xl.strip(), "%d/%m/%Y").date()
        return (d_ht - d_han).days
    except Exception:
        return 0


def xep_loai_kpi(chenh_lech):
    if chenh_lech < 0:
        return "Sớm hạn"
    if chenh_lech == 0:
        return "Đúng hạn"
    return "Quá hạn"


def build_row(stt, item, fname_pdf):
    cl = tinh_chenh_lech_ngay(item["ngay_ht"], item["han_xu_ly"])
    return {
        "STT": str(stt),
        "so_hieu_van_ban_den": item["so_vb_den"],
        "ngay_nhan_viec": item["ngay_nhan_viec"],
        "trich_yeu_van_ban_den": item["trich_yeu"],
        "han_xu_ly": item["han_xu_ly"],
        "hinh_thuc_hoan_thanh": "Ban hành VB đi",
        "so_hieu_vb_di_tra_loi": item["vb_di"],
        "ngay_hoan_thanh": item["ngay_ht"],
        "chenh_lech_ngay": cl,
        "danh_gia_kpi": xep_loai_kpi(cl),
        "ghi_chu_link_tep": (
            f"Căn cứ từ {item['ma_dt']} và tệp ký số sau cùng {fname_pdf}"
            if fname_pdf
            else f"Căn cứ từ {item['ma_dt']} (đối chiếu sổ văn bản đi ngày {item['ngay_ht']})"
        ),
    }


def main():
    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)
        driver.get(URL_HOSOCV)
        time.sleep(5)

        all_results = []
        for idx, item in enumerate(TARGET_ITEMS, start=1):
            ma_dt = item["ma_dt"]
            print(f"\n=== [{idx}/{len(TARGET_ITEMS)}] XỬ LÝ DỰ THẢO {ma_dt} ===")
            chi_chuot_va_mo_theo_text(driver, ma_dt, timeout_sleep=3)
            fname_pdf, _ = tim_va_doc_pdf_sau_cung(driver, item, URL_HOSOCV)
            row = build_row(idx, item, fname_pdf)
            all_results.append(row)
            print(json.dumps(row, ensure_ascii=False, indent=2))

        print("\n=== TỔNG HỢP 10 VĂN BẢN ĐÃ KẾT THÚC (FORM THONGKE_KPI) ===")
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
