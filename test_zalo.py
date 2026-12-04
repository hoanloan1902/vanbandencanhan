import os
import sys
import requests

BOT_TOKEN = os.getenv("ZALO_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("ZALO_CHAT_ID", "").strip()

BASE_URL = f"https://bot-api.zaloplatforms.com/bot{BOT_TOKEN}"


def check_get_me():
    print("1. Đang kiểm tra token qua getMe...")
    resp = requests.get(f"{BASE_URL}/getMe", timeout=15)
    print(f"   HTTP Status: {resp.status_code}")
    try:
        data = resp.json()
        print(f"   Response: {data}")
        return resp.status_code == 200 and data.get("ok") is True
    except Exception:
        print(f"   Raw text: {resp.text[:500]}")
        return False


def send_test_message():
    print("2. Đang gửi tin nhắn test qua sendMessage...")
    payload = {
        "chat_id": CHAT_ID,
        "text": "Test kết nối Zalo Bot API từ Python / GitHub Actions thành công."
    }
    resp = requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=15)
    print(f"   HTTP Status: {resp.status_code}")
    try:
        data = resp.json()
        print(f"   Response: {data}")
        return resp.status_code == 200 and data.get("ok") is True
    except Exception:
        print(f"   Raw text: {resp.text[:500]}")
        return False


def main():
    if not BOT_TOKEN or not CHAT_ID:
        print("Lỗi: Chưa thiết lập đủ biến môi trường ZALO_BOT_TOKEN và ZALO_CHAT_ID.")
        sys.exit(1)

    ok_me = check_get_me()
    if not ok_me:
        print("Kết luận: Token chưa hợp lệ hoặc endpoint/mạng bị chặn ở bước getMe.")
        sys.exit(1)

    ok_send = send_test_message()
    if not ok_send:
        print("Kết luận: Token hợp lệ nhưng gửi tin nhắn thất bại (kiểm tra lại ZALO_CHAT_ID hoặc quyền nhắn tin với bot).")
        sys.exit(1)

    print("Kết luận: Kết nối và gửi tin nhắn Zalo thành công.")


if __name__ == "__main__":
    main()
