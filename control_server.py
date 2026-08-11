import socket
import os
import json
import sys
import time

SOCKET_PATH = "/tmp/trading_bot.sock"

def start_server():
    if os.path.exists(SOCKET_PATH):
        # Socket dosyasını silmeye çalış, permission hatası olursa chmod ile düzelt
        max_retries = 5
        for attempt in range(max_retries):
            try:
                os.unlink(SOCKET_PATH)
                break
            except PermissionError:
                if attempt < max_retries - 1:
                    try:
                        os.chmod(SOCKET_PATH, 0o777)
                        time.sleep(0.2)
                    except:
                        pass
                else:
                    # Son deneme: sudo yetkisi olmadan dosyayı silmeyi dene
                    try:
                        os.unlink(SOCKET_PATH)
                    except:
                        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCKET_PATH)
    # Socket'i tüm kullanıcılar yazabilsin diye chmod 777
    os.chmod(SOCKET_PATH, 0o777)
    server.listen(1)
    print(f"🛡️ Control socket dinleniyor: {SOCKET_PATH}")
    while True:
        conn, _ = server.accept()
        data = conn.recv(1024).decode().strip()
        if data == "stop":
            print("⛔ Stop komutu alındı.")
            with open("state.json", "r") as f:
                state = json.load(f)
            state["running"] = False
            with open("state.json", "w") as f:
                json.dump(state, f, indent=2)
            conn.send(b"OK")
            break
        elif data == "ping":
            conn.send(b"pong")
        else:
            conn.send(b"Unknown command")
        conn.close()
    server.close()
    os.unlink(SOCKET_PATH)

if __name__ == "__main__":
    start_server()
