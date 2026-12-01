import os
import re
import json
import requests
import pypdf
from io import BytesIO
from bs4 import BeautifulSoup
import google.generativeai as genai


def get_env_any(*names):
    """Tự động dò lấy đúng biến Secrets đang có sẵn trên GitHub của bạn."""
    for name in names:
        val = os.getenv(name)
        if val and val.strip():
            return val.strip()
    return ""


# Tự động nhận diện các biến Secrets bạn đã lưu từ trước
HSCV_BASE_URL = "https://hscvkhcn.dienbien.gov.vn"
HSCV_USER = get_env_any("HSCV_USER", "HSCV_USERNAME", "USERNAME")
HSCV_PASS = get_env_any("HSCV_PASS", "HSCV_PASSWORD", "PASSWORD")
GEMINI_API_KEY = get_env_any("GEMINI_API_KEY", "GOOGLE_API_KEY")
WEB_APP_URL = get_env_any(
    "GOOGLE_WEB_APP_URL",
    "WEB_APP_URL",
    "APPS_SCRIPT_URL",
    "APPS_SCRIPT_WEBHOOK",
    "SHEET_WEBHOOK_URL"
)

TEST_LIMIT = 5  # Chạy thử 5 văn bản đi gần nhất
AUTHOR_MARKERS = ["VP(PHH)", "VP (PHH)", "Phạm Hữu Hoàn"]

genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel("gemini-2.5-flash")


class HSCVOutgoingScanner:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })

    def login(self):
        login_url = f"{HSCV_BASE_URL}/names.nsf?Login"
        payload = {
            "Username": HSCV_USER,
            "Password": HSCV_PASS,
            "RedirectTo": "/qlvb/qlvb_khcn.nsf"
        }
        resp = self.session.post(login_url, data=payload, timeout=30)
        resp.raise_for_status()
        print("[OK] Đăng nhập HSCV thành công.")

    def get_recent_outgoing(self, limit=5):
        url = f"{HSCV_BASE_URL}/qlvb/qlvb_khcn.nsf/vwVanBanDi?OpenView&Count=30"
        resp = self.session.get(url, timeout=30)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        docs = []
        for row in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            link_tag = row.find("a", href=True)
            if not link_tag or len(cols) < 4:
                continue

            doc_url = link_tag["href"]
            if not doc_url.startswith("http"):
                doc_url = f"{HSCV_BASE_URL}{doc_url}"

            so_hieu_di = cols[1]
            ngay_ban_hanh = cols[2]
            trich_yeu_di = cols[3]

            if "/" in so_hieu_di:
                detail = self._parse_detail_and_pdf(doc_url)
                docs.append({
                    "so_hieu_di": so_hieu_di,
                    "ngay_ban_hanh": detail["ngay_ky_so"] or ngay_ban_hanh,
                    "trich_yeu_di": trich_yeu_di,
                    "nguoi_soan": detail["nguoi_soan"],
                    "pdf_text": detail["pdf_text"]
                })
                if len(docs) >= limit:
                    break
        return docs

    def _parse_detail_and_pdf(self, doc_url):
        resp = self.session.get(doc_url, timeout=30)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        pdf_text = ""
        ngay_ky_so = ""
        nguoi_soan = ""

        for a in soup.find_all("a", href=True):
            href = a["href"]
            if ".pdf" in href.lower():
                pdf_url = href if href.startswith("http") else f"{HSCV_BASE_URL}{href}"
                try:
                    pdf_resp = self.session.get(pdf_url, timeout=30)
                    reader = pypdf.PdfReader(BytesIO(pdf_resp.content))
                    for page in reader.pages[:3]:
                        pdf_text += (page.extract_text() or "") + "\n"
                except Exception as e:
                    print(f"[WARN] Không đọc được PDF {pdf_url}: {e}")
                break

        m_sign = re.search(r"Giờ ký:\s*(\d{4})-(\d{2})-(\d{2})", pdf_text)
        if m_sign:
            ngay_ky_so = f"{m_sign.group(3)}/{m_sign.group(2)}/{m_sign.group(1)}"

        for marker in AUTHOR_MARKERS:
            if marker.lower() in pdf_text.lower():
                nguoi_soan = marker
                break

        return {
            "pdf_text": pdf_text[:4000],
            "ngay_ky_so": ngay_ky_so,
            "nguoi_soan": nguoi_soan
        }


def fetch_vb_den_from_sheet():
    resp = requests.get(f"{WEB_APP_URL}?action=get_vb_den", timeout=30)
    resp.raise_for_status()
    return resp.json().get("data", [])


def match_with_gemini(outgoing_5, incoming_list):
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
    res = model.generate_content(prompt)
    raw = re.sub(r"^```json\s*|\s*```$", "", res.text.strip(), flags=re.MULTILINE).strip()
    return json.loads(raw)


def main():
    if not WEB_APP_URL:
        raise ValueError("Chưa lấy được link Web App Google Sheets từ Secrets!")

    scanner = HSCVOutgoingScanner()
    scanner.login()

    outgoing_5 = scanner.get_recent_outgoing(limit=TEST_LIMIT)
    print(f"[INFO] Đã lấy {len(outgoing_5)} văn bản đi gần nhất:")
    for i, doc in enumerate(outgoing_5, 1):
        print(f"  {i}. {doc['so_hieu_di']} | Ngày: {doc['ngay_ban_hanh']} | {doc['trich_yeu_di'][:60]}")

    incoming_list = fetch_vb_den_from_sheet()
    print(f"[INFO] Đã tải {len(incoming_list)} văn bản đến từ sheet VB_Den.")

    results = match_with_gemini(outgoing_5, incoming_list)
    print("\n=== KẾT QUẢ ĐỐI CHIẾU AI ===")
    print(json.dumps(results, ensure_ascii=False, indent=2))

    post_res = requests.post(
        WEB_APP_URL,
        json={"action": "sync_kpi_test", "results": results},
        timeout=30
    )
    print("\n=== PHẢN HỒI TỪ GOOGLE SHEETS ===")
    print(post_res.text)


if __name__ == "__main__":
    main()
