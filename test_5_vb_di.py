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

TEST_OUTGOING_LIMIT = 5  # Liệt kê 5 văn bản đi trước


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


def thu_thap_link_van_ban_di(driver, limit=5):
    """Liệt kê tối đa 5 văn bản đi từ các khung/view hiện có hoặc trang văn bản đi."""
    docs = []
    seen = set()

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
                # Loại trừ rõ ràng vbden.nsf; ưu tiên link có 'di' hoặc tài liệu OpenDocument
                if parsed.hostname == HOST and ".nsf" in path_low and "vbden.nsf" not in path_low:
                    if any(k in path_low for k in ("opendocument", "/0/", "/str/", "vbdi", "di.nsf", "vanbandi")):
                        base_u = href.split("?")[0]
                        if base_u not in seen:
                            seen.add(base_u)
                            row_txt = ""
                            try:
                                tr = link.find_element(By.XPATH, "./ancestor::tr[1]")
                                row_txt = chuan_hoa(tr.text)
                            except Exception:
                                row_txt = chuan_hoa(link.text)
                            docs.append({
                                "url": href,
                                "link_text": chuan_hoa(link.text),
                                "row_text": row_txt[:400]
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

    if docs:
        return docs

    # Nếu trang mặc định chưa có link VB đi, thử mở các đường dẫn sổ văn bản đi thường gặp
    fallback_urls = [
        f"https://{HOST}/qlvb/vbdi.nsf/default?openform",
        f"https://{HOST}/qlvb/vbdi.nsf",
        f"https://{HOST}/qlvb/qlvb_khcn.nsf",
    ]
    for u in fallback_urls:
        try:
            driver.get(u)
            time.sleep(3)
            driver.switch_to.default_content()
            quet_khung(driver)
            if docs:
                break
        except Exception:
            continue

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

    def quet_bang(drv, depth=0):
        nonlocal so_ky_hieu, ngay_ban_hanh, trich_yeu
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

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_bang(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_bang(driver)

    if not so_ky_hieu and fallback_row:
        m_so = re.search(r"(\d+\s*/\s*[A-Za-zÀ-ỹ0-9\-]+)", fallback_row)
        if m_so:
            so_ky_hieu = m_so.group(1).replace(" ", "")

    return {
        "so_hieu_di": so_ky_hieu or "Không rõ số hiệu",
        "ngay_ban_hanh": ngay_ban_hanh,
        "trich_yeu_di": trich_yeu or fallback_row,
    }


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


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
    target_list = dongdau if dongdau else files
    target_list.sort(key=lambda item: lay_moc_thoi_gian_tu_ten_file(item[1]), reverse=True)
    pdf_url, fname = target_list[0]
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


def tim_vb_den_cho_5_vb_di(outgoing_5, incoming_list):
    """Chiều thuận: Từ 5 văn bản đi đã liệt kê, tìm xem mỗi VB đi trả lời/thực hiện VB đến nào."""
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

        # BƯỚC 1: Liệt kê 5 văn bản đi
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
            print(f"  [{idx}] Số hiệu: {doc_obj['so_hieu_di']} | Ngày: {doc_obj['ngay_ban_hanh']} | Trích yếu: {str(doc_obj['trich_yeu_di'])[:70]}")

        # BƯỚC 2: Tải danh sách văn bản đến và tìm ngược lại từ 5 văn bản đi
        incoming_list = fetch_vb_den_from_sheet()
        print(f"\n=== BƯỚC 2: TÌM VB ĐẾN TƯƠNG ỨNG CHO 5 VB ĐI (ĐỐI CHIẾU VỚI {len(incoming_list)} VB ĐẾN) ===")

        if not outgoing_5:
            print("[WARN] Chưa liệt kê được VB đi nào từ đường dẫn hiện tại.")
            return 0

        results = tim_vb_den_cho_5_vb_di(outgoing_5, incoming_list)
        print("\n=== KẾT QUẢ TÌM VB ĐẾN TỪ 5 VB ĐI ===")
        print(json.dumps(results, ensure_ascii=False, indent=2))

        matched_only = [r for r in results if r.get("matched") and r.get("so_hieu_den")]
        post_res = requests.post(
            GOOGLE_WEB_APP_URL,
            json={"action": "sync_kpi_test", "results": matched_only},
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
