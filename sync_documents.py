import base64
import builtins
import os
import re
import sys
import time
import warnings
import unicodedata
from io import BytesIO
from urllib.parse import unquote, urlparse
from datetime import datetime, timedelta, timezone

import requests
import urllib3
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
GOOGLE_WEB_APP_URL = os.getenv("GOOGLE_WEB_APP_URL", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

# Cấu hình Zalo Bot (lấy từ GitHub Actions Secrets)
ZALO_BOT_TOKEN = os.getenv("ZALO_BOT_TOKEN", "").strip()
ZALO_CHAT_ID = os.getenv("ZALO_CHAT_ID", "").strip()
ZALO_API_URL_TEMPLATE = os.getenv(
    "ZALO_API_URL_TEMPLATE",
    "https://bot-api.zapps.me/bot{token}/sendMessage"
).strip()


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
    password = os.getenv("OFFICE_PASSWORD", "")
    if not USERNAME or not password:
        raise RuntimeError("Thiếu thông tin đăng nhập (OFFICE_PASSWORD).")

    wait = WebDriverWait(driver, 40)
    driver.get(URL_LOGIN)

    user_input = wait.until(EC.visibility_of_element_located((By.NAME, "Username")))
    pass_input = wait.until(EC.visibility_of_element_located((By.NAME, "Password")))

    user_input.clear()
    user_input.send_keys(USERNAME)
    pass_input.clear()
    pass_input.send_keys(password)

    form = pass_input.find_element(By.XPATH, "./ancestor::form[1]")
    form.find_element(By.CSS_SELECTOR, "input[type='submit']").click()
    wait.until(EC.invisibility_of_element_located((By.NAME, "Password")))
    print("-> Đăng nhập thành công vào hệ thống HSCV!")


def thu_thập_thong_tin_trang_hien_tai(driver, seen_urls):
    danh_sach = []

    def quet_khung(drv, depth=0):
        if depth > 4:
            return

        rows = drv.find_elements(By.TAG_NAME, "tr")
        for row in rows:
            try:
                checkboxes = row.find_elements(By.XPATH, "./td//input[@type='checkbox']")
                if not checkboxes:
                    continue

                row_text = row.text.strip()
                links = row.find_elements(
                    By.XPATH,
                    ".//a[contains(@href, '/vbden.nsf/str/') or contains(@href, '/vbden.nsf/0/') or contains(@href, 'OpenDocument')]"
                )
                url_detail = ""
                for link in links:
                    href = link.get_attribute("href") or ""
                    parsed = urlparse(href)
                    path = parsed.path.casefold()
                    if parsed.hostname == HOST and any(sub in path for sub in ["/vbden.nsf/str/", "/vbden.nsf/0/", "opendocument"]):
                        url_detail = href
                        break

                if url_detail:
                    base_url = url_detail.split("?")[0]
                    if base_url not in seen_urls:
                        seen_urls.add(base_url)
                        danh_sach.append({
                            "row_text": row_text,
                            "url": url_detail
                        })
            except Exception:
                continue

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_khung(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_khung(driver)
    return danh_sach


def chuyen_trang_tiep(driver, so_trang_tiep):
    def click_next(drv):
        try:
            xpath_expr = (
                f"//*[normalize-space(text())='Trang {so_trang_tiep}' "
                f"or normalize-space(text())='{so_trang_tiep}' "
                f"or contains(@title, 'Trang sau') "
                f"or normalize-space(text())='>' "
                f"or contains(@class, 'next')]"
            )
            elements = drv.find_elements(By.XPATH, xpath_expr)
            for el in elements:
                if el.is_displayed():
                    drv.execute_script("arguments[0].click();", el)
                    return True
        except Exception:
            pass

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                if click_next(drv):
                    return True
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()
        return False

    driver.switch_to.default_content()
    return click_next(driver)


def chuan_hoa(text):
    text = unicodedata.normalize("NFC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def bo_dau_nhan(text):
    text = chuan_hoa(text).casefold()
    text = unicodedata.normalize("NFD", text)
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    text = text.replace("đ", "d")
    text = re.sub(r"\s*/\s*", "/", text)
    return text.rstrip(":").strip()


def lay_gia_tri_o(cell):
    val_text = chuan_hoa(cell.text)
    controls = cell.find_elements(By.CSS_SELECTOR, "input, textarea, select")
    for ctrl in controls:
        if not ctrl.is_displayed():
            continue
        ctype = (ctrl.get_attribute("type") or "").casefold()
        if ctype in {"hidden", "password", "checkbox", "radio"}:
            continue
        v = chuan_hoa(ctrl.get_attribute("value"))
        if v:
            return v
    return val_text


def trich_xuat_tu_trang_chi_tiet(driver):
    so_ky_hieu = ""
    ngay_den = ""
    ngay_ban_hanh = ""
    trich_yeu = ""
    ngay_giao_viec = ""
    y_kien_chi_dao = ""

    def quet_bang_chi_tiet(drv, depth=0):
        nonlocal so_ky_hieu, ngay_den, ngay_ban_hanh, trich_yeu, ngay_giao_viec, y_kien_chi_dao
        if depth > 4:
            return

        try:
            body_text = chuan_hoa(drv.find_element(By.TAG_NAME, "body").text)
            cac_dong_giao = re.findall(
                r"(?i)(Người gửi:\s*[^|]+?Ngày gửi:\s*(?:\d{1,2}:\d{2}\s+)?(\d{2}/\d{2}/\d{4})\s*Ý kiến:\s*.*?)(?=\s*(?:\+\s*Kết quả xử lý|Kết quả xử lý|Người xử lý|Các thông tin phân phối|Người gửi:|$))",
                body_text
            )
            if cac_dong_giao:
                cac_dong_giao.sort(key=lambda item: datetime.strptime(item[1], "%d/%m/%Y"), reverse=True)
                y_kien_chi_dao = chuan_hoa(cac_dong_giao[0][0])
                ngay_giao_viec = cac_dong_giao[0][1]
            else:
                cac_ngay_gui = re.findall(r"(?i)Ngày gửi:\s*(?:\d{1,2}:\d{2}\s+)?(\d{2}/\d{2}/\d{4})", body_text)
                if cac_ngay_gui:
                    cac_ngay_gui.sort(key=lambda d: datetime.strptime(d, "%d/%m/%Y"), reverse=True)
                    ngay_giao_viec = cac_ngay_gui[0]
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

                if nhan in {"so/ky hieu", "so ky hieu", "so hieu"} and not so_ky_hieu:
                    so_ky_hieu = gia_tri
                elif nhan == "ngay den" and not ngay_den:
                    ngay_den = gia_tri
                elif nhan in {"ngay ban hanh", "ngay van ban"} and not ngay_ban_hanh:
                    ngay_ban_hanh = gia_tri
                elif nhan in {"trich yeu", "trich yeu noi dung"} and not trich_yeu:
                    trich_yeu = gia_tri

        for f in drv.find_elements(By.CSS_SELECTOR, "frame, iframe"):
            try:
                drv.switch_to.frame(f)
                quet_bang_chi_tiet(drv, depth + 1)
                drv.switch_to.parent_frame()
            except Exception:
                drv.switch_to.default_content()

    driver.switch_to.default_content()
    quet_bang_chi_tiet(driver)

    ngay_hien_thi = ngay_ban_hanh or ngay_den
    if so_ky_hieu and ngay_hien_thi:
        so_hieu_day_du = f"{so_ky_hieu} ngày {ngay_hien_thi}"
    elif so_ky_hieu:
        so_hieu_day_du = so_ky_hieu
    else:
        so_hieu_day_du = "Không xác định"

    return {
        "so_ky_hieu": so_ky_hieu or "KhongSo",
        "so_hieu": so_hieu_day_du,
        "ngay_den": ngay_den,
        "ngay_giao_viec": ngay_giao_viec or ngay_den,
        "y_kien_chi_dao": y_kien_chi_dao or "-",
        "ngay_ban_hanh": ngay_ban_hanh,
        "trich_yeu": trich_yeu or "Không có trích yếu"
    }


def lay_moc_thoi_gian_tu_ten_file(filename):
    cac_moc = []
    for m in re.finditer(r'(\d{2})[.-](\d{2})[.-](\d{4})[_-](\d{2})[h:-](\d{2})[p:-](\d{2})', filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass

    for m in re.finditer(r'(\d{2})(\d{2})(\d{4})[_-](\d{2})(\d{2})(\d{2})', filename):
        try:
            d, mo, y, h, mi, s = map(int, m.groups())
            cac_moc.append(datetime(y, mo, d, h, mi, s))
        except ValueError:
            pass

    return max(cac_moc) if cac_moc else datetime.min


def tim_file_van_ban_moi_nhat(driver):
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
        return None, None

    dongdau_files = [(u, f) for u, f in files if "dongdau" in f.casefold()]
    if dongdau_files:
        dongdau_files.sort(key=lambda item: lay_moc_thoi_gian_tu_ten_file(item[1]), reverse=True)
        return dongdau_files[0]

    files.sort(key=lambda item: lay_moc_thoi_gian_tu_ten_file(item[1]), reverse=True)
    return files[0]


def tai_pdf(driver, pdf_url, detail_url):
    with requests.Session() as session:
        session.headers.update({
            "User-Agent": driver.execute_script("return navigator.userAgent"),
            "Referer": detail_url,
        })
        for cookie in driver.get_cookies():
            domain = cookie.get("domain", HOST)
            if HOST in domain:
                session.cookies.set(cookie["name"], cookie["value"], domain=domain, path=cookie.get("path", "/"))

        response = session.get(pdf_url, stream=True, verify=False, timeout=30)
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response.content


def kiem_tra_va_trich_xuat_chu(pdf_data):
    idx_pdf = pdf_data.find(b"%PDF-")
    if idx_pdf > 0:
        pdf_data = pdf_data[idx_pdf:]

    try:
        reader = PdfReader(BytesIO(pdf_data), strict=False)
        if reader.is_encrypted:
            return ""
        text = ""
        for page in reader.pages:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return text
    except Exception:
        return ""


def parse_ngay_vn(ngay_str):
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(ngay_str.strip(), fmt)
        except ValueError:
            continue
    return None


def tach_cac_cau_hoan_chinh(text):
    """Tách văn bản thành các câu trọn vẹn, tránh cắt nhầm ở tên miền (.com, .vn) hoặc số hiệu."""
    if not text:
        return []
    # Bảo vệ dấu chấm trong tên miền, email, số hiệu có dấu chấm
    protected = re.sub(r"(?<=\w)\.(?=(?:com|vn|org|net|gov|edu|pdf|doc|docx|xlsx)\b)", "<DOT>", text, flags=re.IGNORECASE)
    protected = re.sub(r"(?<=\d)\.(?=\d)", "<DOT>", protected)
    raw_sentences = re.split(r"(?<=[.!?;])\s+|\n+", protected)
    sentences = []
    for s in raw_sentences:
        restored = chuan_hoa(s.replace("<DOT>", ".")).strip(" -•+*")
        if restored:
            sentences.append(restored)
    return sentences


def tom_tat_nhanh_bang_gemini(ngay_han, doan_ngu_canh, trich_yeu):
    """Dùng Gemini tóm tắt nội dung giao hạn thành 1 câu ngắn gọn, đọc hiểu ngay, không dùng dấu '...'."""
    if not GEMINI_API_KEY:
        return ""
    prompt = (
        "Hãy tóm tắt nội dung nhiệm vụ giao hạn dưới đây thành DUY NHẤT 1 câu tiếng Việt ngắn gọn, rõ ràng (tối đa 160 ký tự), "
        "nêu rõ: Việc cần làm + Nơi nhận/Đầu mối + Mốc thời gian hoàn thành.\n"
        "Quy tắc bắt buộc:\n"
        "- Viết trọn câu hoàn chỉnh, kết thúc bằng dấu chấm.\n"
        "- Tuyệt đối KHÔNG dùng dấu ba chấm (...), không cắt ngang chữ, không mở đầu bằng 'Tóm tắt:' hay gạch đầu dòng.\n\n"
        f"- Trích yếu văn bản: {trich_yeu}\n"
        f"- Mốc hạn cần nhấn mạnh: trước ngày {ngay_han}\n"
        f"- Đoạn văn gốc chứa hạn: {doan_ngu_canh}"
    )
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
        resp = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 120},
            },
            timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            candidates = data.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts") or []
                summary = chuan_hoa(" ".join(p.get("text", "") for p in parts))
                summary = summary.replace("...", "").strip(" -•*\"'")
                if summary and len(summary) >= 15:
                    if not summary.endswith("."):
                        summary += "."
                    return summary[0].upper() + summary[1:]
    except Exception:
        pass
    return ""


def rut_gon_cau_giao_han_tu_nhien(cau_goc, ngay_han, trich_yeu):
    """Rút gọn câu chứa hạn thành 1 câu mạch lạc, trọn ý, tuyệt đối không dùng '...'."""
    cau = chuan_hoa(cau_goc).replace("...", "").strip(" ,;:-•+*")

    # Loại bỏ phần đánh số đầu mục rườm rà (ví dụ: "2. Giao Công an tỉnh...", "a) Tổ chức...")
    cau = re.sub(r"^(?:\d+(?:\.\d+)*[.)]\s*|[a-zA-ZđĐ][.)]\s*)", "", cau).strip()

    # Rút gọn các cụm hành chính dài dòng để đọc lướt hiểu ngay
    rut_gon_cum = [
        (r"(?i)Sở Khoa học và Công nghệ", "SKHCN"),
        (r"(?i)Ủy ban nhân dân tỉnh Điện Biên", "UBND tỉnh"),
        (r"(?i)Ủy ban nhân dân tỉnh", "UBND tỉnh"),
        (r"(?i)Văn phòng Ủy ban nhân dân tỉnh", "VP UBND tỉnh"),
        (r"(?i)Trung tâm Phục vụ hành chính công tỉnh", "TT PVHCC tỉnh"),
        (r"(?i)các cơ quan,\s*đơn vị,\s*địa phương", "các cơ quan, đơn vị"),
        (r"(?i)các sở,\s*ban,\s*ngành,\s*UBND các xã,\s*phường", "các sở, ngành, địa phương"),
        (r"(?i)để tổng hợp,\s*tham mưu UBND tỉnh báo cáo.*$", ""),
        (r"(?i)theo quy định\.?$", ""),
    ]
    for pat, repl in rut_gon_cum:
        cau = re.sub(pat, repl, cau).strip(" ,;:")

    # Nếu câu quá ngắn hoặc bị mất chủ ngữ/động từ (ví dụ bắt đầu bằng tên miền/từ nối), ghép với trích yếu
    if len(cau) < 28 or re.match(r"^(?:com|vn|org|net|để|và|hoặc|tại|theo|ngày)\b", cau, flags=re.IGNORECASE):
        ty = re.sub(r"(?i)^(?:v/v|về việc)\s+", "", chuan_hoa(trich_yeu)).strip(" .")
        cau = f"Thực hiện nội dung {ty} (hoàn thành trước ngày {ngay_han})"

    # Đảm bảo câu ngắn gọn dưới 175 ký tự, cắt trọn tại dấu phẩy/từ hoàn chỉnh (không bao giờ chèn '...')
    if len(cau) > 175:
        # Ưu tiên giữ vế chứa mốc ngày hạn
        m_date = re.search(re.escape(ngay_han), cau)
        if m_date and m_date.end() <= 175:
            cut_zone = cau[:max(m_date.end(), 145)]
            if "," in cut_zone and cut_zone.rfind(",") >= m_date.end():
                cau = cut_zone[:cut_zone.rfind(",")].strip()
            else:
                cau = cut_zone.rsplit(" ", 1)[0].strip() if len(cau) > len(cut_zone) else cut_zone
        else:
            # Cắt theo mệnh đề hoặc ranh giới từ trọn vẹn và gắn lại hạn ở cuối
            cau_ngan = cau[:145].rsplit(" ", 1)[0].strip(" ,;:")
            if ngay_han not in cau_ngan:
                cau = f"{cau_ngan} (trước ngày {ngay_han})"
            else:
                cau = cau_ngan

    cau = cau.strip(" ,;:-")
    if not cau.endswith("."):
        cau += "."
    return cau[0].upper() + cau[1:]


def lay_cau_trich_dan_xung_quanh(text, start_pos, end_pos, ngay_han="", trich_yeu=""):
    sentences = tach_cac_cau_hoan_chinh(text)
    cau_chon = ""
    for idx, sent in enumerate(sentences):
        if ngay_han and ngay_han in sent:
            # Nếu câu chứa ngày hạn quá ngắn (chỉ có cụm thời gian), gộp thêm câu liền trước để đủ nghĩa
            if len(sent) < 45 and idx > 0:
                cau_chon = f"{sentences[idx - 1]} - {sent}"
            else:
                cau_chon = sent
            break

    if not cau_chon:
        # Dự phòng nếu chưa khớp chuỗi ngày trực tiếp
        left_nl = text.rfind("\n", 0, start_pos)
        right_nl = text.find("\n", end_pos)
        s_idx = 0 if left_nl == -1 else left_nl + 1
        e_idx = len(text) if right_nl == -1 else right_nl
        cau_chon = chuan_hoa(text[s_idx:e_idx])

    # Ưu tiên tóm tắt mượt bằng Gemini nếu có khóa API, không có thì dùng bộ rút gọn câu trọn vẹn
    ai_summary = tom_tat_nhanh_bang_gemini(ngay_han, cau_chon, trich_yeu)
    if ai_summary:
        return ai_summary

    return rut_gon_cau_giao_han_tu_nhien(cau_chon, ngay_han, trich_yeu)


def xac_dinh_han_va_trich_dan(thong_tin, pdf_text):
    combined_text = chuan_hoa(thong_tin["trich_yeu"] + ". " + pdf_text)
    if not combined_text:
        return "Không có hạn", "-"

    lien_quan_skhcn = bool(re.search(r"(?i)(?:sở khoa học và công nghệ|skhcn)", combined_text))
    giao_chung_cac_so = bool(
        re.search(r"(?i)(?:các sở,?\s*(?:ban,?\s*)?ngành|các cơ quan,?\s*đơn vị|ubnd các xã,?\s*phường|ubnd các huyện)", combined_text)
    )
    giao_rieng_so_khac = bool(
        re.search(r"(?i)sở\s+(?:giao thông vận tải|y tế|giáo dục và đào tạo|tài chính|tài nguyên và môi trường|nông nghiệp và phát triển nông thôn|lao động)", combined_text)
    )

    ngay_moc = parse_ngay_vn(thong_tin.get("ngay_ban_hanh") or thong_tin.get("ngay_den") or "")

    pattern_han = (
        r"(?i)(?:trước ngày|trong ngày|vào ngày|chậm nhất(?:\s+là)?(?:\s+trong|\s+trước)?\s+ngày|"
        r"hoàn thành(?:\s+trước|\s+trong)?\s+ngày|thời hạn(?:\s+báo cáo|\s+gửi)?(?:\s+trước|\s+trong)?\s+ngày|"
        r"thực hiện trước(?:\s+ngày)?|gửi về.*?(?:trước|trong)\s+ngày)\s*[:]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})"
    )

    cac_han_tim_thay = []
    for m in re.finditer(pattern_han, combined_text):
        ngay_raw = m.group(1)
        dt = parse_ngay_vn(ngay_raw)
        if not dt:
            continue
        if ngay_moc and dt < ngay_moc:
            continue
        ngay_chuan = dt.strftime("%d/%m/%Y")
        cau_tom_tat = lay_cau_trich_dan_xung_quanh(
            combined_text,
            m.start(),
            m.end(),
            ngay_han=ngay_chuan,
            trich_yeu=thong_tin.get("trich_yeu", ""),
        )
        cac_han_tim_thay.append((dt, ngay_chuan, cau_tom_tat))

    if not cac_han_tim_thay:
        return "Không có hạn", "-"

    if giao_rieng_so_khac and not lien_quan_skhcn and not giao_chung_cac_so:
        return "Không có hạn", "-"

    cac_han_tim_thay.sort(key=lambda x: x[0])
    han_som_nhat = cac_han_tim_thay[0][1]
    tom_tat_som_nhat = cac_han_tim_thay[0][2]
    return f"Trước ngày {han_som_nhat}", tom_tat_som_nhat


def tao_ten_file_chuan(so_ky_hieu, han_xu_ly):
    so_an_toan = re.sub(r'[\\/*?:"<>|]', '-', so_ky_hieu)
    han_an_toan = re.sub(r'[\\/*?:"<>|]', '-', han_xu_ly)
    return f"[{han_an_toan}]_{so_an_toan}.pdf"


def day_du_lieu_len_google_sheets(danh_sach_ket_qua):
    if not GOOGLE_WEB_APP_URL:
        print("[!] Chưa cấu hình GOOGLE_WEB_APP_URL trong GitHub Secrets.")
        return

    try:
        tz_vn = timezone(timedelta(hours=7))
        thoi_gian_hien_tai = datetime.now(tz_vn).strftime("%d/%m/%Y %H:%M:%S")
        payload = []
        for idx, item in enumerate(danh_sach_ket_qua, start=1):
            payload.append({
                "stt": idx,
                "so_hieu": item["so_hieu"],
                "ngay_den": item.get("ngay_den", ""),
                "ngay_giao_viec": item.get("ngay_giao_viec", ""),
                "trich_yeu": item["trich_yeu"],
                "y_kien_chi_dao": item.get("y_kien_chi_dao", "-"),
                "han_xu_ly": item["han_xu_ly"],
                "trich_dan_han": item["trich_dan_han"],
                "pdf_filename": item.get("pdf_filename", ""),
                "pdf_base64": item.get("pdf_base64", ""),
                "thoi_gian": thoi_gian_hien_tai
            })

        response = requests.post(GOOGLE_WEB_APP_URL, json=payload, timeout=90, verify=False)
        print(f"-> [Google Sheets & Drive Web App] Phản hồi: {response.text}")
    except Exception as e:
        print(f"[!] Lỗi đẩy dữ liệu lên Google Sheets: {e}")


def tach_ngay_han_tu_chuoi(han_str):
    """Bóc tách ngày từ chuỗi dạng 'Trước ngày 26/11/2026' hoặc '26/11/2026'."""
    han_str = (han_str or "").strip()
    if not han_str or han_str == "Không có hạn":
        return None
    m = re.search(r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", han_str)
    if not m:
        return None
    dt = parse_ngay_vn(m.group(1))
    return dt.date() if dt else None


def gui_canh_bao_zalo_bot(danh_sach_ket_qua):
    if not ZALO_BOT_TOKEN or not ZALO_CHAT_ID:
        print("[!] Chưa cấu hình ZALO_BOT_TOKEN hoặc ZALO_CHAT_ID trong GitHub Secrets (bỏ qua gửi Zalo).")
        return

    tz_vn = timezone(timedelta(hours=7))
    hom_nay = datetime.now(tz_vn).date()
    ds_bao_do = []

    for item in danh_sach_ket_qua:
        ngay_han = tach_ngay_han_tu_chuoi(item.get("han_xu_ly"))
        if not ngay_han:
            continue

        so_ngay_con_lai = (ngay_han - hom_nay).days
        if so_ngay_con_lai < 2:
            if so_ngay_con_lai < 0:
                nhan = f"🚨 QUÁ HẠN {abs(so_ngay_con_lai)} NGÀY"
            elif so_ngay_con_lai == 0:
                nhan = "🔴 HẾT HẠN HÔM NAY"
            else:
                nhan = "🔴 CÒN 1 NGÀY"

            chi_dao = item.get("y_kien_chi_dao", "-")
            dong_chi_dao = f"\n   Chỉ đạo: {chi_dao}" if chi_dao and chi_dao != "-" else ""
            tom_tat_han = item.get("trich_dan_han", "-")
            dong_tom_tat = f"\n   Nội dung hạn: {tom_tat_han}" if tom_tat_han and tom_tat_han != "-" else ""

            ds_bao_do.append((
                so_ngay_con_lai,
                f"[{nhan}] {item.get('so_hieu', '')}\n"
                f"   Trích yếu: {item.get('trich_yeu', '')}\n"
                f"   Hạn xử lý: {ngay_han.strftime('%d/%m/%Y')}"
                f"{dong_tom_tat}"
                f"{dong_chi_dao}"
            ))

    if not ds_bao_do:
        print("-> [Zalo Bot] Không có văn bản nào có hạn dưới 2 ngày.")
        return

    ds_bao_do.sort(key=lambda x: x[0])
    cac_muc = [x[1] for x in ds_bao_do]

    url = ZALO_API_URL_TEMPLATE.format(token=ZALO_BOT_TOKEN)
    tieu_de = f"⚠️ CẢNH BÁO VĂN BẢN GẤP (< 2 NGÀY) - {hom_nay.strftime('%d/%m/%Y')}\nTổng số: {len(cac_muc)} văn bản\n====================\n"

    goi_tin = []
    doan_hien_tai = tieu_de
    for muc in cac_muc:
        if len(doan_hien_tai) + len(muc) + 25 > 1800:
            goi_tin.append(doan_hien_tai.strip())
            doan_hien_tai = muc + "\n--------------------\n"
        else:
            doan_hien_tai += muc + "\n--------------------\n"
    if doan_hien_tai.strip():
        goi_tin.append(doan_hien_tai.strip())

    try:
        for idx, noi_dung in enumerate(goi_tin, start=1):
            payload = {
                "chat_id": ZALO_CHAT_ID,
                "text": noi_dung
            }
            resp = requests.post(url, json=payload, timeout=20)
            print(f"-> [Zalo Bot] Gửi phần {idx}/{len(goi_tin)} | HTTP {resp.status_code}: {resp.text}")
    except Exception as e:
        print(f"[!] Lỗi gửi thông báo qua Zalo Bot: {e}")


def main():
    driver = None
    try:
        print("1. Đang khởi động Chrome...")
        driver = tao_trinh_duyet()

        print("2. Đang đăng nhập hệ thống văn bản...")
        dang_nhap(driver)

        print("3. Đang truy cập toàn bộ danh sách văn bản chờ xử lý...")
        url_view = f"https://{HOST}/qlvb/vbden.nsf/default?openform&frm=Private_ChoXL?openForm"
        driver.get(url_view)
        time.sleep(6)

        seen_urls = set()
        tat_ca_van_ban = []
        trang_hien_tai = 1

        while trang_hien_tai <= 10:
            vb_trang = thu_thập_thong_tin_trang_hien_tai(driver, seen_urls)
            if not vb_trang:
                break
            print(f"-> Trang {trang_hien_tai}: thu thập được {len(vb_trang)} văn bản.")
            tat_ca_van_ban.extend(vb_trang)

            trang_hien_tai += 1
            if chuyen_trang_tiep(driver, trang_hien_tai):
                time.sleep(4)
            else:
                break

        print(f"==> Tổng cộng toàn bộ văn bản cần xử lý: {len(tat_ca_van_ban)}")
        danh_sach_ket_qua = []

        for idx, vb in enumerate(tat_ca_van_ban, start=1):
            print(f"\n--- Xử lý văn bản {idx}/{len(tat_ca_van_ban)} ---")
            try:
                driver.get(vb["url"])
                WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                time.sleep(1)

                thong_tin = trich_xuat_tu_trang_chi_tiet(driver)

                pdf_url, fname = tim_file_van_ban_moi_nhat(driver)
                pdf_text = ""
                pdf_data = None
                if pdf_url:
                    print(f"  -> File văn bản mới nhất: {fname}")
                    try:
                        pdf_data = tai_pdf(driver, pdf_url, vb["url"])
                        pdf_text = kiem_tra_va_trich_xuat_chu(pdf_data)
                    except Exception:
                        pass

                han_xu_ly, trich_dan_han = xac_dinh_han_va_trich_dan(thong_tin, pdf_text)
                print(f"  -> Số hiệu: {thong_tin['so_hieu']} | Tóm tắt hạn: {trich_dan_han} | Hạn xử lý: {han_xu_ly}")

                pdf_filename = ""
                pdf_base64 = ""
                if han_xu_ly != "Không có hạn" and pdf_data:
                    pdf_filename = tao_ten_file_chuan(thong_tin["so_ky_hieu"], han_xu_ly)
                    pdf_base64 = base64.b64encode(pdf_data).decode("ascii")
                    print(f"  -> Đính kèm đẩy Drive: {pdf_filename}")

                danh_sach_ket_qua.append({
                    "so_hieu": thong_tin["so_hieu"],
                    "ngay_den": thong_tin["ngay_den"],
                    "ngay_giao_viec": thong_tin["ngay_giao_viec"],
                    "trich_yeu": thong_tin["trich_yeu"],
                    "y_kien_chi_dao": thong_tin["y_kien_chi_dao"],
                    "han_xu_ly": han_xu_ly,
                    "trich_dan_han": trich_dan_han,
                    "pdf_filename": pdf_filename,
                    "pdf_base64": pdf_base64
                })
            except Exception as e:
                print(f"  [!] Lỗi xử lý văn bản này: {e}")

        print("\n5. Đang đồng bộ dữ liệu lên Google Sheets & Google Drive...")
        day_du_lieu_len_google_sheets(danh_sach_ket_qua)

        print("\n6. Đang kiểm tra văn bản hạn < 2 ngày để gửi cảnh báo Zalo Bot...")
        gui_canh_bao_zalo_bot(danh_sach_ket_qua)

        print("\n=== HOÀN TẤT ĐỒNG BỘ TOÀN BỘ! ===")
        return 0

    except Exception as error:
        print(f"\n[!] LỖI: {error}")
        return 1
    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    sys.exit(main())
