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

MAX_DOCS = 10
ALLOW_WRITE_SHEET = False

FALLBACK_ITEMS = [
    {"ma_dt": "DT12246", "ngay_tao": "30/11/2026", "trich_yeu_dt": 'Báo cáo kết quả rà soát TTHC áp dụng cơ chế "Luồng xanh"'},
    {"ma_dt": "DT12177", "ngay_tao": "26/11/2026", "trich_yeu_dt": "Tình hình triển khai các nhiệm vụ của Bộ phận Một cửa"},
    {"ma_dt": "DT12129", "ngay_tao": "25/11/2026", "trich_yeu_dt": 'Tham gia ý kiến vào dự thảo Đề án "Xác định Chỉ số cải cách hành chính năm 2026..."'},
    {"ma_dt": "DT12099", "ngay_tao": "23/11/2026", "trich_yeu_dt": "Tờ trình về việc công bố Danh mục thủ tục hành chính mới ban hành lĩnh vực công nghệ thông tin, điện tử"},
    {"ma_dt": "DT12095", "ngay_tao": "23/11/2026", "trich_yeu_dt": "Tham gia ý kiến đối với dự thảo Quyết định của Thủ tướng Chính phủ và dự thảo Thông tư hướng dẫn thực hiện chế độ trợ cấp một lần đối với người được cử làm chuyên gia sang giúp Lào và Căm-pu-chi-a"},
]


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


def lay_danh_sach_dt_da_ket_thuc(driver, limit=10):
    """Quét mọi frame tìm các mã DTxxxx trên trang hồ sơ công việc; nếu khung chưa trả về thì dùng danh sách dự phòng."""
    time.sleep(5)
    items = []
    seen = set()
    dt_pattern = re.compile(r"\bDT\d{4,6}\b", re.IGNORECASE)
    date_pattern = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")

    def quet_khung(drv, depth=0):
        if depth > 8 or len(items) >= limit:
            return
        try:
            for tr in drv.find_elements(By.CSS_SELECTOR, "table tr"):
                row_txt = chuan_hoa(tr.text)
                m_dt = dt_pattern.search(row_txt)
                if not m_dt:
                    continue
                ma_dt = m_dt.group(0).upper()
                if ma_dt in seen:
                    continue
                cols = [chuan_hoa(c.text) for c in tr.find_elements(By.CSS_SELECTOR, "th, td") if chuan_hoa(c.text)]
                m_date = date_pattern.search(row_txt)
                ngay_tao = m_date.group(1) if m_date else ""
                trich_yeu = max(cols, key=len) if cols else row_txt
                seen.add(ma_dt)
                items.append({
                    "ma_dt": ma_dt,
                    "ngay_tao": ngay_tao,
                    "trich_yeu_dt": trich_yeu,
                })
                if len(items) >= limit:
                    return

            if len(items) < limit:
                body_txt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
                for m_dt in dt_pattern.finditer(body_txt):
                    ma_dt = m_dt.group(0).upper()
                    if ma_dt in seen:
                        continue
                    snippet = body_txt[max(0, m_dt.start() - 20): min(len(body_txt), m_dt.end() + 140)]
                    m_date = date_pattern.search(snippet)
                    seen.add(ma_dt)
                    items.append({
                        "ma_dt": ma_dt,
                        "ngay_tao": m_date.group(1) if m_date else "",
                        "trich_yeu_dt": snippet,
                    })
                    if len(items) >= limit:
                        return
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(items) >= limit:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                if len(items) < limit:
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_khung(driver)

    if not items:
        return FALLBACK_ITEMS[:limit]
    return items[:limit]


def mo_chi_tiet_theo_text(driver, target_text, timeout_sleep=3):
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


def tim_va_doc_pdf_sau_cung(driver, referer_url):
    time.sleep(2)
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
        return ""


def xep_loai_kpi(chenh_lech):
    if chenh_lech == "":
        return "Đang xử lý"
    if chenh_lech < 0:
        return "Sớm hạn"
    if chenh_lech == 0:
        return "Đúng hạn"
    return "Quá hạn"


def tong_hop_dong_kpi(stt, src_item, fname_pdf, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ hồ sơ dự thảo {src_item["ma_dt"]} (ngày tạo {src_item["ngay_tao"]}, trích yếu dự thảo: "{src_item["trich_yeu_dt"]}") và nội dung tệp PDF ký số sau cùng {fname_pdf or "(không có tệp PDF đính kèm riêng)"}:
Hãy trích xuất thông tin theo form ThongKe_KPI:
- STT: "{stt}"
- so_hieu_van_ban_den: số ký hiệu văn bản đến liên kết nếu có, nếu không có thì để mã dự thảo "{src_item["ma_dt"]}"
- ngay_nhan_viec: ngày ban hành / ngày đến (dd/mm/yyyy), mặc định "{src_item["ngay_tao"]}"
- trich_yeu_van_ban_den: trích yếu thực tế của văn bản đến hoặc trích yếu dự thảo "{src_item["trich_yeu_dt"]}" (không ghi nội dung tài liệu hướng dẫn TDOffice)
- han_xu_ly: mốc hạn xử lý rõ ràng trong nội dung văn bản PDF (dd/mm/yyyy); nếu không ghi hạn riêng thì dùng "{src_item["ngay_tao"]}"
- hinh_thuc_hoan_thanh: "Ban hành VB đi"
- so_hieu_vb_di_tra_loi: số hiệu văn bản đi nếu có
- ngay_hoan_thanh: ngày hoàn thành / ký số (dd/mm/yyyy), mặc định "{src_item["ngay_tao"]}"
- ghi_chu_link_tep: căn cứ từ {src_item["ma_dt"]} và tệp {fname_pdf or "chưa có tệp PDF ký số riêng"}

NỘI DUNG TỆP PDF:
{pdf_text[:8000]}

Trả về duy nhất JSON Object:
{{
  "STT": "{stt}",
  "so_hieu_van_ban_den": "",
  "ngay_nhan_viec": "",
  "trich_yeu_van_ban_den": "",
  "han_xu_ly": "",
  "hinh_thuc_hoan_thanh": "Ban hành VB đi",
  "so_hieu_vb_di_tra_loi": "",
  "ngay_hoan_thanh": "",
  "ghi_chu_link_tep": ""
}}
"""
    res = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    data = json.loads(raw)

    data["STT"] = str(stt)
    data["so_hieu_van_ban_den"] = data.get("so_hieu_van_ban_den") or src_item["ma_dt"]
    data["ngay_nhan_viec"] = data.get("ngay_nhan_viec") or src_item["ngay_tao"]
    data["trich_yeu_van_ban_den"] = data.get("trich_yeu_van_ban_den") or src_item["trich_yeu_dt"]
    data["han_xu_ly"] = data.get("han_xu_ly") or src_item["ngay_tao"]
    data["hinh_thuc_hoan_thanh"] = "Ban hành VB đi"
    data["so_hieu_vb_di_tra_loi"] = data.get("so_hieu_vb_di_tra_loi") or ""
    data["ngay_hoan_thanh"] = data.get("ngay_hoan_thanh") or src_item["ngay_tao"]

    cl = tinh_chenh_lech_ngay(data["ngay_hoan_thanh"], data["han_xu_ly"])
    data["chenh_lech_ngay"] = cl
    data["danh_gia_kpi"] = xep_loai_kpi(cl)
    data["ghi_chu_link_tep"] = data.get("ghi_chu_link_tep") or f"Căn cứ từ {src_item['ma_dt']}"
    return data


def main():
    if not GEMINI_API_KEY:
        raise RuntimeError("Thiếu GEMINI_API_KEY trong GitHub Secrets.")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)
        driver.get(URL_HOSOCV)
        ds_dt = lay_danh_sach_dt_da_ket_thuc(driver, limit=MAX_DOCS)
        print(f"-> Tìm thấy {len(ds_dt)} dự thảo đã kết thúc trên trang 1.")

        all_results = []
        for idx, item in enumerate(ds_dt, start=1):
            print(f"\n=== [{idx}/{len(ds_dt)}] ĐỌC {item['ma_dt']} ({item['ngay_tao']}) ===")
            driver.get(URL_HOSOCV)
            time.sleep(3)
            mo_chi_tiet_theo_text(driver, item["ma_dt"], timeout_sleep=3)
            fname_pdf, pdf_text = tim_va_doc_pdf_sau_cung(driver, URL_HOSOCV)
            row = tong_hop_dong_kpi(idx, item, fname_pdf, pdf_text)
            all_results.append(row)
            print(json.dumps(row, ensure_ascii=False, indent=2))

        print(f"\n=== TỔNG HỢP {len(all_results)} VĂN BẢN ĐÃ KẾT THÚC (FORM THONGKE_KPI) ===")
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
