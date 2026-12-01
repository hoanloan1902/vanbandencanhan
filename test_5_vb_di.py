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
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

TEST_OUTGOING_LIMIT = 5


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


def mo_so_van_ban_di(driver):
    """Mở sổ văn bản đi: thử bấm link/menu Văn bản đi trên giao diện hoặc mở vbdi.nsf."""
    def thu_click_menu_vb_di(drv, depth=0):
        if depth > 4:
            return False
        for el in drv.find_elements(By.XPATH, "//a | //span | //td | //li"):
            try:
                txt = chuan_hoa(el.text).casefold()
                href = (el.get_attribute("href") or "").casefold()
                if "logout" in href or "thoát" in txt:
                    continue
                if txt in {"văn bản đi", "sổ văn bản đi", "danh sách văn bản đi", "vb đi", "quản lý văn bản đi"} or "vbdi.nsf" in href:
                    if el.is_displayed():
                        drv.execute_script("arguments[0].click();", el)
                        time.sleep(3)
                        return True
            except Exception:
                continue
        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                if thu_click_menu_vb_di(drv, depth + 1):
                    return True
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()
        return False

    driver.switch_to.default_content()
    if thu_click_menu_vb_di(driver):
        return

    for url in [
        f"https://{HOST}/qlvb/vbdi.nsf",
        f"https://{HOST}/qlvb/vbdi.nsf/default?openform",
    ]:
        try:
            driver.get(url)
            time.sleep(4)
            if "vbdi.nsf" in driver.current_url.casefold():
                return
        except Exception:
            continue


def thu_thap_link_van_ban_di(driver, limit=5):
    """Chỉ lấy các bản ghi tài liệu văn bản đi thực sự (bỏ qua link menu/đăng xuất)."""
    docs = []
    seen = set()

    skip_words = {"trang chủ", "danh mục", "thông tin tổng hợp", "thoát", "hướng dẫn", "tìm kiếm"}

    def quet_khung(drv, depth=0):
        if depth > 4 or len(docs) >= limit:
            return
        try:
            for link in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                if len(docs) >= limit:
                    break
                href = link.get_attribute("href") or ""
                parsed = urlparse(href)
                path_low = parsed.path.casefold()
                txt = chuan_hoa(link.text)
                txt_low = txt.casefold()

                if not txt or txt_low in skip_words or "logout" in href.casefold():
                    continue
                if "vbden.nsf" in path_low:
                    continue

                is_doc_link = (
                    parsed.hostname == HOST
                    and ".nsf" in path_low
                    and ("opendocument" in path_low or "/0/" in path_low or "/str/" in path_low)
                )
                if is_doc_link:
                    base_u = href.split("?")[0]
                    if base_u not in seen:
                        seen.add(base_u)
                        row_txt = ""
                        try:
                            tr = link.find_element(By.XPATH, "./ancestor::tr[1]")
                            row_txt = chuan_hoa(tr.text)
                        except Exception:
                            row_txt = txt
                        docs.append({
                            "url": href,
                            "link_text": txt,
                            "row_text": row_txt[:500]
                        })
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(docs) >= limit:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_khung(driver)
    return docs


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


def trich_xuat_chi_tiet_vb_di(driver, fallback_row=""):
    so_ky_hieu = ""
    ngay_ban_hanh = ""
    trich_yeu = ""
    body_dump = ""

    def quet_bang(drv, depth=0):
        nonlocal so_ky_hieu, ngay_ban_hanh, trich_yeu, body_dump
        if depth > 4:
            return
        try:
            bt = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            if len(bt) > len(body_dump):
                body_dump = bt[:2500]
        except Exception:
            pass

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

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_bang(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_bang(driver)

    if not so_ky_hieu:
        m_so = re.search(r"(\d+\s*/\s*[A-Za-zÀ-ỹ0-9\-]+)", f"{fallback_row} {body_dump}")
        if m_so:
            so_ky_hieu = m_so.group(1).replace(" ", "")

    if not ngay_ban_hanh:
        m_ngay = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", f"{fallback_row} {body_dump}")
        if m_ngay:
            ngay_ban_hanh = m_ngay.group(1)

    return {
        "so_hieu_di": so_ky_hieu or "Không rõ số hiệu",
        "ngay_ban_hanh": ngay_ban_hanh,
        "trich_yeu_di": trich_yeu or fallback_row or body_dump[:300],
    }


def doc_pdf_vb_di(driver, detail_url):
    files = []

    def quet_pdf(drv, depth=0):
        if depth > 4:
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
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_pdf(driver)
    if not files:
        return ""

    dongdau = [(u, f) for u, f in files if "dongdau" in f.casefold()]
    pdf_url, fname = (dongdau or files)[0]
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
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=90, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def tim_vb_den_cho_5_vb_di(outgoing_5, incoming_list):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là trợ lý hành chính tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Chiều xử lý đúng là:
1. Lấy từng văn bản trong DANH SÁCH 5 VĂN BẢN ĐI.
2. Dựa vào trích yếu, căn cứ, số hiệu văn bản nhắc đến hoặc nội dung nhiệm vụ của từng VĂN BẢN ĐI, tìm xem nó trả lời / thực hiện / báo cáo cho VĂN BẢN ĐẾN nào trong DANH SÁCH VĂN BẢN ĐẾN.

DANH SÁCH 5 VĂN BẢN ĐI:
{json.dumps(outgoing_5, ensure_ascii=False, indent=2)}

DANH SÁCH VĂN BẢN ĐẾN:
{json.dumps(incoming_list, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "matched": true,
    "so_hieu_den": "Số hiệu VB đến tìm được từ danh sách VB đến (chỉ lấy phần số hiệu, VD: 10700/UBND-KGVX; để rỗng nếu chưa tìm thấy VB đến tương ứng)",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Giải thích ngắn gọn căn cứ tìm thấy VB đến tương ứng"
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
        mo_so_van_ban_di(driver)

        raw_vb_di = thu_thap_link_van_ban_di(driver, limit=TEST_OUTGOING_LIMIT)
        print(f"\n=== BƯỚC 1: LIỆT KÊ {len(raw_vb_di)} VĂN BẢN ĐI ===")

        outgoing_5 = []
        for idx, item in enumerate(raw_vb_di, start=1):
            print(f"\n--- VB đi #{idx} ---")
            driver.get(item["url"])
            WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            time.sleep(1)

            info = trich_xuat_chi_tiet_vb_di(driver, fallback_row=item.get("row_text", ""))
            pdf_text = doc_pdf_vb_di(driver, item["url"])

            m_sign = re.search(r"Giờ ký:\s*(\d{4})-(\d{2})-(\d{2})", pdf_text)
            ngay_ky_so = f"{m_sign.group(3)}/{m_sign.group(2)}/{m_sign.group(1)}" if m_sign else ""
            ngay_chot = ngay_ky_so or info["ngay_ban_hanh"]

            doc_obj = {
                "stt": idx,
                "so_hieu_di": info["so_hieu_di"],
                "ngay_ban_hanh": ngay_chot,
                "trich_yeu_di": info["trich_yeu_di"],
                "pdf_text": pdf_text[:3500],
            }
            outgoing_5.append(doc_obj)
            print(f"  [{idx}] Số hiệu: {doc_obj['so_hieu_di']} | Ngày: {doc_obj['ngay_ban_hanh']} | Trích yếu: {str(doc_obj['trich_yeu_di'])[:80]}")

        incoming_list = fetch_vb_den_from_sheet()
        print(f"\n=== BƯỚC 2: TÌM VB ĐẾN TƯƠNG ỨNG CHO 5 VB ĐI (ĐỐI CHIẾU VỚI {len(incoming_list)} VB ĐẾN) ===")

        if not outgoing_5:
            print("[WARN] Chưa liệt kê được VB đi nào từ đường dẫn hiện tại.")
            return 0

        results = tim_vb_den_cho_5_vb_di(outgoing_5, incoming_list)
        print("\n=== KẾT QUẢ TÌM VB ĐẾN TỪ 5 VB ĐI ===")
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
            print("\n[INFO] Chưa có văn bản đi nào khớp với văn bản đến trong danh sách (bỏ qua ghi đè sheet).")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
