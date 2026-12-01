import builtins
import json
import os
import re
import sys
import time
import unicodedata
import warnings
from urllib.parse import urlparse

import requests
import urllib3
from google import genai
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

TEST_INCOMING_LIMIT = 5  # Lấy 5 văn bản đến để tìm ngược lại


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


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{GOOGLE_WEB_APP_URL}?action=get_vb_den", timeout=30, verify=False)
    resp.raise_for_status()
    return resp.json().get("data", [])


def thu_thap_van_ban_tren_trang(driver, max_docs=80):
    """Quét toàn bộ link tài liệu (.nsf ... OpenDocument) trên trang hiện tại và các frame con."""
    found = []
    seen = set()

    def quet_khung(drv, depth=0):
        if depth > 4 or len(found) >= max_docs:
            return
        try:
            for link in drv.find_elements(By.CSS_SELECTOR, "a[href]"):
                if len(found) >= max_docs:
                    break
                href = link.get_attribute("href") or ""
                parsed = urlparse(href)
                path_low = parsed.path.casefold()
                if parsed.hostname == HOST and ".nsf" in path_low and (
                    "opendocument" in path_low or "/0/" in path_low or "/str/" in path_low
                ):
                    base_u = href.split("?")[0]
                    if base_u not in seen:
                        seen.add(base_u)
                        txt = chuan_hoa(link.text)
                        parent_txt = ""
                        try:
                            tr = link.find_element(By.XPATH, "./ancestor::tr[1]")
                            parent_txt = chuan_hoa(tr.text)
                        except Exception:
                            parent_txt = txt
                        found.append({
                            "url": href,
                            "link_text": txt,
                            "row_text": parent_txt[:400],
                        })
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            if len(found) >= max_docs:
                break
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_khung(driver)
    return found


def tim_nguoc_cho_5_vb_den(driver, top_5_den):
    """
    Tìm ngược lại trên hệ thống HSCV cho 5 văn bản đến:
    Duyệt các view/trang thường gặp trên hệ thống (trang chủ sau đăng nhập, danh sách vbdi/vbden)
    và tìm các bản ghi/tài liệu có nhắc tới số hiệu hoặc từ khóa của 5 văn bản đến.
    """
    urls_to_check = [
        driver.current_url,
        f"https://{HOST}/qlvb/index.nsf",
        f"https://{HOST}/qlvb/vbdi.nsf",
        f"https://{HOST}/qlvb/vbden.nsf",
    ]

    all_candidates = []
    seen_urls = set()

    for u in urls_to_check:
        if not u:
            continue
        try:
            driver.get(u)
            time.sleep(3)
            docs = thu_thap_van_ban_tren_trang(driver, max_docs=100)
            for d in docs:
                base_u = d["url"].split("?")[0]
                if base_u not in seen_urls:
                    seen_urls.add(base_u)
                    all_candidates.append(d)
        except Exception:
            continue

    print(f"[INFO] Tổng số bản ghi/link quét được trên hệ thống để đối chiếu ngược: {len(all_candidates)}")

    reverse_hits = []
    for vb_den in top_5_den:
        so_hieu = chuan_hoa(vb_den.get("so_hieu_clean") or vb_den.get("so_hieu_raw") or "")
        so_dau = so_hieu.split("/")[0].strip() if "/" in so_hieu else so_hieu
        trich_yeu = chuan_hoa(vb_den.get("trich_yeu") or "")

        matched_rows = []
        for cand in all_candidates:
            blob = f"{cand['link_text']} {cand['row_text']}".casefold()
            if (so_hieu and so_hieu.casefold() in blob) or (
                len(so_dau) >= 2 and re.search(rf"\b{re.escape(so_dau.casefold())}\b", blob)
            ):
                matched_rows.append(cand)

        print(f"  - VB đến [{so_hieu}] ({trich_yeu[:45]}...): tìm thấy {len(matched_rows)} bản ghi liên quan.")
        for m in matched_rows[:3]:
            # Đọc nhanh nội dung trang chi tiết nếu khớp
            detail_snippet = ""
            try:
                driver.get(m["url"])
                time.sleep(2)
                driver.switch_to.default_content()
                body_txt = chuan_hoa(driver.find_element(By.TAG_NAME, "body").text)
                detail_snippet = body_txt[:2500]
            except Exception:
                detail_snippet = m["row_text"]

            reverse_hits.append({
                "vb_den_so_hieu": so_hieu,
                "vb_den_ngay_nhan": vb_den.get("ngay_nhan_viec", ""),
                "vb_den_trich_yeu": trich_yeu,
                "vb_den_han_xu_ly": vb_den.get("han_xu_ly", ""),
                "candidate_url": m["url"],
                "candidate_text": m["row_text"],
                "detail_snippet": detail_snippet,
            })

    return reverse_hits


def match_with_gemini(top_5_den, reverse_hits):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Bạn là trợ lý hành chính tại Sở Khoa học và Công nghệ tỉnh Điện Biên.
Dưới đây là 5 VĂN BẢN ĐẾN và các kết quả TÌM NGƯỢC LẠI trên hệ thống HSCV.
Hãy xác định với từng văn bản đến trong 5 văn bản đến trên xem có văn bản đi / văn bản trả lời nào tương ứng hay chưa.

5 VĂN BẢN ĐẾN:
{json.dumps(top_5_den, ensure_ascii=False, indent=2)}

KẾT QUẢ TÌM NGƯỢC LẠI TRÊN HỆ THỐNG:
{json.dumps(reverse_hits, ensure_ascii=False, indent=2)}

Trả về duy nhất JSON Array (không giải thích thêm):
[
  {{
    "so_hieu_di": "Số hiệu VB đi tìm được (hoặc 'Chưa tìm thấy VB đi' nếu chưa có)",
    "ngay_hoan_thanh": "dd/mm/yyyy hoặc rỗng",
    "matched": true,
    "so_hieu_den": "Số hiệu VB đến (chỉ lấy phần số hiệu, VD: 10747/UBND-PVHCC)",
    "hinh_thuc_hoan_thanh": "Ban hành VB đi",
    "ghi_chu": "Ghi chú ngắn gọn kết quả tìm ngược lại"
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

    incoming_list = fetch_vb_den_from_sheet()
    print(f"[INFO] Đã tải {len(incoming_list)} văn bản đến từ sheet VB_Den.")

    top_5_den = incoming_list[:TEST_INCOMING_LIMIT]
    print(f"[INFO] Chọn {len(top_5_den)} văn bản đến để tìm ngược lại:")
    for i, item in enumerate(top_5_den, 1):
        print(f"  {i}. {item.get('so_hieu_clean') or item.get('so_hieu_raw')} | Hạn: {item.get('han_xu_ly')} | {str(item.get('trich_yeu', ''))[:55]}")

    driver = None
    try:
        driver = tao_trinh_duyet()
        dang_nhap(driver)

        reverse_hits = tim_nguoc_cho_5_vb_den(driver, top_5_den)
        print(f"[INFO] Tổng số điểm khớp ngược lại thu được: {len(reverse_hits)}")

        results = match_with_gemini(top_5_den, reverse_hits)
        print("\n=== KẾT QUẢ ĐỐI CHIẾU NGƯỢC LẠI (AI) ===")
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
