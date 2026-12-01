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
URL_VB_DI = f"https://{HOST}/qlvb/vbdi.nsf/Default?OpenForm"
USERNAME = "hoanph.skhcn"
OFFICE_PASSWORD = os.getenv("OFFICE_PASSWORD", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()

# Mở rộng số lượng văn bản đi quét (có thể đổi thành 30, 50...)
OUTGOING_LIMIT = 30
# Số lượng văn bản đi tối đa gửi cho AI đối chiếu mỗi lượt để tránh quá dài
AI_BATCH_SIZE = 25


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


def la_so_hieu_van_ban_di_hop_le(token):
    token = token.strip()
    if re.fullmatch(r"\d{1,2}/\d{1,2}(?:/\d{2,4})?", token):
        return False
    return bool(re.fullmatch(r"\d{1,6}/[A-Za-zÀ-ỹ][A-Za-zÀ-ỹ0-9_.\-]*(?:/[A-Za-zÀ-ỹ0-9_.\-]+)*", token))


def lay_danh_sach_van_ban_di(driver, limit=30):
    driver.get(URL_VB_DI)
    time.sleep(6)

    docs = []
    seen = set()
    token_regex = re.compile(r"\b\d{1,6}/[A-Za-zÀ-ỹ0-9_.\-]+(?:/[A-Za-zÀ-ỹ0-9_.\-]+)*\b")
    date_pattern = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")

    def quet_khung(drv, depth=0):
        if depth > 5 or len(docs) >= limit:
            return
        try:
            trs = drv.find_elements(By.TAG_NAME, "tr")
            for tr in trs:
                if len(docs) >= limit:
                    break
                row_txt = chuan_hoa(tr.text)
                if not row_txt or len(row_txt) < 15:
                    continue

                so_hieu = ""
                for m in token_regex.finditer(row_txt):
                    cand = m.group(0)
                    if la_so_hieu_van_ban_di_hop_le(cand):
                        so_hieu = cand
                        break

                if not so_hieu:
                    continue

                m_ngay = date_pattern.search(row_txt)
                ngay_tao = m_ngay.group(0) if m_ngay else ""
                key = f"{so_hieu}|{ngay_tao}"
                if key in seen:
                    continue
                seen.add(key)

                pos = row_txt.find(so_hieu)
                after_so = row_txt[pos + len(so_hieu):].strip(" -|:\t") if pos != -1 else row_txt
                trich_yeu = after_so[:300]

                detail_url = ""
                try:
                    for lk in tr.find_elements(By.CSS_SELECTOR, "a[href]"):
                        href = lk.get_attribute("href") or ""
                        if href and "javascript:" not in href.casefold() and not href.rstrip("/").endswith("#"):
                            detail_url = href
                            break
                except Exception:
                    pass

                docs.append({
                    "so_hieu_di": so_hieu,
                    "ngay_ban_hanh": ngay_tao,
                    "trich_yeu_di": trich_yeu,
                    "url": detail_url,
                })
        except Exception as e:
            print(f"  [WARN] Lỗi quét khung depth={depth}: {e}")

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(docs) >= limit:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_khung(driver)
    return docs


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r"(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})", filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass
    return max(cac_moc) if cac_moc else datetime.min


def doc_pdf_chi_tiet(driver, detail_url):
    if not detail_url:
        return ""
    try:
        driver.get(detail_url)
        time.sleep(1.5)
    except Exception:
        return ""

    files = []

    def quet_pdf(drv, depth=0):
        if depth > 5:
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
                try:
                    drv.switch_to.default_content()
                except Exception:
                    pass

    driver.switch_to.default_content()
    quet_pdf(driver)
    if not files:
        return ""

    dongdau = [(u, f) for u, f in files if "dongdau" in f.casefold()]
    target_list = dongdau if dongdau else files
    target_list.sort(key=lambda x: lay_moc_thoi_gian_tu_ten_file(x[1]), reverse=True)
    pdf_url, _ = target_list[0]

    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": detail_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))
        resp = session.get(pdf_url, verify=False, timeout=25)
        if resp.status_code != 200:
            return ""
        pdf_data = resp.content
        idx_pdf = pdf_data.find(b"%PDF-")
        if idx_pdf > 0:
            pdf_data = pdf_data[idx_pdf:]
        reader = PdfReader(BytesIO(pdf_data), strict=False)
        text = ""
        for page in reader.pages[:2]:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return text


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=90, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def tim_vb_den_cho_ds_vb_di(outgoing_docs, incoming_list):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là trợ lý hành chính tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Chiều xử lý đúng là:
1. Lấy từng văn bản trong DANH SÁCH VĂN BẢN ĐI.
2. Đối chiếu với TOÀN BỘ DANH SÁCH VĂN BẢN ĐẾN để xem văn bản đi nào thực sự trả lời / báo cáo / tham mưu / thực hiện trực tiếp cho văn bản đến nào.
3. QUY TẮC CHẶT CHẼ: Chỉ đặt "matched": true khi có căn cứ rõ ràng và chắc chắn (như nhắc đúng số hiệu văn bản đến, ngày/nội dung công việc trực tiếp tương ứng). Nếu chỉ trùng chung chung một từ khóa thì PHẢI đặt "matched": false và để "so_hieu_den": "" (tuyệt đối không đoán mò).

DANH SÁCH VĂN BẢN ĐI:
{json.dumps(outgoing_docs, ensure_ascii=False, indent=2)}

DANH SÁCH VĂN BẢN ĐẾN:
{json.dumps(incoming_list, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi",
    "ngay_hoan_thanh": "dd/mm/yyyy",
    "matched": false,
    "so_hieu_den": "",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Nêu rõ căn cứ khớp hoặc lý do chưa đủ căn cứ khớp"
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

        raw_vb_di = lay_danh_sach_van_ban_di(driver, limit=OUTGOING_LIMIT)
        print(f"\n=== BƯỚC 1: LIỆT KÊ {len(raw_vb_di)} VĂN BẢN ĐI ===")

        outgoing_docs = []
        for idx, item in enumerate(raw_vb_di, start=1):
            pdf_text = doc_pdf_chi_tiet(driver, item.get("url", ""))
            m_sign = re.search(r"Giờ ký:\s*(\d{4})-(\d{2})-(\d{2})", pdf_text)
            ngay_ky_so = f"{m_sign.group(3)}/{m_sign.group(2)}/{m_sign.group(1)}" if m_sign else ""
            ngay_chot = ngay_ky_so or item["ngay_ban_hanh"]

            doc_obj = {
                "stt": idx,
                "so_hieu_di": item["so_hieu_di"],
                "ngay_ban_hanh": ngay_chot,
                "trich_yeu_di": item["trich_yeu_di"],
                "pdf_text": pdf_text[:2000],
            }
            outgoing_docs.append(doc_obj)
            print(f"  [{idx}] Số hiệu: {doc_obj['so_hieu_di']} | Ngày: {doc_obj['ngay_ban_hanh']} | Trích yếu: {doc_obj['trich_yeu_di'][:75]}")

        incoming_list = fetch_vb_den_from_sheet()
        print(f"\n=== BƯỚC 2: ĐỐI CHIẾU {len(outgoing_docs)} VB ĐI VỚI {len(incoming_list)} VB ĐẾN ===")

        if not outgoing_docs:
            print("[WARN] Không lấy được văn bản đi nào.")
            return 0

        all_results = []
        for start_i in range(0, len(outgoing_docs), AI_BATCH_SIZE):
            batch = outgoing_docs[start_i:start_i + AI_BATCH_SIZE]
            batch_res = tim_vb_den_cho_ds_vb_di(batch, incoming_list)
            all_results.extend(batch_res)

        print("\n=== KẾT QUẢ ĐỐI CHIẾU ===")
        print(json.dumps(all_results, ensure_ascii=False, indent=2))

        matched_only = [r for r in all_results if r.get("matched") and r.get("so_hieu_den")]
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
            print("\n[INFO] Không có văn bản đi nào đủ căn cứ khớp văn bản đến.")
        return 0
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
