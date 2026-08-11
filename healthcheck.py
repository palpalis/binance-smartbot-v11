import socket
import sys

SOCKET_PATH = "/tmp/trading_bot.sock"
try:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(SOCKET_PATH)
    sock.send(b"ping")
    resp = sock.recv(1024)
    sys.exit(0)
except:
    sys.exit(1)
