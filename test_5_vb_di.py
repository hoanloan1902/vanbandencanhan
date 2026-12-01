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

# Dùng chung cấu hình chuẩn như sync_documents.py
HOST = "hscvkhcn.dienbien.gov.vn"
URL_LOGIN = f"https://{HOST}/qlvb/index.nsf"
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

TEST_LIMIT = 5  # Chạy thử 5 văn bản đi gần nhất


def chuan_hoa(text):
    text = unicodedata.normalize("NFC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def bo_dau_nhan(text):
    text = chuan_hoa(text).casefold()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.replace("đ", "d")
    text = re.sub(r"\s*/\s*", "/", text)
    return text.rstrip(":").strip()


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


def mo_danh_sach_van_ban_di(driver):
    """Mở danh sách văn bản đi (thử trực tiếp vbdi.nsf, nếu cần thì click menu Văn bản đi)."""
    candidate_urls = [
        f"https://{HOST}/qlvb/vbdi.nsf/default?openform",
        f"https://{HOST}/qlvb/vbdi.nsf",
    ]
    for url in candidate_urls:
        driver.get(url)
        time.sleep(5)
        if "vbdi.nsf" in driver.current_url.casefold():
            # Thử bấm menu danh sách bên trái nếu trang mặc định chưa hiện bảng
            def click_menu_vbdi(drv, depth=0):
                if depth > 4:
                    return
                for el in drv.find_elements(By.XPATH, "//a | //span | //td | //div"):
                    try:
                        txt = chuan_hoa(el.text).casefold()
                        if txt in {"văn bản đi", "tất cả văn bản đi", "danh sách văn bản đi", "đã ban hành", "văn bản đã phát hành"}:
                            if el.is_displayed():
                                drv.execute_script("arguments[0].click();", el)
                                time.sleep(3)
                                return
                    except Exception:
                        continue
                for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
                    try:
                        drv.switch_to.frame(f)
                        click_menu_vbdi(drv, depth + 1)
                        drv.switch_to.parent_frame()
                    except Exception:
                        drv.switch_to.default_content()

            driver.switch_to.default_content()
            click_menu_vbdi(driver)
            return


def lay_danh_sach_vb_di(driver, limit=5):
    danh_sach = []
    seen_urls = set()

    def quet_khung(drv, depth=0):
        if depth > 4 or len(danh_sach) >= limit:
            return

        for row in drv.find_elements(By.TAG_NAME, "tr"):
            if len(danh_sach) >= limit:
                break
            try:
                links = row.find_elements(
                    By.XPATH,
                    ".//a[contains(@href, '/vbdi.nsf/') or contains(@href, 'OpenDocument')]"
                )
                url_detail = ""
                for link in links:
                    href = link.get_attribute("href") or ""
                    parsed = urlparse(href)
                    path = parsed.path.casefold()
                    if parsed.hostname == HOST and "vbdi.nsf" in path and (
                        "opendocument" in path or "/0/" in path or "/str/" in path
                    ):
                        url_detail = href
                        break

                if url_detail:
                    base_url = url_detail.split("?")[0]
                    if base_url not in seen_urls:
                        seen_urls.add(base_url)
                        danh_sach.append({
                            "row_text": chuan_hoa(row.text),
                            "url": url_detail
                        })
            except Exception:
                continue

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(danh_sach) >= limit:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_khung(driver)
    return danh_sach


def lay_gia_tri_o(cell):
    val_text = chuan_hoa(cell.text)
    for ctrl in cell.find_elements(By.CSS_SELECTOR, "input, textarea, select"):
        if not ctrl.is_displayed():
            continue
        ctype = (ctrl.get_attribute("type") or "").casefold()
        if ctype in {"hidden", "password", "checkbox", "radio"}:
            continue
        v = chuan_hoa(ctrl.get_attribute("value"))
        if v:
            return v
    return val_text


def trich_xuat_chi_tiet_vb_di(driver):
    so_ky_hieu = ""
    ngay_ban_hanh = ""
    trich_yeu = ""
    nguoi_soan = ""

    def quet_bang(drv, depth=0):
        nonlocal so_ky_hieu, ngay_ban_hanh, trich_yeu, nguoi_soan
        if depth > 4:
            return

        for row in drv.find_elements(By.TAG_NAME, "tr"):
            cells = row.find_elements(By.XPATH, "./th | ./td")
            if len(cells) < 2:
                continue
            for i in range(len(cells) - 1):
                nhan = bo_dau_nhan(cells[i].text)
                if not nhan or len(nhan) > 40:
                    continue
                gia_tri = lay_gia_tri_o(cells[i + 1])
                if not gia_tri:
                    continue

                if nhan in {"so/ky hieu", "so ky hieu", "so hieu", "so van ban di"} and not so_ky_hieu:
                    so_ky_hieu = gia_tri
                elif nhan in {"ngay ban hanh", "ngay ky", "ngay van ban", "ngay phat hanh"} and not ngay_ban_hanh:
                    ngay_ban_hanh = gia_tri
                elif nhan in {"trich yeu", "trich yeu noi dung"} and not trich_yeu:
                    trich_yeu = gia_tri
                elif nhan in {"nguoi soan", "chuyen vien soan thao", "nguoi tao"} and not nguoi_soan:
                    nguoi_soan = gia_tri

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_bang(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_bang(driver)
    return {
        "so_hieu_di": so_ky_hieu or "Không xác định",
        "ngay_ban_hanh": ngay_ban_hanh,
        "trich_yeu_di": trich_yeu,
        "nguoi_soan": nguoi_soan,
    }


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    for m in re.finditer(r"(\d{2})(\d{2})(\d{4})[_-](\d{2})(\d{2})(\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def tim_va_doc_pdf_vb_di(driver, detail_url):
    files = []

    def quet_link_pdf(drv, depth=0):
        if depth > 4:
            return
        for link in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = link.get_attribute("href") or ""
            parsed = urlparse(href)
            if parsed.scheme != "https" or parsed.hostname != HOST:
                continue
            path = unquote(parsed.path)
            if "/$file/" not in path.casefold():
                continue
            filename = path.rsplit("/", 1)[-1]
            if filename.casefold().endswith(".pdf"):
                if not any(u == href for u, _ in files):
                    files.append((href, filename))

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_link_pdf(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_link_pdf(driver)
    if not files:
        return ""

    dongdau_files = [(u, f) for u, f in files if "dongdau" in f.casefold()]
    if dongdau_files:
        dongdau_files.sort(key=lambda item: lay_moc_thoi_gian_tu_ten_file(item[1]), reverse=True)
        pdf_url, fname = dongdau_files[0]
    else:
        files.sort(key=lambda item: lay_moc_thoi_gian_tu_ten_file(item[1]), reverse=True)
        pdf_url, fname = files[0]

    print(f"  -> Đọc file PDF: {fname}")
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
            return ""
        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]

        reader = PdfReader(BytesIO(pdf_data), strict=False)
        text = ""
        for page in reader.pages[:3]:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return text


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=30, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def match_with_gemini(outgoing_5, incoming_list):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là trợ lý hành chính tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Hãy đối chiếu 5 VĂN BẢN ĐI gần nhất dưới đây với danh sách VĂN BẢN ĐẾN để xác định văn bản đi nào trả lời/thực hiện nhiệm vụ của văn bản đến nào (dựa trên phần "Căn cứ...", "Thực hiện Công văn số...", hoặc trùng nội dung nhiệm vụ).

DANH SÁCH VĂN BẢN ĐẾN:
{json.dumps(incoming_list, ensure_ascii=False, indent=2)}

DANH SÁCH 5 VĂN BẢN ĐI GẦN NHẤT:
{json.dumps(outgoing_5, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "matched": true,
    "so_hieu_den": "Số hiệu VB đến khớp được (chỉ lấy phần số hiệu, VD: 10747/UBND-PVHCC; để rỗng nếu không khớp)",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Hoàn thành theo văn bản số <so_hieu_di>"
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

        mo_danh_sach_van_ban_di(driver)
        raw_docs = lay_danh_sach_vb_di(driver, limit=TEST_LIMIT)
        print(f"[INFO] Đã lấy {len(raw_docs)} văn bản đi gần nhất.")

        outgoing_5 = []
        for idx, item in enumerate(raw_docs, start=1):
            print(f"\n--- Đọc chi tiết VB đi {idx}/{len(raw_docs)} ---")
            driver.get(item["url"])
            WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            time.sleep(1)

            info = trich_xuat_chi_tiet_vb_di(driver)
            pdf_text = tim_va_doc_pdf_vb_di(driver, item["url"])

            # Lấy ngày ký số từ chữ ký điện tử nếu có (VD: Giờ ký: 2026-11-27T16:22:15)
            m_sign = re.search(r"Giờ ký:\s*(\d{4})-(\d{2})-(\d{2})", pdf_text)
            ngay_ky_so = f"{m_sign.group(3)}/{m_sign.group(2)}/{m_sign.group(1)}" if m_sign else ""

            ngay_chot = ngay_ky_so or info["ngay_ban_hanh"]
            print(f"  -> Số hiệu: {info['so_hieu_di']} | Ngày: {ngay_chot} | Trích yếu: {info['trich_yeu_di'][:60]}")

            outgoing_5.append({
                "so_hieu_di": info["so_hieu_di"],
                "ngay_ban_hanh": ngay_chot,
                "trich_yeu_di": info["trich_yeu_di"],
                "nguoi_soan": info["nguoi_soan"],
                "row_text": item["row_text"],
                "pdf_text": pdf_text[:4000]
            })

        incoming_list = fetch_vb_den_from_sheet()
        print(f"\n[INFO] Đã tải {len(incoming_list)} văn bản đến từ sheet VB_Den.")

        if not outgoing_5:
            print("[WARN] Chưa lấy được văn bản đi nào, dừng gửi AI.")
            return 0

        results = match_with_gemini(outgoing_5, incoming_list)
        print("\n=== KẾT QUẢ ĐỐI CHIẾU AI ===")
        print(json.dumps(results, ensure_ascii=False, indent=2))

        post_res = requests.post(
            GOOGLE_WEB_APP_URL,
            json={"action": "sync_kpi_test", "results": results},
            timeout=30,
            verify=False
        )
        print("\n=== PHẢN HỒI TỪ GOOGLE SHEETS ===")
        print(post_res.text)
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
