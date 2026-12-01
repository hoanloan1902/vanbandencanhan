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

TARGET_DT = "DT12177"
# Nếu đã biết rõ link trang chi tiết VB đến hoặc link file PDF sau cùng, có thể điền trực tiếp để chạy thẳng không cần dò
DIRECT_VBDEN_URL = ""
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


def chuyen_sang_cua_so_moi_neu_co(driver, handles_truoc):
    handles_sau = driver.window_handles
    if len(handles_sau) > len(handles_truoc):
        driver.switch_to.window(handles_sau[-1])
        print(f"  -> Đã chuyển sang cửa sổ/tab mới: {driver.current_url}")


def chi_chuot_va_mo_theo_text(driver, target_text, timeout_sleep=5):
    ket_qua = {"opened": False, "url": "", "link_found": ""}
    handles_truoc = list(driver.window_handles)

    def quet(drv, depth=0):
        if depth > 8 or ket_qua["opened"]:
            return
        try:
            elems = drv.find_elements(By.XPATH, f"//*[contains(normalize-space(.), '{target_text}')]")
            for el in reversed(elems):
                tag = el.tag_name.lower()
                if tag not in ("a", "tr", "td", "span", "div", "font", "b", "input", "button"):
                    continue
                try:
                    drv.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                    ActionChains(drv).move_to_element(el).pause(0.4).perform()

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
                    onclick = (a_tag.get_attribute("onclick") or "").strip() if a_tag else (el.get_attribute("onclick") or "").strip()
                    print(f"  -> Chỉ chuột <{tag}> ('{target_text}') depth={depth} | href='{href}' | onclick='{onclick}'")

                    if href and "javascript:" not in href.casefold():
                        full_u = urljoin(drv.current_url, href)
                        ket_qua["link_found"] = full_u
                        drv.get(full_u)
                    else:
                        (a_tag or el).click()

                    time.sleep(timeout_sleep)
                    chuyen_sang_cua_so_moi_neu_co(drv, handles_truoc)
                    ket_qua["opened"] = True
                    ket_qua["url"] = drv.current_url
                    return
                except Exception:
                    continue
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if ket_qua["opened"]:
                break
            try:
                drv.switch_to.frame(f)
                quet(drv, depth + 1)
                if not ket_qua["opened"]:
                    drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet(driver)
    return ket_qua


def liet_ke_link_va_khung_hien_tai(driver):
    """In ra URL, các frame/iframe và các link liên quan vbden/số hiệu văn bản để dễ đối chiếu đường đi."""
    print(f"  -> URL hiện tại: {driver.current_url}")
    pattern_so = re.compile(r"\b\d{1,6}/[A-Za-zÀ-ỹĐđ][A-Za-zÀ-ỹĐđ0-9_.-]*(?:[&/-][A-Za-zÀ-ỹĐđ0-9_.-]+)*\b")
    links_tim_duoc = []

    def quet(drv, depth=0):
        if depth > 8:
            return
        try:
            f_src = drv.execute_script("return window.location.href;")
            for a in drv.find_elements(By.CSS_SELECTOR, "a"):
                txt = chuan_hoa(a.text)
                href = (a.get_attribute("href") or "").strip()
                onclick = (a.get_attribute("onclick") or "").strip()
                if any(k in (txt + href + onclick).casefold() for k in ("vbden", "10747", "ubnd", "pvhcc", "lienket", "liên kết")):
                    links_tim_duoc.append((depth, f_src, txt, href, onclick))
            body_txt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            ds_so = sorted(set(pattern_so.findall(body_txt)))
            if ds_so:
                print(f"  -> [depth={depth} | {f_src}] Các mã dạng số/chữ thấy trên khung: {ds_so[:15]}")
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

    for depth, f_src, txt, href, onclick in links_tim_duoc[:20]:
        print(f"  -> [Link depth={depth}] text='{txt}' | href='{href}' | onclick='{onclick}' | frame={f_src}")

    return links_tim_duoc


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

    print(f"  -> Tìm thấy {len(candidates)} file PDF văn bản:")
    for i, (u, fn) in enumerate(candidates, start=1):
        print(f"     {i}. {fn} | Mốc: {lay_moc_thoi_gian_tu_ten_file(fn)} | URL: {u}")

    pdf_url, chosen_name = candidates[0]
    print(f"  -> Chọn file PDF sau cùng: {chosen_name}")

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


def tong_hop_dong_thongke_kpi(ma_dt, ten_file_pdf, pdf_text):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là chuyên viên văn phòng tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Từ hồ sơ dự thảo {ma_dt} và nội dung tệp PDF ký số mới nhất {ten_file_pdf}:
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

        if DIRECT_VBDEN_URL:
            print(f"\n=== MỞ TRỰC TIẾP ĐƯỜNG LINK ĐÃ XÁC NHẬN: {DIRECT_VBDEN_URL} ===")
            driver.get(DIRECT_VBDEN_URL)
            time.sleep(5)
        else:
            print(f"\n=== BƯỚC 1: MỞ HỒ SƠ CÔNG VIỆC & CHỈ CHUỘT MỞ MÃ DỰ THẢO {TARGET_DT} ===")
            driver.get(URL_HOSOCV)
            time.sleep(6)
            chi_chuot_va_mo_theo_text(driver, TARGET_DT, timeout_sleep=5)

            print(f"\n=== BƯỚC 2: LIỆT KÊ LINK & KHUNG HIỆN TẠI ĐỂ XÁC ĐỊNH ĐƯỜNG LINK VB ĐẾN ===")
            links_tim_duoc = liet_ke_link_va_khung_hien_tai(driver)
            opened_vbden = False
            for _, _, _, href, onclick in links_tim_duoc:
                if href and "javascript:" not in href.casefold() and ("opendocument" in href.casefold() or "/str/" in href.casefold() or "/0/" in href.casefold()):
                    target_u = urljoin(driver.current_url, href)
                    print(f"  -> Mở link chi tiết VB đến: {target_u}")
                    driver.get(target_u)
                    time.sleep(5)
                    opened_vbden = True
                    break
            if not opened_vbden:
                print("  [INFO] Hãy xem log link/mã ở trên để lấy đúng đường link khi chỉ chuột vào văn bản đến.")
                return 0

        print("\n=== BƯỚC 3: LẤY TỆP PDF CÓ THỜI GIAN KÝ SỐ SAU CÙNG & ĐỌC HẠN XỬ LÝ ===")
        fname_pdf, pdf_text = tim_va_doc_pdf_ky_so_moi_nhat(driver, driver.current_url)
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
